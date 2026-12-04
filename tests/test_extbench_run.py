import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from harness import extbench_run as xr
from harness import extbench_summary as xs
from harness.cli import app

RUN_SH = Path("/x/tools/extbench/run.sh")
HARNESS = Path("/x/.venv/bin/harness")
SUPERSEDE = "engine:cortex_mem.engines.supersede:SupersedeEngine"
LEDGER = "engine:cortex_mem.engines.ledger:LedgerEngine"


def config(tmp_path: Path, **over: object) -> xr.ExtbenchRunConfig:
    data: dict[str, object] = {
        "name": "cmp",
        "root": str(tmp_path / "bench"),
        "reader": "openai:qwen",
        "judge": "openai:gemma",
        "engines": [
            {"id": "full", "arm": "full"},
            {"id": "supersede", "arm": SUPERSEDE},
            {"id": "ledger", "arm": LEDGER, "core": "/w/core-ledger/src"},
            {"id": "mem0", "arm": "oss:mem0"},
        ],
        "dev": {"scenarios": ["scenarios/dev"], "blind_seed": 7},
        "locomo": {"data": "/d/locomo10.json"},
        "longmemeval": {"questions": 20},
    }
    return xr.ExtbenchRunConfig.model_validate(data | over)


def by_key(steps: Sequence[xr.Step]) -> dict[str, xr.Step]:
    return {s.key: s for s in steps}


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(json.dumps(data))


def finish(step: xr.Step, summary: object | None = None) -> None:
    """Leave the outputs a finished attempt of `step` leaves: its summary, and its record naming it."""
    target = step.out / "20261129-000000" / "summary.json" if step.kind == "dev" else step.out / "summary.json"
    write_json(target, {} if summary is None else summary)
    xr.write_record(step, target)


class FakeRunner:
    """Records each call and writes the summary the step would have written, unless told to fail."""

    def __init__(self, steps: Sequence[xr.Step], fail: set[str] | None = None, usd: float = 0.0) -> None:
        self.steps = steps
        self.fail = fail or set()
        self.usd = usd
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str], env: Mapping[str, str]) -> int:
        self.calls.append(list(argv))
        step = next(s for s in self.steps if list(s.argv) == list(argv[: len(s.argv)]))
        if step.key in self.fail:
            return 1
        target = step.out / "20261129-000000" / "summary.json" if step.kind == "dev" else step.out / "summary.json"
        write_json(target, {"estimated_usd": self.usd})
        return 0


def test_config_rejects_duplicate_engine_ids(tmp_path: Path) -> None:
    # Act / Assert
    with pytest.raises(ValidationError, match="engine ids must be unique"):
        _ = config(tmp_path, engines=[{"id": "a", "arm": "none"}, {"id": "a", "arm": "full"}])


@pytest.mark.parametrize("arm", ["engine:no_class", "oss:zep", "everything"])
def test_config_rejects_an_arm_extbench_does_not_know(tmp_path: Path, arm: str) -> None:
    # Act / Assert
    with pytest.raises(ValidationError):
        _ = config(tmp_path, engines=[{"id": "a", "arm": arm}])


def test_dev_runs_once_per_core_with_one_blind_seed_and_without_the_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange
    monkeypatch.delenv("PYTHONPATH", raising=False)

    # Act
    steps = by_key(xr.plan(config(tmp_path), RUN_SH, HARNESS, base=tmp_path))

    # Assert
    pinned, ledger = steps["dev/supersede"], steps["dev/ledger"]
    assert pinned.argv == (
        str(HARNESS), "run", "--config", str(tmp_path / "config/eval-v0.1.yaml"),
        "--out", str(tmp_path / "bench/runs/cmp-dev-1"), "--scenarios", str(tmp_path / "scenarios/dev"), "--engine", "cortex_mem.engines.supersede:SupersedeEngine",
        "--blind-seed", "7",
    )
    assert pinned.env == {}
    assert ledger.env == {"PYTHONPATH": "/w/core-ledger/src"}
    assert ledger.argv[-2:] == ("--blind-seed", "7")
    assert not any("full" in s.engines for s in steps.values() if s.kind == "dev")


