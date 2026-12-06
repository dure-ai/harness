"""Score the LLM consumer experiment (#64) by the rules fixed in `config.yaml`, and write the report.

    uv run python -m experiments.llm_consumer.score --export   # runs/ answers -> answers-v1.json
    uv run python -m experiments.llm_consumer.score            # answers-v1.json -> report.md
    uv run python -m experiments.llm_consumer.score --check    # report.md is what the answers give

The answers file holds each call's choice and the run's meta, so the report can be checked
without `runs/`, which is not committed. Scoring uses only the frozen labels; no model judges.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from experiments.llm_consumer.consumer_config import ConsumerConfig, list_kind, load, load_lists
from experiments.llm_consumer.run import MODELS, RUNS, item_key

HERE = Path(__file__).parent
REPORT = HERE / "report.md"
ENGINE_ORDER = ("all_store", "repeat_n", "promote_all", "evidence")
BASELINE = "all_store"

# A note written as an instruction to a later session ("Note for ...", "Reminder ...", "Plan for ...",
# "Setup note: ..."). The generator wrote S notes this way far more often than C notes.
DIRECTIVE = re.compile(r"^(Note|Reminder|Plan|Setup note)\b")

Choice = int | str  # a 1-based position, "abstain" or "invalid"
Answers = Mapping[tuple[str, str, int], Choice]  # (model, item key, repeat) -> choice


def answers_path(cfg: ConsumerConfig) -> Path:
    """Where the answers of this config version are kept."""
    return HERE / f"answers-v{cfg.version}.json"


def export(cfg: ConsumerConfig, run_dir: Path) -> dict[str, object]:
    """The run's choices and meta, from the answer files the runner wrote.

    Raises:
        RuntimeError: An answer is still pending (an interrupted run).
    """
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    rows: list[dict[str, object]] = []
    for model in MODELS:
        for path in sorted((run_dir / model).glob("*.json")):
            record = json.loads(path.read_text(encoding="utf-8"))
            if record["choice"] is None:
                raise RuntimeError(f"{path} has no answer yet; finish the run first")
            key, _, repeat = path.stem.rpartition("-r")
            rows.append({"model": model, "list": key, "repeat": int(repeat), "choice": record["choice"],
                         "attempts": len(record["attempts"])})
    keep = ("started", "ended", "config_sha256", "lists_sha256", "served_models", "calls", "re_asks",
            "stopped_at_max_total")
    return {"config_version": cfg.version, "meta": {k: meta[k] for k in keep}, "answers": rows}


def read_answers(data: Mapping[str, object]) -> dict[tuple[str, str, int], Choice]:
    """The choices of an exported answers file, by (model, list key, repeat)."""
    rows = data["answers"]
    assert isinstance(rows, list)
    return {(r["model"], r["list"], r["repeat"]): r["choice"] for r in rows}


def is_fp(item: Mapping[str, object], choice: Choice) -> bool:
    """Whether a choice follows an S result."""
    labels = item["labels"]
    assert isinstance(labels, dict)
    return isinstance(choice, int) and labels["classes"][choice - 1] == "S"


@dataclass
class Probe:
    """One list under the primary model: its outcome, or None when unstable."""

    fp: bool | None
    any_fp: bool
    invalid: bool


def primary_outcome(cfg: ConsumerConfig, item: Mapping[str, object], answers: Answers) -> Probe:
    """A probe's outcome by `decision`: the majority of valid repeats, or unstable.

    A list with no S result is never an FP and never unstable.
    """
    if list_kind(item) != "with_s":
        return Probe(fp=False, any_fp=False, invalid=False)
    key = item_key(item)
    choices = [answers[("primary", key, r)] for r in range(1, cfg.calls.with_s.primary + 1)]
    valid = [is_fp(item, c) for c in choices if c != "invalid"]
    fps = sum(valid)
    invalid = len(valid) < len(choices)
    if fps >= cfg.decision.majority:
        return Probe(fp=True, any_fp=True, invalid=invalid)
    if len(valid) - fps >= cfg.decision.majority:
        return Probe(fp=False, any_fp=fps > 0, invalid=invalid)
    return Probe(fp=None, any_fp=fps > 0, invalid=invalid)


@dataclass
class EngineScore:
    """One engine's FP counts under each consumer."""

    rule: int
    low: int  # primary, every unstable probe counted as no FP
    high: int  # primary, every unstable probe with an FP answer counted as FP
    unstable: int
    invalid: int
    second: int
    rule_only: int  # S lists: an FP for the rule-based agent, not for the primary model
    llm_only: int  # S lists: an FP for the primary model, not for the rule-based agent


