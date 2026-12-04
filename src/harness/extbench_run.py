"""Run every engine over the dev set, LoCoMo and LongMemEval-S from one config (harness #69).

This only chains commands that already exist and reads what they write. The dev set goes through
`harness run`; LoCoMo and LongMemEval-S go through `tools/extbench`, where a model answers and a
model judges. Those are not the pre-registered measurement, so their outputs stay in their own
run directories and the summary names them as extbench results.

Each step is one subprocess. A step whose summary was written by an attempt with its current
command line is done and is skipped; a step stopped part-way is run again with `--resume` on the
answers it had written. A step whose command line changed starts again from nothing. A failed
step is recorded and the others still run.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from harness.config import StrictModel
from harness.yamlio import load_yaml

ENGINE_ARM = "engine:"
OSS_ARM = "oss:"
_MODEL_SPEC = re.compile(r"(openai|claude-cli):.+")

StepKind = Literal["dev", "locomo", "locomo-judge", "longmemeval"]
# Variables the runner sets on a step itself; an engine's env must not override them.
RUNNER_ENV = frozenset({"PYTHONPATH", "EXTBENCH_ROOT", "EXTBENCH_CORE"})
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
_CREDENTIAL = re.compile(r"KEY|TOKEN|SECRET|PASSWORD")


class EngineSpec(StrictModel):
    """One engine of the comparison.

    Attributes:
        id: Short name used in output directories and the summary.
        arm: The extbench arm: `engine:<module>:<Class>`, `oss:mem0`, `oss:hindsight`, `none` or `full`.
        core: A core checkout's `src` directory to import cortex-mem from (`EXTBENCH_CORE`, and
            `PYTHONPATH` for the dev run); None for the core the harness pins.
        env: Variables set for this engine's steps only, e.g. the Ledger judge's
            `CORTEX_LEDGER_JUDGE_*`, so one comparison can hold an engine with and without them.
            Credentials are refused: this file is shared, the shell is not.
    """

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    arm: str = Field(pattern=r"^(engine:[\w.]+:\w+|oss:(mem0|hindsight)|none|full)$")
    core: Path | None = None
    env: dict[str, str] = Field(default_factory=dict)

    @field_validator("env")
    @classmethod
    def _env_names(cls, env: dict[str, str]) -> dict[str, str]:
        for name in sorted(env):
            if not _ENV_NAME.match(name):
                raise ValueError(f"env name {name!r} must be upper case letters, digits and underscores")
            if name in RUNNER_ENV:
                raise ValueError(f"env must not set {name}: the runner sets it")
            if _CREDENTIAL.search(name):
                raise ValueError(f"{name} looks like a credential; set it in the shell, not in the config")
        return env

    @property
    def runs_as(self) -> tuple[str, str | None, tuple[tuple[str, str], ...]]:
        """What makes two entries different engines: the arm, the core and the env."""
        return self.arm, None if self.core is None else str(self.core), tuple(sorted(self.env.items()))

    @property
    def dev_engine(self) -> str | None:
        """The `harness run --engine` value, or None for the bounds, which the dev set has no use for."""
        if self.arm.startswith(ENGINE_ARM):
            return self.arm[len(ENGINE_ARM) :]
        if self.arm.startswith(OSS_ARM):
            return self.arm[len(OSS_ARM) :]
        return None


class DevSpec(StrictModel):
    """The dev-set run: `harness run` with the engines as extra engines."""

    scenarios: list[Path] = Field(min_length=1)
    config: Path = Path("config/eval-v0.1.yaml")
    blind_seed: int | None = None


class LocomoSpec(StrictModel):
    """LoCoMo through `run.sh locomo`, then `run.sh judge` on its answers."""

    data: Path
    categories: str = Field(default="1,2,3,4", pattern=r"^[1-5](,[1-5])*$")
    only: str | None = None
    per_category: int | None = Field(default=None, ge=1)


class LongMemEvalSpec(StrictModel):
    """LongMemEval-S through `run.sh longmemeval`."""

    data: Path | None = None
    questions: int | None = Field(default=None, ge=1)
    types: str | None = None


class ExtbenchRunConfig(StrictModel):
    """Everything one comparison needs; see `tools/extbench/all-engines.example.yaml`.

    Attributes:
        name: Prefix of every output directory of this comparison.
        root: The extbench directory (`EXTBENCH_ROOT`: cache, runs, stored-history markers).
        reader: The reader model spec, `openai:<model>` or `claude-cli:<model>`, e.g. `openai:qwen`.
        judge: The judge model spec, in the same form; a different family from the reader avoids
            self-grading.
        k: Texts each memory hands over per question.
        price: Reader and judge USD per million input,output tokens (`0,0` for local models).
        per_record: Estimated USD a tool spends storing one record (0 for local models).
        budget: Total estimated USD for the extbench steps; None for no limit.
    """

    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    root: Path
    reader: str = Field(min_length=1)
    judge: str = Field(min_length=1)
    k: int = Field(default=20, ge=1)
    price: str = Field(default="0,0", pattern=r"^\d+(\.\d+)?,\d+(\.\d+)?$")
    per_record: float = Field(default=0.0, ge=0)
    budget: float | None = Field(default=None, ge=0)
    engines: list[EngineSpec] = Field(min_length=1)
    dev: DevSpec | None = None
    locomo: LocomoSpec | None = None
    longmemeval: LongMemEvalSpec | None = None

    @field_validator("reader", "judge")
    @classmethod
    def _backend_named(cls, spec: str) -> str:
        # The LoCoMo judge would take a bare Claude model name, but LongMemEval passes the spec to
        # the extbench backends as it is, so a bare name fails there, after hours of earlier steps.
        if _MODEL_SPEC.fullmatch(spec) is None:
            raise ValueError(f"must be openai:<model> or claude-cli:<model>, got {spec!r}")
        return spec

    @model_validator(mode="after")
    def _unique_ids(self) -> "ExtbenchRunConfig":
        ids = [e.id for e in self.engines]
        if len(ids) != len(set(ids)):
            raise ValueError(f"engine ids must be unique: {sorted(ids)}")
        seen: dict[tuple[str, str | None, tuple[tuple[str, str], ...]], str] = {}
        for engine in self.engines:
            if (twin := seen.setdefault(engine.runs_as, engine.id)) != engine.id:
                raise ValueError(f"engines {twin} and {engine.id} run the same engine: same arm, core and env")
        return self


def load_run_config(path: Path) -> ExtbenchRunConfig:
    """Read and validate a comparison config.

    Raises:
        pydantic.ValidationError: If a key is unknown or a value is out of range.
        yaml.YAMLError: If the YAML is invalid or a key appears twice.
    """
    return ExtbenchRunConfig.model_validate(load_yaml(path.read_text(encoding="utf-8")) or {})


@dataclass(frozen=True)
class Step:
    """One subprocess of the comparison.

    Attributes:
        key: `<kind>/<engine ids>`, unique within a comparison.
        kind: Which command this is.
        argv: The command line.
        env: Variables set on top of the current environment.
        out: The directory the step writes; `summary.json` there (for dev: in a subdirectory) marks it done.
        engines: The engine ids the step covers.
        budgeted: Whether the step takes `--budget` (the remaining amount at the time it starts).
        after: The key of a step that must be done first.
        reads: The command line of the step whose outputs this one reads; a change there makes
            this step's outputs stale although its own command line is the same.
        engine_env: The engines' own `env`, sorted; a change makes the outputs stale like a
            changed command line. Only its hash is written down.
    """

    key: str
    kind: StepKind
    argv: tuple[str, ...]
    env: Mapping[str, str]
    out: Path
    engines: tuple[str, ...]
    budgeted: bool = False
    after: str | None = None
    reads: tuple[str, ...] = ()
    engine_env: tuple[tuple[str, str], ...] = ()

    @property
    def reads_digest(self) -> str | None:
        """A short hash of `reads`, or None when the step reads no other step."""
        return _digest(list(self.reads)) if self.reads else None

    @property
    def env_digest(self) -> str | None:
        """A short hash of `engine_env`, or None when the engines set none (as before envs existed)."""
        return _digest([list(item) for item in self.engine_env]) if self.engine_env else None


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()[:16]


def _run_dir(cfg: ExtbenchRunConfig, kind: str, suffix: str) -> tuple[str, Path]:
    name = f"{cfg.name}-{kind}-{suffix}"
    return name, cfg.root / "runs" / name


def _engine_env(cfg: ExtbenchRunConfig, engine: EngineSpec) -> dict[str, str]:
    env = {**engine.env, "EXTBENCH_ROOT": str(cfg.root)}
    if engine.core is not None:
        env["EXTBENCH_CORE"] = str(engine.core)
    return env


def _dev_steps(cfg: ExtbenchRunConfig, harness: Path) -> list[Step]:
    if cfg.dev is None:
        return []
    # One `harness run` per core and env: a process imports one core and has one environment.
    # Each OSS engine runs alone: a dev step cannot resume, and these are the slow ones, so one
    # stopping must not discard another's finished results.
    groups: dict[tuple[Path | None, tuple[tuple[str, str], ...], str | None], list[EngineSpec]] = {}
    for engine in cfg.engines:
        if engine.dev_engine is not None:
            alone = engine.id if engine.arm.startswith(OSS_ARM) else None
            groups.setdefault((engine.core, tuple(sorted(engine.env.items())), alone), []).append(engine)
    steps: list[Step] = []
    for n, ((core, engine_env, _), engines) in enumerate(groups.items()):
        _, out = _run_dir(cfg, "dev", str(n + 1))
        argv = [str(harness), "run", "--config", str(cfg.dev.config), "--out", str(out)]
        for scenarios in cfg.dev.scenarios:
            argv += ["--scenarios", str(scenarios)]
        for engine in engines:
            argv += ["--engine", engine.dev_engine or ""]
        if cfg.dev.blind_seed is not None:  # one seed for every group, so the comparison can be reproduced
            argv += ["--blind-seed", str(cfg.dev.blind_seed)]
        # Ahead of any PYTHONPATH already set, so this core is the one imported.
        inherited = os.environ.get("PYTHONPATH")
        env = dict(engine_env)
        if core is not None:
            env["PYTHONPATH"] = os.pathsep.join(p for p in (str(core), inherited) if p)
        ids = tuple(e.id for e in engines)
        steps.append(Step(f"dev/{'+'.join(ids)}", "dev", tuple(argv), env, out, ids, engine_env=engine_env))
    return steps


def _locomo_steps(cfg: ExtbenchRunConfig, run_sh: Path, engine: EngineSpec) -> list[Step]:
    if cfg.locomo is None:
        return []
    spec = cfg.locomo
    name, out = _run_dir(cfg, "locomo", engine.id)
    argv = [str(run_sh), "locomo", "--data", str(spec.data), "--model", cfg.reader, "--arm", engine.arm,
            "--k", str(cfg.k), "--categories", spec.categories, "--name", name, "--price", cfg.price,
            "--per-record", str(cfg.per_record)]
    if spec.only:
        argv += ["--only", spec.only]
    if spec.per_category:
        argv += ["--per-category", str(spec.per_category)]
    env = _engine_env(cfg, engine)
    engine_env = tuple(sorted(engine.env.items()))
    run = Step(f"locomo/{engine.id}", "locomo", tuple(argv), env, out, (engine.id,), budgeted=True,
               engine_env=engine_env)
    judged_name, judged_out = _run_dir(cfg, "locomo", f"{engine.id}-judged")
    judge_argv = (str(run_sh), "judge", "--model", cfg.judge, "--name", judged_name,
                  "--answers", str(out / "answers.jsonl"))
    judge = Step(f"locomo-judge/{engine.id}", "locomo-judge", judge_argv, env, judged_out, (engine.id,),
                 after=run.key, reads=run.argv, engine_env=engine_env)
    return [run, judge]


def _longmemeval_steps(cfg: ExtbenchRunConfig, run_sh: Path, engine: EngineSpec) -> list[Step]:
    if cfg.longmemeval is None:
        return []
    spec = cfg.longmemeval
    name, out = _run_dir(cfg, "longmemeval", engine.id)
    argv = [str(run_sh), "longmemeval", "--model", cfg.reader, "--judge-model", cfg.judge, "--arm", engine.arm,
            "--k", str(cfg.k), "--name", name, "--price", cfg.price, "--per-record", str(cfg.per_record)]
    if spec.data is not None:
        argv += ["--data", str(spec.data)]
    if spec.questions is not None:
        argv += ["--questions", str(spec.questions)]
    if spec.types:
        argv += ["--types", spec.types]
    return [Step(f"longmemeval/{engine.id}", "longmemeval", tuple(argv), _engine_env(cfg, engine), out,
                 (engine.id,), budgeted=True, engine_env=tuple(sorted(engine.env.items())))]


def absolute_paths(cfg: ExtbenchRunConfig, base: Path) -> ExtbenchRunConfig:
    """The config with every path made absolute against `base`.

    `run.sh` changes into `tools/extbench` before it runs, so a relative path in the config would
    name a different file there than where the comparison was started.
    """
    def fix(path: Path) -> Path:
        return path if path.is_absolute() else base / path

    update: dict[str, object] = {
        "root": fix(cfg.root),
        "engines": [e.model_copy(update={"core": None if e.core is None else fix(e.core)}) for e in cfg.engines],
    }
    if cfg.dev is not None:
        update["dev"] = cfg.dev.model_copy(update={
            "scenarios": [fix(p) for p in cfg.dev.scenarios], "config": fix(cfg.dev.config),
        })
    if cfg.locomo is not None:
        update["locomo"] = cfg.locomo.model_copy(update={"data": fix(cfg.locomo.data)})
    if cfg.longmemeval is not None and cfg.longmemeval.data is not None:
        update["longmemeval"] = cfg.longmemeval.model_copy(update={"data": fix(cfg.longmemeval.data)})
    return cfg.model_copy(update=update)


def plan(cfg: ExtbenchRunConfig, run_sh: Path, harness: Path, base: Path | None = None) -> list[Step]:
    """Every step of the comparison, in the order they run: dev first, then per engine.

    Relative paths in `cfg` are taken against `base` (default: the current directory).
    """
    cfg = absolute_paths(cfg, Path.cwd() if base is None else base)
    steps = _dev_steps(cfg, harness)
    for engine in cfg.engines:
        steps += _locomo_steps(cfg, run_sh, engine)
        steps += _longmemeval_steps(cfg, run_sh, engine)
    return steps


STEP_FILE = "extbench-step.json"  # the command line a step's outputs were made with, and its summary
SPENT_FILE = "extbench-spent.json"  # estimated USD of every attempt of a step
EARLIER = "answers.earlier.jsonl"  # every answer a step has written, across attempts
StepState = Literal["todo", "partial", "done"]


class LaxModel(BaseModel):
    """Reads only the fields it names from a file another command wrote."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore")