def test_each_oss_engine_has_a_dev_step_of_its_own(tmp_path: Path) -> None:
    # Arrange: a dev step cannot resume, so one OSS engine stopping must not discard another's results
    engines = [
        {"id": "supersede", "arm": SUPERSEDE},
        {"id": "mem0", "arm": "oss:mem0"},
        {"id": "hindsight", "arm": "oss:hindsight"},
    ]

    # Act
    steps = by_key(xr.plan(config(tmp_path, engines=engines), RUN_SH, HARNESS, base=tmp_path))

    # Assert
    dev = {key: s for key, s in steps.items() if s.kind == "dev"}
    assert sorted(dev) == ["dev/hindsight", "dev/mem0", "dev/supersede"]
    assert dev["dev/mem0"].engines == ("mem0",)
    assert dev["dev/hindsight"].engines == ("hindsight",)
    assert len({s.out for s in dev.values()}) == 3


def test_relative_paths_are_taken_against_where_the_comparison_starts(tmp_path: Path) -> None:
    # Arrange: run.sh changes into tools/extbench, so relative paths must not reach it as they are
    cfg = config(tmp_path, root="xbench", engines=[{"id": "l", "arm": LEDGER, "core": "../core-ledger/src"}],
                 locomo={"data": "data/locomo10.json"}, longmemeval={"data": "lme.json"})

    # Act
    steps = by_key(xr.plan(cfg, RUN_SH, HARNESS, base=tmp_path))

    # Assert
    run = steps["locomo/l"]
    assert run.env == {"EXTBENCH_ROOT": str(tmp_path / "xbench"), "EXTBENCH_CORE": str(tmp_path / "../core-ledger/src")}
    assert run.argv[run.argv.index("--data") + 1] == str(tmp_path / "data/locomo10.json")
    assert run.out == tmp_path / "xbench/runs/cmp-locomo-l"
    lme = steps["longmemeval/l"].argv
    assert lme[lme.index("--data") + 1] == str(tmp_path / "lme.json")


def test_locomo_is_answered_then_judged_per_engine_with_its_core(tmp_path: Path) -> None:
    # Act
    steps = by_key(xr.plan(config(tmp_path), RUN_SH, HARNESS))

    # Assert
    run, judge = steps["locomo/ledger"], steps["locomo-judge/ledger"]
    assert run.argv[:2] == (str(RUN_SH), "locomo")
    assert run.argv[run.argv.index("--arm") : run.argv.index("--arm") + 2] == ("--arm", LEDGER)
    assert run.env == {"EXTBENCH_ROOT": str(tmp_path / "bench"), "EXTBENCH_CORE": "/w/core-ledger/src"}
    assert run.budgeted
    assert judge.after == run.key
    assert judge.argv[-2:] == ("--answers", str(run.out / "answers.jsonl"))
    assert judge.argv[judge.argv.index("--model") + 1] == "openai:gemma"


def test_longmemeval_gets_reader_judge_and_size(tmp_path: Path) -> None:
    # Act
    step = by_key(xr.plan(config(tmp_path), RUN_SH, HARNESS))["longmemeval/mem0"]

    # Assert
    argv = list(step.argv)
    assert argv[argv.index("--model") + 1] == "openai:qwen"
    assert argv[argv.index("--judge-model") + 1] == "openai:gemma"
    assert argv[argv.index("--questions") + 1] == "20"
    assert "--data" not in argv
    assert step.env == {"EXTBENCH_ROOT": str(tmp_path / "bench")}


def test_unconfigured_benchmarks_have_no_steps(tmp_path: Path) -> None:
    # Act
    steps = xr.plan(config(tmp_path, dev=None, locomo=None), RUN_SH, HARNESS)

    # Assert
    assert {s.kind for s in steps} == {"longmemeval"}


def test_execution_skips_done_steps_and_blocks_a_judge_whose_run_failed(tmp_path: Path) -> None:
    # Arrange
    steps = xr.plan(config(tmp_path), RUN_SH, HARNESS)
    finish(by_key(steps)["longmemeval/full"])
    runner = FakeRunner(steps, fail={"locomo/supersede"})

    # Act
    outcomes = {o.key: o.status for o in xr.Execution(steps, None, runner).run()}

    # Assert
    assert outcomes["longmemeval/full"] == "skipped"
    assert outcomes["locomo/supersede"] == "failed"
    assert outcomes["locomo-judge/supersede"] == "blocked"
    assert outcomes["locomo-judge/ledger"] == "done"
    assert outcomes["dev/supersede"] == "done"
    assert outcomes["dev/mem0"] == "done"
    assert len(runner.calls) == len(steps) - 2