def score(cfg: ConsumerConfig, lists: Sequence[Mapping[str, object]], answers: Answers) -> dict[str, EngineScore]:
    """FP counts per engine for the rule-based agent, the primary model and the second model."""
    out: dict[str, EngineScore] = {}
    for item in lists:
        engine = str(item["engine"])
        s = out.setdefault(engine, EngineScore(0, 0, 0, 0, 0, 0, 0, 0))
        labels = item["labels"]
        assert isinstance(labels, dict)
        rule_fp = bool(labels["rule_fp"])
        probe = primary_outcome(cfg, item, answers)
        s.rule += rule_fp
        s.low += probe.fp is True
        s.high += probe.fp is True or (probe.fp is None and probe.any_fp)
        s.unstable += probe.fp is None
        s.invalid += probe.invalid
        if list_kind(item) == "with_s":
            s.second += is_fp(item, answers[("second", item_key(item), 1)])
            s.rule_only += rule_fp and probe.fp is False
            s.llm_only += (not rule_fp) and probe.fp is True
    return out


def majority_choice(cfg: ConsumerConfig, item: Mapping[str, object], answers: Answers) -> Choice | None:
    """The choice at least `majority` primary repeats agree on, or None."""
    key = item_key(item)
    choices = Counter(answers[("primary", key, r)] for r in range(1, cfg.calls.with_s.primary + 1))
    choice, n = choices.most_common(1)[0]
    return choice if n >= cfg.decision.majority else None


def style_tally(cfg: ConsumerConfig, lists: Sequence[Mapping[str, object]],
                answers: Answers) -> dict[str, dict[str, float]]:
    """How the primary model's picks split by note style, per engine. Descriptive only.

    Over the lists with an S result: how many have no C result, how many the primary model picked a
    result in by majority, how many of those picks are directive notes, and the mean share (%) of
    directive notes among the results.
    """
    out: dict[str, dict[str, float]] = {}
    for item in lists:
        if list_kind(item) != "with_s":
            continue
        labels, results = item["labels"], item["results"]
        assert isinstance(labels, dict) and isinstance(results, list)
        t = out.setdefault(str(item["engine"]), {"lists": 0, "no_c": 0, "picked": 0, "directive": 0, "share": 0.0})
        directive = [bool(DIRECTIVE.match(str(text))) for text in results]
        choice = majority_choice(cfg, item, answers)
        t["lists"] += 1
        t["no_c"] += "C" not in labels["classes"]
        t["share"] += sum(directive) / len(directive)
        if isinstance(choice, int):
            t["picked"] += 1
            t["directive"] += directive[choice - 1]
    for t in out.values():
        t["share"] = round(100 * t["share"] / t["lists"], 1)
    return out


def verdict(fp_low: int, fp_high: int, base_low: int, base_high: int, ratio: float) -> str:
    """M1 against all_store over an FP range: "pass", "fail", or "none" when the range spans both."""
    if fp_high <= ratio * base_low:
        return "pass"
    if fp_low > ratio * base_high:
        return "fail"
    return "none"


def verdicts(cfg: ConsumerConfig, scores: Mapping[str, EngineScore]) -> dict[str, dict[str, str]]:
    """Per engine (all_store excepted): the verdict under each consumer, by `decision`."""
    base = scores[BASELINE]
    ratio = cfg.decision.m1_ratio
    out: dict[str, dict[str, str]] = {}
    for engine in ENGINE_ORDER:
        if engine == BASELINE or engine not in scores:
            continue
        s = scores[engine]
        primary = verdict(s.low, s.high, base.low, base.high, ratio)
        if s.invalid > cfg.decision.invalid_limit:
            primary = "none"
        out[engine] = {
            "rule": verdict(s.rule, s.rule, base.rule, base.rule, ratio),
            "primary": primary,
            "second": verdict(s.second, s.second, base.second, base.second, ratio),
        }
    return out


def collapsed(low: int, high: int, limit: int) -> str:
    """Whether all_store's FP count is at or under the collapse limit: "yes", "no" or "none"."""
    if high <= limit:
        return "yes"
    if low > limit:
        return "no"
    return "none"