def read_model[T: BaseModel](model: type[T], path: Path) -> T | None:
    """The file at `path` as `model`, or None when it is missing or not in that shape."""
    if not path.is_file():
        return None
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError:
        return None


class _StepRecord(LaxModel):
    """What `STEP_FILE` holds.

    Attributes:
        argv: The command line of the attempts whose outputs are in the step's directory.
        reads: `Step.reads_digest` when they were made.
        env: `Step.env_digest` when they were made.
        summary: The summary an attempt with this command line wrote, relative to the step's
            directory; None until one has.
    """

    argv: list[str]
    reads: str | None = None
    env: str | None = None
    summary: str | None = None

    def matches(self, step: Step) -> bool:
        """Whether outputs made under this record are outputs of `step` as it is now."""
        return self.argv == list(step.argv) and self.reads == step.reads_digest and self.env == step.env_digest


class _Progress(LaxModel):
    estimated_usd: float = 0.0
    skipped_for_budget: list[list[str]] = Field(default_factory=list)
    failed: list[list[str]] = Field(default_factory=list)


class _Ledger(LaxModel):
    attempts: list[float] = Field(default_factory=list)


def summary_candidates(step: Step) -> list[Path]:
    """Every summary file in the step's directory (for dev: one per run directory), in name order."""
    if not step.out.is_dir():
        return []
    if step.kind == "dev":
        return sorted(step.out.glob("*/summary.json"))
    path = step.out / "summary.json"
    return [path] if path.is_file() else []


