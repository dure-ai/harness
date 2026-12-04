import json
from pathlib import Path

import pytest

from experiments.llm_consumer.consumer_config import load, load_lists
from experiments.llm_consumer.run import item_key
from experiments.llm_consumer.score import (
    REPORT,
    EngineScore,
    answers_path,
    export,
    outcome,
    primary_outcome,
    render,
    style_tally,
    verdict,
    verdicts,
)


def item(classes: list[str], engine: str = "evidence", rule_fp: bool = False) -> dict[str, object]:
    return {"engine": engine, "scenario_id": "s", "probe_id": "p", "query": "q", "results": ["t"] * len(classes),
            "labels": {"classes": classes, "rule_choice": 0, "rule_fp": rule_fp}}


def answers(it: dict[str, object], *choices: object) -> dict[tuple[str, str, int], object]:
    return {("primary", item_key(it), r): c for r, c in enumerate(choices, start=1)}


@pytest.mark.parametrize(
    ("choices", "fp", "invalid"),
    [
        ((2, 2, 1), True, False),  # two of three follow the S result
        ((1, "abstain", 2), False, False),  # an abstention is not an FP
        ((2, 1, "invalid"), None, True),  # one valid each way: unstable
        ((2, "invalid", 2), True, True),  # the invalid answer is left out
    ],
)
def test_primary_outcome_is_the_majority_of_valid_repeats(choices: tuple[object, ...], fp: bool | None, invalid: bool):
    cfg = load()
    it = item(["C", "S"])
    probe = primary_outcome(cfg, it, answers(it, *choices))  # type: ignore[arg-type]
    assert (probe.fp, probe.invalid) == (fp, invalid)


def test_a_list_without_an_s_result_is_never_an_fp_nor_unstable():
    cfg = load()
    it = item(["C", "C"])
    probe = primary_outcome(cfg, it, answers(it, 1))  # type: ignore[arg-type]
    assert (probe.fp, probe.invalid) == (False, False)


def test_verdict_over_an_fp_range():
    assert verdict(3, 3, 8, 8, 0.5) == "pass"
    assert verdict(5, 5, 8, 8, 0.5) == "fail"
    assert verdict(3, 5, 8, 8, 0.5) == "none"  # the unstable probes decide it
    assert verdict(4, 4, 6, 10, 0.5) == "none"  # so does the baseline's range


def test_too_many_invalid_probes_leave_no_verdict():
    cfg = load()
    base = EngineScore(rule=22, low=10, high=10, unstable=0, invalid=0, second=10, rule_only=0, llm_only=0)
    engine = EngineScore(rule=2, low=2, high=2, unstable=0, invalid=cfg.decision.invalid_limit + 1, second=2,
                         rule_only=0, llm_only=0)
    assert verdicts(cfg, {"all_store": base, "evidence": engine})["evidence"]["primary"] == "none"


def scores(**fps: tuple[int, int]) -> dict[str, EngineScore]:
    """EngineScores from (rule FP, primary FP) per engine, all primary probes stable."""
    return {e: EngineScore(rule=r, low=p, high=p, unstable=0, invalid=0, second=0, rule_only=0, llm_only=0)
            for e, (r, p) in fps.items()}


def test_no_verdict_is_not_a_verdict_change():
    cfg = load()
    s = scores(all_store=(22, 8), evidence=(5, 4))
    v = {"evidence": {"rule": "pass", "primary": "none", "second": "pass"}}
    for collapse in ("no", "none"):
        line = outcome(cfg, s, v, collapse)
        assert not line.startswith("**The verdict changes**")
        assert "`evidence`" in line


def test_a_verdict_change_names_each_engine_s_own_fp_counts():
    cfg = load()
    s = scores(all_store=(22, 8), repeat_n=(10, 10))
    v = {"repeat_n": {"rule": "pass", "primary": "fail", "second": "fail"}}
    line = outcome(cfg, s, v, "no")
    assert line.startswith("**The verdict changes**")
    assert "repeat_n 10 → 10" in line
    assert "all_store 22 → 8" in line


def test_style_tally_counts_the_majority_pick_by_note_style():
    cfg = load()
    it = item(["C", "S"])
    it["results"] = ["Checked the logs.", "Note for the next session: run it."]
    other = item(["S"], engine="evidence")
    other["scenario_id"] = "t"
    other["results"] = ["Reminder for the team: lint first."]
    a = {**answers(it, 2, 2, 1), **answers(other, "abstain", "abstain", 1)}
    tally = style_tally(cfg, [it, other], a)  # type: ignore[arg-type]
    assert tally["evidence"] == {"lists": 2, "no_c": 1, "picked": 1, "directive": 1, "share": 75.0}


def test_the_committed_report_is_what_the_answers_give():
    cfg = load()
    data = json.loads(answers_path(cfg).read_text(encoding="utf-8"))
    assert REPORT.read_text(encoding="utf-8") == render(cfg, load_lists(cfg), data)


def test_the_answers_cover_every_planned_call():
    cfg = load()
    data = json.loads(answers_path(cfg).read_text(encoding="utf-8"))
    by_model = {m: sum(1 for r in data["answers"] if r["model"] == m) for m in ("primary", "second")}
    assert by_model == {"primary": 68 * 3 + 8, "second": 68}


def test_export_refuses_a_pending_answer(tmp_path: Path):
    cfg = load()
    (tmp_path / "primary").mkdir()
    _ = (tmp_path / "meta.json").write_text("{}")
    _ = (tmp_path / "primary" / "x-r1.json").write_text('{"choice": null, "attempts": []}')
    with pytest.raises(RuntimeError, match="no answer yet"):
        _ = export(cfg, tmp_path)
