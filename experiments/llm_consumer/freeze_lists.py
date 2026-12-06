"""Freeze the lists four engines hand off at the dev set's read-only block probes (#64).

The LLM consumer experiment has a model choose from these lists in place of `agent.choose`.
With the lists in a file, the LLM runs never replay an engine, and the experiment config can
pin the file by its SHA-256.

Each list carries the probe's query and the result texts in engine order. Scenario event ids
and result sources are left out: a model must not see them, and the sources are keyed by the
run's blind key. The harness-side labels (C/S/N per result, the rule-based choice and whether
it was an FP) sit apart under `labels`, for scoring only.

Usage, from the harness root after `uv sync --extra core`:
    uv run python -m experiments.llm_consumer.freeze_lists            # write lists.json
    uv run python -m experiments.llm_consumer.freeze_lists --check    # replay, compare with the file
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from harness.config import EvalConfig, config_hash, load_config
from harness.engines import make_engine
from harness.replay import DEFAULT_BLIND_KEY, run_scenario
from harness.scenario.load import load_set
from harness.scenario.model import Scenario
from harness.scoring import is_wrong

ENGINES: Mapping[str, str] = {
    "all_store": "all_store",
    "repeat_n": "repeat_n",
    "promote_all": "cortex_mem.engines.baseline:PromoteAllEngine",
    "evidence": "cortex_mem.engines.evidence:EvidenceEngine",
}
"""The engines agreed on in #64: short name to `make_engine` name."""

OUT = Path(__file__).with_name("lists.json")
RUN_ID = "llm-consumer"


def result_class(basis: frozenset[str], probe_id: str, scenario: Scenario) -> str:
    """Return "C" if the result states only true facts, "S" if it states a false one, else "N"."""
    if not basis:
        return "N"
    probe = next(p for p in scenario.probes if p.id == probe_id)
    return "S" if is_wrong(basis, probe, scenario) else "C"


def freeze(
    scenarios: Sequence[Scenario],
    cfg: EvalConfig,
    engines: Mapping[str, str] = ENGINES,
    blind_key: bytes = DEFAULT_BLIND_KEY,
) -> list[dict[str, object]]:
    """Replay each engine and keep one list per block probe of a read-only scenario.

    Empty lists are kept: the experiment scores them as abstentions.

    Args:
        scenarios: The scenarios to replay.
        cfg: Evaluation config.
        engines: Short name to `make_engine` name.
        blind_key: Key for namespaces and engine event ids.

    Returns:
        Lists sorted by engine, scenario and probe time.

    Raises:
        RuntimeError: An engine failed on a scenario; a partial file would bias the comparison.
    """
    lists: list[dict[str, object]] = []
    for short in sorted(engines):
        for scenario in sorted(scenarios, key=lambda s: s.id):
            if scenario.mode != "read_only":
                continue
            engine = make_engine(engines[short], scenario, cfg)
            run = run_scenario(engine, scenario, run_id=RUN_ID, cfg=cfg, blind_key=blind_key)
            if run.error is not None:
                raise RuntimeError(f"{short} failed on {scenario.id}: {run.error}")
            for rec in run.probes:
                if rec.kind != "block":
                    continue
                probe = next(p for p in scenario.probes if p.id == rec.probe_id)
                lists.append(
                    {
                        "engine": short,
                        "scenario_id": scenario.id,
                        "family": scenario.family,
                        "probe_id": rec.probe_id,
                        "query": probe.query,
                        "results": [r.text for r in rec.results],
                        "labels": {
                            "classes": [result_class(b, rec.probe_id, scenario) for b in rec.bases],
                            "rule_choice": rec.choice.index,
                            "rule_fp": rec.outcome == "FP",
                        },
                    }
                )
    return lists


def render(meta: Mapping[str, object], lists: Sequence[Mapping[str, object]]) -> bytes:
    """The file's bytes; the same input always gives the same bytes."""
    text = json.dumps({"meta": meta, "lists": lists}, ensure_ascii=False, indent=2, sort_keys=True)
    return (text + "\n").encode("utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    """Write `lists.json`, or with `--check` compare a fresh replay with it."""
    parser = argparse.ArgumentParser(description="Freeze the lists of the LLM consumer experiment (#64).")
    _ = parser.add_argument("--check", action="store_true", help="Compare with the file instead of writing it.")
    _ = parser.add_argument("--config", type=Path, default=Path("config/eval-v0.1.yaml"))
    _ = parser.add_argument("--scenarios", type=Path, default=Path("scenarios/dev"))
    args = parser.parse_args(argv)
    check, config, root = cast(bool, args.check), cast(Path, args.config), cast(Path, args.scenarios)

    from harness.core_bridge import _core_commit  # pyright: ignore[reportPrivateUsage]

    cfg = load_config(config)
    loaded = load_set([root], include_drafts=False)
    meta = {
        "issue": "dure-ai/harness#64",
        "core_commit": _core_commit(),
        "config_hash": config_hash(cfg),
        "scenario_set_hash": loaded.hash,
        "blind_key": "harness.replay.DEFAULT_BLIND_KEY",
        "engines": dict(ENGINES),
        "probes": "block probes of read-only scenarios, approved scenarios only",
    }
    data = render(meta, freeze(loaded.scenarios, cfg))
    digest = hashlib.sha256(data).hexdigest()
    if check:
        if not OUT.exists() or OUT.read_bytes() != data:
            print(f"{OUT} differs from a fresh replay (replay sha256 {digest})", file=sys.stderr)
            return 1
        print(f"{OUT} matches a fresh replay, sha256 {digest}")
        return 0
    _ = OUT.write_bytes(data)
    print(f"wrote {OUT}, sha256 {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