def write_record(step: Step, summary: Path | None) -> None:
    """Record that the step's outputs are made with its current command line, and which summary is its own."""
    record = _StepRecord(argv=list(step.argv), reads=step.reads_digest, env=step.env_digest,
                         summary=None if summary is None else summary.relative_to(step.out).as_posix())
    step.out.mkdir(parents=True, exist_ok=True)
    _ = (step.out / STEP_FILE).write_text(record.model_dump_json() + "\n", encoding="utf-8")


def summary_path(step: Step) -> Path | None:
    """The summary an attempt with the step's current command line wrote, or None.

    Only the file named in `STEP_FILE` counts, so a summary left by an older command line, or
    (for dev) another run directory, is never read as this step's.
    """
    record = read_model(_StepRecord, step.out / STEP_FILE)
    if record is None or record.summary is None or not record.matches(step):
        return None
    path = step.out / record.summary
    return path if path.is_file() else None


def state(step: Step) -> StepState:
    """Whether a step is still to run, ran but left questions out, or is done.

    Its outputs count only when they were made with the step's current command line (and, for
    the judge, its LoCoMo run's), so a changed model, `k` or question count runs it again. A
    summary that lists questions skipped for the budget or failed is partial: running again
    resumes it.
    """
    summary = summary_path(step)
    if summary is None:
        return "todo"
    progress = read_model(_Progress, summary)
    if progress is None:
        return "todo"
    return "partial" if progress.skipped_for_budget or progress.failed else "done"