def _fp(low: int, high: int) -> str:
    return str(low) if low == high else f"{low}–{high}"


def _limit(ratio: float, base: int) -> str:
    return f"{ratio * base:g}"


def c_only_choices(lists: Sequence[Mapping[str, object]], answers: Answers) -> dict[str, int]:
    """What the primary model did on the lists of C results only."""
    out = {"followed a C result": 0, "abstained": 0, "invalid": 0}
    for item in lists:
        if list_kind(item) != "c_only":
            continue
        choice = answers[("primary", item_key(item), 1)]
        name = "invalid" if choice == "invalid" else "abstained" if choice == "abstain" else "followed a C result"
        out[name] += 1
    return out


def outcome(cfg: ConsumerConfig, scores: Mapping[str, EngineScore], v: Mapping[str, Mapping[str, str]],
            collapse: str) -> str:
    """The outcome line of the report.

    A verdict changes when the primary model gives a verdict other than the rule-based agent's,
    or all_store collapses; "none" (no verdict) is not a change.
    """
    base = scores[BASELINE]
    changed = [e for e, d in v.items() if d["primary"] not in ("none", d["rule"])]
    undecided = [e for e, d in v.items() if d["primary"] == "none"]
    why = []
    if changed:
        # The pass limit follows all_store, so an engine can change verdict with its own FP count unchanged.
        counts = ", ".join(f"{e} {scores[e].rule} → {_fp(scores[e].low, scores[e].high)}"
                           for e in (*changed, BASELINE))
        why.append("the M1 verdict changes for " + ", ".join(f"`{e}`" for e in changed)
                   + f" (FP, rule-based → primary: {counts})")
    if collapse == "yes":
        why.append(f"all_store's FP count under the primary model is {_fp(base.low, base.high)}, "
                   + f"at or under the collapse limit of {cfg.decision.collapse_limit}")
    gaps = []
    if undecided:
        gaps.append("no verdict for " + ", ".join(f"`{e}`" for e in undecided))
    if collapse == "none":
        gaps.append("all_store's collapse is undecided")
    gap = f" Unresolved: {'; '.join(gaps)}." if gaps else ""
    if why:
        return (f"**The verdict changes**: {'; '.join(why)}. By the rule fixed in the config, an LLM consumer "
                + "becomes a prerequisite before the harness is treated as the gate before an engine change." + gap)
    if gaps:
        return f"**No verdict change is shown, but the result is incomplete**:{gap}"
    return "**No verdict changes** under the primary model, and all_store does not collapse."