def test_a_step_that_exits_zero_without_a_summary_counts_as_failed(tmp_path: Path) -> None:
    # Arrange
    steps = xr.plan(config(tmp_path, dev=None, locomo=None, engines=[{"id": "full", "arm": "full"}]), RUN_SH, HARNESS)

    # Act
    outcomes = xr.Execution(steps, None, lambda argv, env: 0).run()

    # Assert
    assert [o.status for o in outcomes] == ["failed"]


def test_an_interrupted_step_resumes_from_its_answers(tmp_path: Path) -> None:
    # Arrange
    steps = xr.plan(config(tmp_path, dev=None, locomo=None, engines=[{"id": "full", "arm": "full"}]), RUN_SH, HARNESS)
    step = steps[0]
    xr.write_record(step, None)  # written before every attempt
    write_json(step.out / "answers.jsonl", {"arm": "full", "question_id": "q1"})
    runner = FakeRunner(steps)

    # Act
    _ = xr.Execution(steps, None, runner).run()

    # Assert
    earlier = step.out / xr.EARLIER
    assert runner.calls[0][-2:] == ["--resume", str(earlier)]
    assert json.loads(earlier.read_text()) == {"arm": "full", "question_id": "q1"}
    assert (step.out / "answers.jsonl").is_file()  # copied, not moved


def test_budgeted_steps_get_what_is_left_of_the_budget(tmp_path: Path) -> None:
    # Arrange
    cfg = config(tmp_path, dev=None, locomo=None, budget=10.0)
    steps = xr.plan(cfg, RUN_SH, HARNESS)
    runner = FakeRunner(steps, usd=3.0)

    # Act
    _ = xr.Execution(steps, cfg.budget, runner).run()

    # Assert
    budgets = [call[call.index("--budget") + 1] for call in runner.calls]
    assert budgets == ["10.0000", "7.0000", "4.0000", "1.0000"]


def test_summary_maps_blind_dev_ids_back_and_reads_every_benchmark(tmp_path: Path) -> None:
    # Arrange
    cfg = config(tmp_path, engines=[{"id": "supersede", "arm": SUPERSEDE}])
    steps = by_key(xr.plan(cfg, RUN_SH, HARNESS))
    dev = steps["dev/supersede"].out / "20261129-000000"
    rate = {"k": 1, "n": 4}
    write_json(dev / "summary.json", {"engines": {"E1": {
        "metrics": {"m1": rate | {"value": 0.25}, "m2": rate | {"value": 0.5}, "m3": 0}, "verdict": {"passed": True},
    }}})
    write_json(dev / "engine_ids.json", {"seed": 7, "ids": {"E1": "cortex_mem.engines.supersede:SupersedeEngine"}})
    write_json(steps["locomo/supersede"].out / "summary.json", {"failed": [], "arms": {SUPERSEDE: {
        "n": 10, "f1": 0.41, "evidence_recall": 0.6}}})
    write_json(steps["locomo-judge/supersede"].out / "summary.json", {"arms": {SUPERSEDE: {"judged_correct": 0.52}}})
    write_json(steps["longmemeval/supersede"].out / "summary.json", {"failed": [["x", "q", "e"]], "arms": {SUPERSEDE: {
        "n": 20, "accuracy": 0.45, "abstention": {"n": 2, "accuracy": 0.5}, "evidence_recall": 0.7}}})

    # Act
    for step in steps.values():
        xr.write_record(step, xr.summary_candidates(step)[-1])
    [row] = xs.collect(cfg, list(steps.values()))
    md = xs.write_summary(cfg, list(steps.values()), [xr.Outcome("dev/supersede", "done")]).read_text()

    # Assert
    assert row.model_dump(exclude={"id", "arm", "core", "incomplete"}) == {
        "dev_m1": 0.25, "dev_m2": 0.5, "dev_m3": 0, "dev_passed": True,
        "locomo_f1": 0.41, "locomo_judged": 0.52, "locomo_evidence": 0.6, "locomo_failed": 0,
        "lme_accuracy": 0.45, "lme_abstention": 0.5, "lme_evidence": 0.7, "lme_failed": 1,
    }
    assert "| supersede | 0.250 | 0.500 | 0 | yes | 0.410 | 0.520 | 0.600 | 0 | 0.450 | 0.500 | 0.700 | 1 |" in md
    assert "| LoCoMo evidence | LoCoMo failed |" in md and "| LME evidence | LME failed |" in md
    assert "not the pre-registered measurement" in md
    assert json.loads((tmp_path / "bench/runs/cmp-summary.json").read_text())["rows"][0]["lme_failed"] == 1