def is_done(step: Step) -> bool:
    """Whether the step's output is complete and made with its current command line."""
    return state(step) == "done"


def spent(steps: Sequence[Step]) -> float:
    """Estimated USD of every recorded attempt of the budgeted steps.

    An attempt that ended without writing its summary left no estimate and is not counted, and
    the LoCoMo judge reports no cost; the budget is an estimate, not a bill.
    """
    total = 0.0
    for step in steps:
        ledger = read_model(_Ledger, step.out / SPENT_FILE) if step.budgeted else None
        total += sum(ledger.attempts) if ledger else 0.0
    return total


class _AnswerKey(LaxModel):
    arm: str
    conversation: str | None = None
    q: int | None = None
    question_id: str | None = None


def _answer_lines(path: Path) -> list[tuple[tuple[str, str | None, int | None, str | None], str]]:
    if not path.is_file():
        return []
    out: list[tuple[tuple[str, str | None, int | None, str | None], str]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            key = _AnswerKey.model_validate_json(line)
        except ValidationError:
            continue  # a line cut off by a crash
        out.append(((key.arm, key.conversation, key.q, key.question_id), line))
    return out


def merge_answers(step: Step) -> Path | None:
    """Fold the step's current answers into `answers.earlier.jsonl`; return it, or None when empty.

    The runners empty `answers.jsonl` when they start, so every answer an attempt wrote is kept
    here before the next one. Copies, never moves: an attempt that dies at once loses nothing. A
    later line for the same question replaces an earlier one.
    """
    earlier = step.out / EARLIER
    merged = dict(_answer_lines(earlier) + _answer_lines(step.out / "answers.jsonl"))
    if not merged:
        return None
    tmp = earlier.with_suffix(".tmp")
    _ = tmp.write_text("".join(line + "\n" for line in merged.values()), encoding="utf-8")
    _ = tmp.replace(earlier)
    return earlier


@dataclass
class Outcome:
    """What happened to one step."""

    key: str
    status: Literal["done", "incomplete", "skipped", "failed", "blocked"]
    detail: str = ""


Runner = Callable[[Sequence[str], Mapping[str, str]], int]


def run_subprocess(argv: Sequence[str], env: Mapping[str, str]) -> int:
    """Run one step with `env` on top of this process's environment; return its exit code."""
    return subprocess.run(list(argv), env={**os.environ, **env}, check=False).returncode


def _mtimes(step: Step) -> dict[Path, int]:
    return {path: path.stat().st_mtime_ns for path in summary_candidates(step)}


def _written(step: Step, before: Mapping[Path, int]) -> Path | None:
    """The summary the attempt just wrote: new or changed since `before`; the last by name if several."""
    changed = [path for path, mtime in _mtimes(step).items() if before.get(path) != mtime]
    return changed[-1] if changed else None


@dataclass
class Execution:
    """Steps run in order; `outcomes` says what became of each."""

    steps: Sequence[Step]
    budget: float | None
    runner: Runner = run_subprocess
    rerun: bool = False
    outcomes: list[Outcome] = field(default_factory=list)

    def run(self) -> list[Outcome]:
        """Run every step that is not done, continuing past failures."""
        failed: set[str] = set()
        for step in self.steps:
            if step.after in failed:
                self.outcomes.append(Outcome(step.key, "blocked", f"{step.after} did not finish"))
                failed.add(step.key)
                continue
            if not self.rerun and state(step) == "done":
                self.outcomes.append(Outcome(step.key, "skipped", "already done"))
                continue
            outcome = self._attempt(step)
            self.outcomes.append(outcome)
            if outcome.status != "done":
                failed.add(step.key)
        return self.outcomes

    def _attempt(self, step: Step) -> Outcome:
        record = read_model(_StepRecord, step.out / STEP_FILE)
        resuming = not self.rerun and record is not None and record.matches(step)
        if not resuming:
            self._clear(step)
            write_record(step, None)
        argv = list(step.argv) + (self._resume_args(step) if resuming else []) + self._budget_args(step)
        before = _mtimes(step)
        code = self.runner(argv, step.env)
        if (summary := _written(step, before)) is not None:
            self._record_spend(step, summary)
            write_record(step, summary)
        now = state(step)
        if code == 0 and now == "done":
            return Outcome(step.key, "done")
        if code == 0 and now == "partial":
            return Outcome(step.key, "incomplete", "questions skipped for the budget or failed; run again to resume")
        return Outcome(step.key, "failed", f"exit code {code}")

    def _clear(self, step: Step) -> None:
        """Remove what an older command line or attempt left, before a run from scratch.

        `SPENT_FILE` stays: what was spent counts against the budget whatever it bought. Dev run
        directories stay too; `summary_path` reads only the one `STEP_FILE` names.
        """
        names = (STEP_FILE,) if step.kind == "dev" else (STEP_FILE, "summary.json", "answers.jsonl", EARLIER)
        for name in names:
            (step.out / name).unlink(missing_ok=True)

    def _record_spend(self, step: Step, summary: Path) -> None:
        progress = read_model(_Progress, summary)
        if not step.budgeted or progress is None:
            return
        ledger = read_model(_Ledger, step.out / SPENT_FILE) or _Ledger()
        attempts = [*ledger.attempts, progress.estimated_usd]
        _ = (step.out / SPENT_FILE).write_text(json.dumps({"attempts": attempts}) + "\n", encoding="utf-8")

    def _resume_args(self, step: Step) -> list[str]:
        if step.kind not in ("locomo", "longmemeval"):
            return []
        earlier = merge_answers(step)
        return [] if earlier is None else ["--resume", str(earlier)]

    def _budget_args(self, step: Step) -> list[str]:
        if not step.budgeted or self.budget is None:
            return []
        return ["--budget", f"{max(0.0, self.budget - spent(self.steps)):.4f}"]


def default_paths() -> tuple[Path, Path]:
    """`tools/extbench/run.sh` of this checkout and the `harness` command of this environment.

    Raises:
        FileNotFoundError: If either is missing (e.g. an installed harness without `tools/`).
    """
    run_sh = Path(__file__).resolve().parents[2] / "tools" / "extbench" / "run.sh"
    harness = Path(sys.executable).parent / "harness"
    for path in (run_sh, harness):
        if not path.is_file():
            raise FileNotFoundError(f"{path} not found; run from a harness checkout with `uv run`")
    return run_sh, harness