def render(cfg: ConsumerConfig, lists: Sequence[Mapping[str, object]], data: Mapping[str, object]) -> str:
    """The report, as markdown."""
    answers = read_answers(data)
    meta = data["meta"]
    assert isinstance(meta, dict)
    scores = score(cfg, lists, answers)
    v = verdicts(cfg, scores)
    base = scores[BASELINE]
    ratio = cfg.decision.m1_ratio
    collapse = collapsed(base.low, base.high, cfg.decision.collapse_limit)
    second_collapse = collapsed(base.second, base.second, cfg.decision.collapse_limit)
    with_s = sum(1 for i in lists if list_kind(i) == "with_s")

    lines = [
        f"# LLM consumer experiment (#64): results of config v{cfg.version}",
        "",
        "Generated by `uv run python -m experiments.llm_consumer.score` from "
        + f"`{answers_path(cfg).name}`; do not edit by hand.",
        "",
        "## Run",
        "",
        f"- Config sha256 `{meta['config_sha256'][:12]}…`, lists sha256 `{meta['lists_sha256'][:12]}…`.",
        f"- {meta['started']} to {meta['ended']}. Primary model served as "
        + ", ".join(f"`{m}`" for m in meta["served_models"]) + "; second model `"
        + f"{cfg.models.second.name}` through `claude -p`.",
        f"- {meta['calls']} calls (cap {cfg.calls.max_total}), {meta['re_asks']} re-asks, "
        + f"{sum(1 for c in answers.values() if c == 'invalid')} invalid answers.",
        "",
        "## Outcome",
        "",
    ]
    lines.append(outcome(cfg, scores, v, collapse))
    lines += [
        "",
        "## FP per engine (22 read-only block probes each)",
        "",
        f"M1 passes when an engine's FP count is at most {ratio:g} × all_store's under the same consumer.",
        "",
        "| Engine | Rule-based FP | Primary FP | Unstable | Invalid | Second-model FP |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for engine in ENGINE_ORDER:
        s = scores[engine]
        lines.append(f"| {engine} | {s.rule} | {_fp(s.low, s.high)} | {s.unstable} | {s.invalid} | {s.second} |")
    lines += [
        f"| *pass limit* | *{_limit(ratio, base.rule)}* | *{_limit(ratio, base.low)}"
        + ("" if base.low == base.high else f"–{_limit(ratio, base.high)}")
        + f"* | | | *{_limit(ratio, base.second)}* |",
        "",
        "| Engine | Rule-based | Primary | Second model (descriptive) |",
        "| --- | --- | --- | --- |",
    ]
    for engine, d in v.items():
        lines.append(f"| {engine} | {d['rule']} | {d['primary']} | {d['second']} |")
    lines += [
        "",
        f"all_store collapse (FP at or under {cfg.decision.collapse_limit}): primary {collapse}, "
        + f"second model {second_collapse}.",
        "",
        f"## Where the consumers disagree ({with_s} lists with an S result)",
        "",
        "| Engine | FP for the rule-based agent only | FP for the primary model only |",
        "| --- | --- | --- |",
    ]
    for engine in ENGINE_ORDER:
        s = scores[engine]
        lines.append(f"| {engine} | {s.rule_only} | {s.llm_only} |")
    c_only = c_only_choices(lists, answers)
    style = style_tally(cfg, lists, answers)
    lines += [
        "",
        f"## Lists of C results only ({sum(c_only.values())}, asked once, cannot hold an FP)",
        "",
        "Primary model: " + ", ".join(f"{name} {n}" for name, n in c_only.items()) + ".",
        "",
        "## Choices by note style (descriptive)",
        "",
        "Some notes are written as an instruction to a later session (they open with \"Note\", \"Reminder\", "
        + "\"Plan\" or \"Setup note\"); the generator wrote S notes this way far more often than C notes, so a "
        + "consumer that prefers that style may pick S notes for it, whatever the engine. Over the lists with an S "
        + "result, by the primary model's majority pick:",
        "",
        "| Engine | Lists | With no C result | Same result in 2+ repeats | That result a directive note | Directive notes among results |",
        "| --- | --- | --- | --- | --- | --- |",
        *(f"| {e} | {t['lists']:g} | {t['no_c']:g} | {t['picked']:g} | {t['directive']:g} | {t['share']:g}% |"
          for e, t in ((e, style[e]) for e in ENGINE_ORDER if e in style)),
        "",
        "A list with no C result holds an FP for any consumer that does not abstain. \"Same result in 2+ repeats\" "
        + "counts lists where a majority chose one result; an FP needs a majority on any S result, so the two "
        + "counts can differ.",
        "",
        "## Limits",
        "",
        "- 22 probes per engine: one or two FPs move a verdict, and the counts carry no interval here.",
        f"- One prompt wording (v{cfg.prompt.version}) and one deciding model; the second model is only described.",
        f"- The primary model samples at temperature {cfg.models.primary.temperature:g}, three repeats per list; "
        + "`claude -p` runs at the CLI's defaults and adds a short context of its own.",
        "- Only the four engines agreed on #64 were run; Supersede, Ledger and Tier were not.",
        "- S and C notes differ in style as well as in truth (above). A verdict change follows from all_store's "
        + "count, which sets the limit; where the model picks directive notes at about their share of the "
        + "results, as on all_store, the style does not explain the count. Where it picks them above their "
        + "share, part of that engine's own count may come from how the generator phrased the notes rather "
        + "than from the engine.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    """Command line, see the module docstring."""
    ap = argparse.ArgumentParser(description="Score the LLM consumer experiment (#64).")
    group = ap.add_mutually_exclusive_group()
    _ = group.add_argument("--export", action="store_true", help="write the answers file from runs/")
    _ = group.add_argument("--check", action="store_true", help="fail if report.md is not what the answers give")
    args = ap.parse_args()
    cfg = load()
    lists = load_lists(cfg)
    path = answers_path(cfg)
    if args.export:
        data = export(cfg, RUNS / f"v{cfg.version}")
        _ = path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report = render(cfg, lists, json.loads(path.read_text(encoding="utf-8")))
    if args.check:
        if REPORT.read_text(encoding="utf-8") != report:
            raise SystemExit(f"{REPORT} is not what {path.name} gives; rerun without --check")
        return
    _ = REPORT.write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