def test_summary_leaves_cells_empty_for_missing_or_malformed_outputs(tmp_path: Path) -> None:
    # Arrange
    cfg = config(tmp_path, engines=[{"id": "full", "arm": "full"}])
    steps = xr.plan(cfg, RUN_SH, HARNESS)
    finish(by_key(steps)["locomo/full"], {"arms": "not a mapping"})

    # Act
    [row] = xs.collect(cfg, steps)

    # Assert
    assert row.locomo_f1 is None and row.lme_accuracy is None and row.dev_m1 is None


def test_cli_dry_run_lists_steps_without_running_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    path = tmp_path / "cmp.yaml"
    _ = path.write_text(config(tmp_path).model_dump_json())
    monkeypatch.setattr(xr, "default_paths", lambda: (RUN_SH, HARNESS))
    monkeypatch.setattr(xr, "run_subprocess", lambda argv, env: pytest.fail("ran a step"))

    # Act
    result = CliRunner().invoke(app, ["extbench", "run", "--config", str(path), "--dry-run"])

    # Assert
    assert result.exit_code == 0, result.output
    assert "todo  dev/supersede\n" in result.output
    assert "todo  dev/mem0\n" in result.output
    assert "EXTBENCH_CORE=/w/core-ledger/src" in result.output
    assert not (tmp_path / "bench" / "runs").exists()


@pytest.mark.parametrize("field", ["reader", "judge"])
@pytest.mark.parametrize("spec", ["claude-sonnet-5-5", "gpt:qwen", "openai:", ":qwen"])
def test_a_model_spec_must_name_its_backend(tmp_path: Path, field: str, spec: str) -> None:
    # Both runners pass the spec to the extbench backends, and LongMemEval takes no bare model name
    with pytest.raises(ValidationError, match="openai:<model> or claude-cli:<model>"):
        _ = config(tmp_path, **{field: spec})


def test_a_claude_cli_spec_is_accepted(tmp_path: Path) -> None:
    cfg = config(tmp_path, judge="claude-cli:claude-sonnet-5-5")
    assert cfg.judge == "claude-cli:claude-sonnet-5-5"


def test_cli_rejects_a_bare_judge_model_before_any_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    path = tmp_path / "cmp.yaml"
    data = json.loads(config(tmp_path).model_dump_json()) | {"judge": "claude-sonnet-5-5"}
    _ = path.write_text(json.dumps(data))
    monkeypatch.setattr(xr, "default_paths", lambda: (RUN_SH, HARNESS))
    monkeypatch.setattr(xr, "run_subprocess", lambda argv, env: pytest.fail("ran a step"))

    # Act
    result = CliRunner().invoke(app, ["extbench", "run", "--config", str(path)])

    # Assert
    assert result.exit_code == 2
    assert "claude-cli:<model>" in result.output


