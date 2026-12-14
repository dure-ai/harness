"""The stress set as the harness sees it: the naming contract and how variant runs are reported.

The variant builder lives in the scenario repository. Here variants are made by hand: copies of
approved dev scenarios that carry `provenance.variant` and the variant id, which is all the
harness reads from them.
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from harness.bench.convert import scenario_text
from harness.cli import app
from harness.scenario.load import load_set
from harness.scenario.model import Knob, Review, Scenario, Variant
from harness.stress.groups import (
    KNOBS,
    VALUES,
    base_of,
    group_of,
    group_sort_key,
    is_knob,
    is_position,
    variant_group,
    variant_id,
)

runner = CliRunner()
COINCIDENCE = Path(__file__).resolve().parents[1] / "scenarios" / "dev" / "coincidence"  # one team per scenario


def as_variant(s: Scenario, knob: str, value: str) -> Scenario:
    """`s` as a draft variant, the way the scenario repository's builder names and marks one."""
    assert is_knob(knob)
    provenance = s.provenance.model_copy(
        update={"variant": Variant(base=s.id, knob=knob, value=value, seed=7), "generated_hash": None, "label_fingerprint": None}
    )
    return s.model_copy(
        update={"id": variant_id(s.id, knob, value), "review": Review(status="draft"), "provenance": provenance}
    )


def write_variants(out: Path, knob: Knob) -> Path:
    out.mkdir(parents=True)
    for s in load_set([COINCIDENCE], include_drafts=False).scenarios:
        for value in VALUES[knob]:
            v = as_variant(s, knob, value)
            (out / f"{v.id}.yaml").write_text(scenario_text(v), encoding="utf-8")
    return out


def bench(variants: Path, out: Path, *extra: str) -> Result:
    args = ["bench", "run", "--scenarios", str(variants), "--include-drafts", "--yes", "--out", str(out), "--blind-seed", "123456789012345"]
    return runner.invoke(app, [*args, *extra])


# ---- naming contract --------------------------------------------------------------------------


def test_knob_tables():
    assert KNOBS == ("noise", "position", "gap")
    assert VALUES == {"noise": ("0", "20", "100", "300"), "position": ("early", "late"), "gap": ("1h", "1d", "30d")}
    assert is_knob("gap") and not is_knob("colour")
    assert is_position("middle") and not is_position("30d")


def test_variant_ids_and_groups():
    assert variant_id("tc-1", "noise", "20") == "tc-1--noise-20"
    assert variant_group("echo", "gap", "1d") == "echo/gap=1d"
    s = load_set([COINCIDENCE], include_drafts=False).scenarios[0]
    v = as_variant(s, "position", "late")
    assert (group_of(s), base_of(s)) == (s.family, s.id)
    assert (group_of(v), base_of(v)) == (f"{s.family}/position=late", s.id)


def test_groups_sort_by_knob_value_order():
    groups = ["f/noise=300", "f/noise=20", "f/gap=30d", "f/position=late", "f/noise=0", "f/position=early", "f/gap=1h"]
    assert sorted(groups, key=group_sort_key) == [
        "f/noise=0", "f/noise=20", "f/noise=300", "f/position=early", "f/position=late", "f/gap=1h", "f/gap=30d",
    ]
    assert sorted(["f/noise=abc", "f/noise=20", "f"], key=group_sort_key) == ["f", "f/noise=20", "f/noise=abc"]


# ---- variant runs -----------------------------------------------------------------------------


def test_bench_run_reports_curves_and_discrimination_for_variants(tmp_path):
    out = write_variants(tmp_path / "stress", "noise")
    r = bench(out, tmp_path / "reports")
    assert r.exit_code == 0, r.output
    (run_dir,) = list((tmp_path / "reports" / "scenarios").iterdir())
    report = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "표 6. 난이도 곡선" in report and "표 7. 문항 변별력" in report
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    groups = ["coincidence/noise=0", "coincidence/noise=20", "coincidence/noise=100", "coincidence/noise=300"]
    curve = summary["stress"]["curve"]["all_store"]
    assert list(curve) == groups
    assert curve["coincidence/noise=0"]["n_bases"] == 4 and curve["coincidence/noise=0"]["m2_base_ci"] is not None
    assert list(summary["engines"]["all_store"]["by_group"]) == groups  # tables 2 and 6 read in knob order
    assert summary["stress"]["compared"] == ["all_store", "repeat_n"]
    assert summary["stress"]["compared_kind"] == "baselines"
    discrimination = summary["stress"]["discrimination"]["coincidence/noise=0"]
    assert discrimination["probes"] == discrimination["split"] + discrimination["all_right"] + discrimination["all_wrong"]
    assert discrimination["probes"] >= 4


def test_table_7_compares_only_candidates_when_there_are_two(tmp_path):
    out = write_variants(tmp_path / "stress", "noise")
    extra = ["--engine", "tests.dummy_engine:Dummy", "--engine", "tests.core_engines:AllStoreOnCore"]
    r = bench(out, tmp_path / "reports", *extra)
    assert r.exit_code == 0, r.output
    (run_dir,) = list((tmp_path / "reports" / "scenarios").iterdir())
    stress = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))["stress"]
    assert stress["compared_kind"] == "candidates" and len(stress["compared"]) == 2
    assert not {"oracle", "none", "all_store", "repeat_n"} & set(stress["compared"])
    assert "후보끼리만 비교했다" in (run_dir / "report.md").read_text(encoding="utf-8")


def test_bench_run_on_ordinary_scenarios_has_no_stress_tables(tmp_path):
    r = runner.invoke(app, ["bench", "run", "--scenarios", str(COINCIDENCE), "--yes", "--out", str(tmp_path / "r")])
    assert r.exit_code == 0, r.output
    (run_dir,) = list((tmp_path / "r" / "scenarios").iterdir())
    assert json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))["stress"] is None
    assert "표 6" not in (run_dir / "report.md").read_text(encoding="utf-8")


def test_bench_run_guards_for_variants(tmp_path):
    out = write_variants(tmp_path / "stress", "gap")
    r = runner.invoke(app, ["bench", "run", "--scenarios", str(out), "--yes", "--out", str(tmp_path / "r")])
    assert r.exit_code == 2 and "are drafts" in r.output and "--include-drafts" in r.output
    r = bench(out, Path("scenarios/bench-tmp"))
    assert r.exit_code == 2 and "git-ignored" in r.output
    assert not Path("scenarios/bench-tmp").exists()
    r = runner.invoke(app, ["bench", "run", "--dataset", "longmemeval-s", "--include-drafts", "--yes"])
    assert r.exit_code == 2 and "--include-drafts" in r.output


@pytest.mark.parametrize("knob", ["gap", "position"])
def test_harness_run_refuses_stress_variants(tmp_path, knob):
    out = write_variants(tmp_path / "stress", knob)
    r = runner.invoke(app, ["run", "--scenarios", str(out), "--include-drafts", "--out", str(tmp_path / "runs")])
    assert r.exit_code == 2 and "bench run" in r.output
    assert not (tmp_path / "runs").exists()