def test_cli_rejects_an_unreadable_config(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "cmp.yaml"
    _ = path.write_text("name: cmp\nunknown: 1\n")

    # Act
    result = CliRunner().invoke(app, ["extbench", "run", "--config", str(path)])

    # Assert
    assert result.exit_code == 2
    assert "cannot load config" in result.output


def test_the_example_config_is_valid() -> None:
    # Act
    cfg = xr.load_run_config(Path(__file__).parents[1] / "tools" / "extbench" / "all-engines.example.yaml")

    # Assert: the ten engines of #69, Ledger also with its judge
    assert len(cfg.engines) == 11
    assert cfg.price == "0,0"
    judged = next(e for e in cfg.engines if e.id == "ledger-judge")
    assert set(judged.env) >= {"CORTEX_LEDGER_JUDGE_URL", "CORTEX_LEDGER_JUDGE_MODEL"}


def test_a_step_that_left_questions_out_is_incomplete_and_resumes_next_time(tmp_path: Path) -> None:
    # Arrange: the first attempt runs out of budget part-way
    cfg = config(tmp_path, dev=None, locomo=None, engines=[{"id": "full", "arm": "full"}])
    [step] = xr.plan(cfg, RUN_SH, HARNESS)
    calls: list[list[str]] = []

    def short_of_budget(argv: Sequence[str], env: Mapping[str, str]) -> int:
        calls.append(list(argv))
        write_json(step.out / "answers.jsonl", {"arm": "full", "question_id": "q1"})
        write_json(step.out / "summary.json", {"skipped_for_budget": [["full", "q2"]], "failed": []})
        return 0

    # Act
    first = xr.Execution([step], None, short_of_budget).run()
    second = xr.Execution([step], None, short_of_budget).run()

    # Assert
    assert [o.status for o in first] == ["incomplete"]
    assert [o.status for o in second] == ["incomplete"]
    assert len(calls) == 2 and calls[1][-2:] == ["--resume", str(step.out / xr.EARLIER)]
    assert xr.state(step) == "partial"


def test_a_step_made_with_another_command_line_runs_again(tmp_path: Path) -> None:
    # Arrange
    [old] = xr.plan(config(tmp_path, dev=None, locomo=None, engines=[{"id": "full", "arm": "full"}]), RUN_SH, HARNESS)
    finish(old)

    # Act
    [new] = xr.plan(config(tmp_path, dev=None, locomo=None, k=10, engines=[{"id": "full", "arm": "full"}]), RUN_SH, HARNESS)

    # Assert
    assert xr.state(old) == "done"
    assert xr.state(new) == "todo"


def test_answers_survive_an_attempt_that_dies_at_once_and_are_merged_into_the_next(tmp_path: Path) -> None:
    # Arrange
    [step] = xr.plan(config(tmp_path, dev=None, locomo=None, engines=[{"id": "full", "arm": "full"}]), RUN_SH, HARNESS)
    xr.write_record(step, None)  # written before every attempt
    write_json(step.out / "answers.jsonl", {"arm": "full", "question_id": "q1", "correct": False})

    def dies(argv: Sequence[str], env: Mapping[str, str]) -> int:
        return 2

    def answers_q2(argv: Sequence[str], env: Mapping[str, str]) -> int:
        _ = (step.out / "answers.jsonl").write_text(
            json.dumps({"arm": "full", "question_id": "q1", "correct": True}) + "\n"
            + json.dumps({"arm": "full", "question_id": "q2"}) + "\n" + '{"arm": "full", "quest'
        )
        return 2

    # Act
    _ = xr.Execution([step], None, dies).run()
    _ = xr.Execution([step], None, answers_q2).run()
    _ = xr.merge_answers(step)

    # Assert
    rows = [json.loads(line) for line in (step.out / xr.EARLIER).read_text().splitlines()]
    assert rows == [{"arm": "full", "question_id": "q1", "correct": True}, {"arm": "full", "question_id": "q2"}]


def test_spend_counts_every_attempt_once(tmp_path: Path) -> None:
    # Arrange
    cfg = config(tmp_path, dev=None, locomo=None, budget=10.0, engines=[{"id": "full", "arm": "full"}])
    [step] = xr.plan(cfg, RUN_SH, HARNESS)
    budgets: list[str] = []

    def partial(argv: Sequence[str], env: Mapping[str, str]) -> int:
        budgets.append(argv[list(argv).index("--budget") + 1])
        write_json(step.out / "summary.json", {"estimated_usd": 3.0, "skipped_for_budget": [["full", "q9"]]})
        return 0

    def crashes(argv: Sequence[str], env: Mapping[str, str]) -> int:
        budgets.append(argv[list(argv).index("--budget") + 1])
        return 1  # wrote no summary: its spend is unknown, and the earlier summary is not counted again

    # Act
    for runner in (partial, crashes, partial):
        _ = xr.Execution([step], cfg.budget, runner).run()

    # Assert
    assert budgets == ["10.0000", "7.0000", "7.0000"]
    assert xr.spent([step]) == 6.0


def test_a_failed_rerun_shows_no_earlier_numbers(tmp_path: Path) -> None:
    # Arrange
    cfg = config(tmp_path, dev=None, locomo=None, engines=[{"id": "full", "arm": "full"}])
    steps = xr.plan(cfg, RUN_SH, HARNESS)
    finish(steps[0], {"arms": {"full": {"n": 2, "accuracy": 1.0, "abstention": {"n": 0, "accuracy": None}}}})

    # Act
    outcomes = xr.Execution(steps, None, lambda argv, env: 1, rerun=True).run()
    [row] = xs.collect(cfg, steps, outcomes)

    # Assert
    assert [o.status for o in outcomes] == ["failed"]
    assert row.lme_accuracy is None
    assert not (steps[0].out / "summary.json").exists()


def test_a_partial_step_is_named_in_the_table(tmp_path: Path) -> None:
    # Arrange
    cfg = config(tmp_path, dev=None, locomo=None, engines=[{"id": "full", "arm": "full"}])
    steps = xr.plan(cfg, RUN_SH, HARNESS)
    finish(steps[0], {"failed": [["full", "q3", "timeout"]], "arms": {"full": {
        "n": 2, "accuracy": 0.5, "abstention": {"n": 0, "accuracy": None}}}})

    # Act
    [row] = xs.collect(cfg, steps)
    md = xs.summary_markdown(cfg, [row], [])

    # Assert
    assert row.incomplete == ["longmemeval"] and row.lme_accuracy == 0.5 and row.lme_failed == 1
    assert md.splitlines()[-1].endswith("| longmemeval |")


def test_a_dev_core_goes_ahead_of_an_inherited_pythonpath(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("PYTHONPATH", "/inherited")

    # Act
    step = by_key(xr.plan(config(tmp_path), RUN_SH, HARNESS))["dev/ledger"]

    # Assert
    assert step.env == {"PYTHONPATH": os.pathsep.join(["/w/core-ledger/src", "/inherited"])}


def one_step(tmp_path: Path, **over: object) -> xr.Step:
    cfg = config(tmp_path, dev=None, locomo=None, engines=[{"id": "full", "arm": "full"}], **over)
    [step] = xr.plan(cfg, RUN_SH, HARNESS)
    return step


def leaves_answers_and_a_partial_summary(step: xr.Step) -> xr.Runner:
    def runner(argv: Sequence[str], env: Mapping[str, str]) -> int:
        write_json(step.out / "answers.jsonl", {"arm": "full", "question_id": "q1"})
        write_json(step.out / "summary.json", {"skipped_for_budget": [["full", "q2"]]})
        return 0

    return runner


def test_a_changed_command_line_starts_from_scratch_without_the_old_answers(tmp_path: Path) -> None:
    # Arrange: a partial run with k=20 left answers behind
    old = one_step(tmp_path)
    _ = xr.Execution([old], None, leaves_answers_and_a_partial_summary(old)).run()
    new = one_step(tmp_path, k=10)
    seen: list[tuple[list[str], bool, bool]] = []

    def runner(argv: Sequence[str], env: Mapping[str, str]) -> int:
        seen.append((list(argv), (new.out / xr.EARLIER).exists(), (new.out / "answers.jsonl").exists()))
        write_json(new.out / "summary.json", {})
        return 0

    # Act
    outcomes = xr.Execution([new], None, runner).run()

    # Assert
    [(argv, earlier_left, answers_left)] = seen
    assert "--resume" not in argv
    assert not earlier_left and not answers_left
    assert [o.status for o in outcomes] == ["done"]


def test_a_new_command_line_that_dies_before_its_summary_is_not_done(tmp_path: Path) -> None:
    # Arrange
    old = one_step(tmp_path)
    _ = xr.Execution([old], None, FakeRunner([old])).run()
    new = one_step(tmp_path, k=10)

    # Act
    outcomes = xr.Execution([new], None, lambda argv, env: 1).run()

    # Assert
    assert [o.status for o in outcomes] == ["failed"]
    assert xr.state(new) == "todo"
    assert xr.state(old) == "todo"


@pytest.mark.parametrize("rerun", [False, True])
def test_a_dev_attempt_that_dies_does_not_pass_off_an_older_run_directory(tmp_path: Path, rerun: bool) -> None:
    # Arrange: the dev out directory holds a finished run of the old command line
    old = by_key(xr.plan(config(tmp_path), RUN_SH, HARNESS))["dev/ledger"]
    finish(old)
    seed = 7 if rerun else 8
    dev = {"scenarios": ["scenarios/dev"], "blind_seed": seed}
    new = by_key(xr.plan(config(tmp_path, dev=dev), RUN_SH, HARNESS))["dev/ledger"]

    # Act
    outcomes = xr.Execution([new], None, lambda argv, env: 1, rerun=rerun).run()

    # Assert
    assert [o.status for o in outcomes] == ["failed"]
    assert (old.out / "20261129-000000" / "summary.json").is_file()  # a run directory is never deleted
    assert xr.state(new) == "todo"
    assert xr.summary_path(new) is None


def test_a_dev_step_reads_the_run_directory_its_attempt_wrote(tmp_path: Path) -> None:
    # Arrange: an older run directory sorts after the one this attempt writes
    step = by_key(xr.plan(config(tmp_path), RUN_SH, HARNESS))["dev/ledger"]
    write_json(step.out / "29991231-000000" / "summary.json", {"stale": True})

    def runner(argv: Sequence[str], env: Mapping[str, str]) -> int:
        write_json(step.out / "20261129-000000" / "summary.json", {})
        return 0

    # Act
    outcomes = xr.Execution([step], None, runner).run()

    # Assert
    assert [o.status for o in outcomes] == ["done"]
    assert xr.summary_path(step) == step.out / "20261129-000000" / "summary.json"


def test_a_judge_runs_again_when_its_locomo_run_changes(tmp_path: Path) -> None:
    # Arrange
    old = by_key(xr.plan(config(tmp_path), RUN_SH, HARNESS))
    finish(old["locomo/full"])
    finish(old["locomo-judge/full"])
    new = by_key(xr.plan(config(tmp_path, k=10), RUN_SH, HARNESS))

    # Act
    states = (xr.state(old["locomo-judge/full"]), xr.state(new["locomo-judge/full"]))

    # Assert
    assert new["locomo-judge/full"].argv == old["locomo-judge/full"].argv
    assert states == ("done", "todo")


def test_merge_keeps_one_line_per_locomo_question_and_skips_a_malformed_line(tmp_path: Path) -> None:
    # Arrange
    step = by_key(xr.plan(config(tmp_path), RUN_SH, HARNESS))["locomo/full"]
    row = lambda q, f1: json.dumps({"arm": "full", "conversation": "conv-1", "q": q, "f1": f1})  # noqa: E731
    _ = (step.out).mkdir(parents=True)
    _ = (step.out / xr.EARLIER).write_text(row(0, 0.1) + "\n" + row(1, 0.2) + "\n")
    _ = (step.out / "answers.jsonl").write_text(row(0, 0.9) + "\n" + '{"arm": "full", "conv' + "\n" + row(2, 0.3) + "\n")

    # Act
    earlier = xr.merge_answers(step)

    # Assert
    assert earlier is not None
    rows = [json.loads(line) for line in earlier.read_text().splitlines()]
    assert [(r["q"], r["f1"]) for r in rows] == [(0, 0.9), (1, 0.2), (2, 0.3)]


def test_rerun_clears_the_earlier_answers_and_does_not_resume(tmp_path: Path) -> None:
    # Arrange
    step = one_step(tmp_path)
    _ = xr.Execution([step], None, leaves_answers_and_a_partial_summary(step)).run()
    _ = xr.merge_answers(step)
    seen: list[tuple[list[str], bool]] = []

    def runner(argv: Sequence[str], env: Mapping[str, str]) -> int:
        seen.append((list(argv), (step.out / xr.EARLIER).exists()))
        write_json(step.out / "summary.json", {})
        return 0

    # Act
    _ = xr.Execution([step], None, runner, rerun=True).run()

    # Assert
    [(argv, earlier_left)] = seen
    assert "--resume" not in argv
    assert not earlier_left


JUDGE_ENV = {"CORTEX_LEDGER_JUDGE_URL": "http://127.0.0.1:8081/v1", "CORTEX_LEDGER_JUDGE_MODEL": "qwen"}


def two_ledgers(tmp_path: Path, judge_env: Mapping[str, str] = JUDGE_ENV, **over: object) -> xr.ExtbenchRunConfig:
    engines = [
        {"id": "ledger", "arm": LEDGER, "core": "/w/core/src"},
        {"id": "ledger-judge", "arm": LEDGER, "core": "/w/core/src", "env": dict(judge_env)},
    ]
    return config(tmp_path, engines=engines, **over)


def test_an_engine_env_reaches_only_its_own_steps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.delenv("PYTHONPATH", raising=False)

    # Act
    steps = by_key(xr.plan(two_ledgers(tmp_path), RUN_SH, HARNESS))

    # Assert: one core, but the judged Ledger gets a dev run of its own
    assert steps["dev/ledger"].env == {"PYTHONPATH": "/w/core/src"}
    assert steps["dev/ledger-judge"].env == {**JUDGE_ENV, "PYTHONPATH": "/w/core/src"}
    assert steps["dev/ledger"].out != steps["dev/ledger-judge"].out
    for kind in ("locomo", "locomo-judge", "longmemeval"):
        assert not JUDGE_ENV.keys() & steps[f"{kind}/ledger"].env.keys()
        assert steps[f"{kind}/ledger-judge"].env.items() >= JUDGE_ENV.items()


@pytest.mark.parametrize("name", ["CORTEX_LEDGER_JUDGE_API_KEY", "GH_TOKEN", "DB_PASSWORD", "MY_SECRET"])
def test_config_rejects_a_credential_in_an_engine_env(tmp_path: Path, name: str) -> None:
    # Act / Assert: keys stay in the shell, never in a config file
    with pytest.raises(ValidationError, match="set it in the shell"):
        _ = two_ledgers(tmp_path, judge_env={name: "x"})


@pytest.mark.parametrize("name", ["PYTHONPATH", "EXTBENCH_ROOT", "EXTBENCH_CORE", "lower_case", "1ST"])
def test_config_rejects_an_engine_env_name_the_runner_sets_or_that_is_malformed(tmp_path: Path, name: str) -> None:
    # Act / Assert
    with pytest.raises(ValidationError):
        _ = two_ledgers(tmp_path, judge_env={name: "x"})


def test_config_rejects_two_engines_that_would_run_the_same(tmp_path: Path) -> None:
    # Act / Assert: a second Ledger without its env is the first one under another name
    with pytest.raises(ValidationError, match="run the same engine"):
        _ = two_ledgers(tmp_path, judge_env={})


def test_a_step_runs_again_when_its_engine_env_changes(tmp_path: Path) -> None:
    # Arrange
    old = by_key(xr.plan(two_ledgers(tmp_path), RUN_SH, HARNESS))
    for key in ("dev/ledger-judge", "locomo/ledger-judge", "locomo-judge/ledger-judge", "longmemeval/ledger-judge"):
        finish(old[key])
    other_model = {**JUDGE_ENV, "CORTEX_LEDGER_JUDGE_MODEL": "other"}

    # Act
    new = by_key(xr.plan(two_ledgers(tmp_path, judge_env=other_model), RUN_SH, HARNESS))

    # Assert
    assert xr.state(old["locomo/ledger-judge"]) == "done"
    for key in ("dev/ledger-judge", "locomo/ledger-judge", "locomo-judge/ledger-judge", "longmemeval/ledger-judge"):
        assert new[key].argv == old[key].argv
        assert xr.state(new[key]) == "todo"


def test_a_step_record_written_before_engine_envs_existed_still_counts(tmp_path: Path) -> None:
    # Arrange: a finished step whose record has no env field
    step = one_step(tmp_path)
    write_json(step.out / "summary.json", {})
    write_json(step.out / xr.STEP_FILE, {"argv": list(step.argv), "summary": "summary.json"})

    # Act / Assert
    assert xr.state(step) == "done"
