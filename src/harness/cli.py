"""The `harness` command line: scenario check and manifest, selfcheck, run, seeds, bench and extbench."""

import json
import os
import secrets
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer
from pydantic import ValidationError

from harness.config import EvalConfig, config_hash, load_config
from harness.contract import BaseEngine, EngineInfo
from harness.engines import BASELINES, OSS_ENGINES, make_engine
from harness.metrics import compute_metrics, flip_rate
from harness.replay import DEFAULT_BLIND_KEY, ScenarioRun, blind_key, error_kind_of, run_scenario
from harness.report import ApprovedSet, RunMeta, harness_version, jsonable, machine_info, write_report
from harness.scenario.load import (
    ScenarioLoadError,
    ScenarioSet,
    approval_issue,
    load_set,
    read_scenario,
)
from harness.scenario.manifest import (
    MANIFEST_NAME,
    ManifestError,
    build_manifest,
    check_manifest,
    dump_manifest,
    find_manifest,
    read_manifest,
)
from harness.scenario.model import EXT_FAMILIES, Scenario
from harness.scenario.validate import Issue, validate_scenario
from harness.seeds import write_seed_report
from harness.selection import EngineScore, rank
from harness.selfcheck import CheckResult, check_discrimination, run_selfcheck

if TYPE_CHECKING:
    from harness.bench.config import BenchConfig
    from harness.bench.dataset import Converted
    from harness.bench.run import BenchRun, DatasetFacts

NO_SCENARIOS = "승인된 시나리오가 없습니다. 초안을 포함하려면 --include-drafts"
SCENARIOS_DIR_ENV = "HARNESS_SCENARIOS_DIR"
# The scenario repository's command that writes stress variants, as drafts.
STRESS_BUILD_COMMAND = "scenarios stress build"
NO_SET_DIR = "error: scenario set directory does not exist: {path}"

app = typer.Typer(help="Memory evaluation harness.", no_args_is_help=True)
scenario_app = typer.Typer(help="Scenario files.", no_args_is_help=True)
app.add_typer(scenario_app, name="scenario")
bench_app = typer.Typer(help="External benchmarks converted into scenarios.", no_args_is_help=True)
app.add_typer(bench_app, name="bench")
extbench_app = typer.Typer(
    help="Every engine over the dev set, LoCoMo and LongMemEval-S (tools/extbench: models answer and judge; "
    + "not the pre-registered measurement).",
    no_args_is_help=True,
)
app.add_typer(extbench_app, name="extbench")

ScenariosOpt = Annotated[
    list[Path] | None,
    typer.Option("--scenarios", help="Scenario directory or file (repeatable)."),
]
ScenariosDirOpt = Annotated[
    Path | None,
    typer.Option(
        "--scenarios-dir",
        help=f"Scenario set directory of a scenario checkout, checked against its {MANIFEST_NAME} "
        + f"(default: ${SCENARIOS_DIR_ENV}). Use instead of --scenarios.",
    ),
]
ConfigOpt = Annotated[Path, typer.Option("--config", help="Evaluation config YAML.")]
DraftsOpt = Annotated[
    bool, typer.Option("--include-drafts", help="Also evaluate draft scenarios.")
]
SealedOpt = Annotated[
    bool,
    typer.Option(
        "--sealed", help="Keep scenario content out of the terminal and the report."
    ),
]


def _fail(message: str, code: int) -> typer.Exit:
    typer.echo(message)
    return typer.Exit(code)


def _echo_issue(where: str, issue: Issue) -> None:
    typer.echo(f"{where}: {issue.level} {issue.code} {issue.message}")


# ---- scenario check ---------------------------------------------------------------------------


def _yaml_files(path: Path) -> list[Path]:
    return sorted(path.rglob("*.yaml")) if path.is_dir() else [path]


@scenario_app.command("check")
def scenario_check(
    paths: Annotated[list[Path], typer.Argument(help="Scenario files or directories.")],
    include_drafts: Annotated[  # pyright: ignore[reportUnusedParameter]  # a documented no-op flag
        bool, typer.Option("--include-drafts", help="No-op: drafts are always checked.")
    ] = False,
    config: ConfigOpt = Path("config/eval-v0.1.yaml"),
) -> None:
    """Validate scenarios (drafts included) and check that each one discriminates between baselines.

    An approved file is also checked against the hash recorded at approval: edited since is an
    error (`approved_content_changed`); no usable hash is an error for an LLM-authored file
    (`llm_approval_unhashed`) and a warning (`approval_unverified`) for a human-authored one.
    """
    cfg = _config(config)
    failed = False
    for root in paths:
        if not root.exists():
            typer.echo(f"{root}: error load no such file or directory")
            failed = True
            continue
        for path in _yaml_files(root):
            try:
                raw, scenario = read_scenario(path)
            except ScenarioLoadError as e:
                typer.echo(f"{path}: error load {e.message}")
                failed = True
                continue
            if scenario.review.status == "rejected":
                typer.echo(f"{path}: rejected (review status; checked anyway)")
            approval = approval_issue(raw, scenario)
            issues = [approval] if approval is not None else []
            issues += validate_scenario(scenario)
            if not any(
                i.level == "error" for i in issues
            ):  # engines may not cope with a broken scenario
                issues += check_discrimination(scenario, cfg)
            for issue in issues:
                _echo_issue(str(path), issue)
            failed = failed or any(i.level == "error" for i in issues)
    if failed:
        raise typer.Exit(1)


@scenario_app.command("manifest")
def scenario_manifest(
    scenarios_dir: Annotated[Path, typer.Argument(help="Scenario set directory.")],
    set_name: Annotated[str, typer.Option("--set-name", help="Name of the scenario set.")],
) -> None:
    """Print the scenarios-manifest.json that describes the approved files under a directory.

    The hash covers approved files only, with paths relative to the directory, which is what
    `--scenarios-dir` checks. Write the output next to the set or in a parent directory.
    """
    if not scenarios_dir.is_dir():
        raise _fail(NO_SET_DIR.format(path=scenarios_dir), 2)
    approved = _load_set([scenarios_dir], False, sealed=False)
    for line in approved.warnings:  # the manifest vouches for these files, so show what is off
        typer.echo(line, err=True)
    try:  # the model holds the set_name rule, so the command and the reader cannot disagree
        manifest = build_manifest(set_name, approved, datetime.now(UTC).replace(microsecond=0))
    except ValidationError as e:
        raise _fail(f"error: --set-name {set_name!r} does not fit the manifest schema", 2) from e
    typer.echo(dump_manifest(manifest), nl=False)


# ---- shared steps for selfcheck and run --------------------------------------------------------


def _config(config: Path) -> EvalConfig:
    try:
        return load_config(config)
    except Exception as e:
        raise _fail(f"error: cannot load config {config}: {e}", 2) from e


# What `--sealed` says about a load error: one fixed sentence per error code, never the path,
# a scenario id or the parser's text.
_SEALED_LOAD_ERRORS = {
    "load": "a scenario file failed to load",
    "approved_content_changed": "an approved scenario file was edited after its approval",
    "approved_hash_missing": "an approved scenario file was approved by hand, without a recorded approval hash",
    "llm_approval_unhashed": "an approved LLM-authored scenario file has no usable approval hash",
}


# Where the scenarios come from: the `--scenarios` roots as given (a tuple), or the set directory
# of a scenario checkout (a Path), which is checked against its manifest.
_ScenarioSource = tuple[Path, ...] | Path


def _scenario_source(scenarios: list[Path] | None, scenarios_dir: Path | None) -> _ScenarioSource:
    """Resolve `--scenarios`, `--scenarios-dir` and `$HARNESS_SCENARIOS_DIR`; exit 2 on bad input.

    `--scenarios` wins over `$HARNESS_SCENARIOS_DIR`, so a set variable does not get in the way
    of the in-repository sets; giving both options is an error.
    """
    if scenarios and scenarios_dir is not None:
        raise _fail("error: give --scenarios or --scenarios-dir, not both", 2)
    if scenarios:
        for root in scenarios:
            if not root.exists():
                raise _fail(f"error: scenario path does not exist: {root}", 2)
        return tuple(scenarios)
    from_env = scenarios_dir is None and bool(os.environ.get(SCENARIOS_DIR_ENV))
    if from_env:
        scenarios_dir = Path(os.environ[SCENARIOS_DIR_ENV])
    if scenarios_dir is None:
        raise _fail(f"error: give --scenarios or --scenarios-dir (or set {SCENARIOS_DIR_ENV})", 2)
    if not scenarios_dir.is_dir():
        source = f" (from ${SCENARIOS_DIR_ENV})" if from_env else ""
        raise _fail(NO_SET_DIR.format(path=scenarios_dir) + source, 2)
    return scenarios_dir


def _load_set(roots: list[Path], include_drafts: bool, sealed: bool) -> ScenarioSet:
    try:
        return load_set(roots, include_drafts)
    except ScenarioLoadError as e:
        if sealed:  # the path and the parser message can reveal scenario content
            what = _SEALED_LOAD_ERRORS.get(e.code, _SEALED_LOAD_ERRORS["load"])
            raise _fail(f"error {e.code}: {what} (details hidden by --sealed)", 1) from e
        raise _fail(f"{e.path}: error {e.code} {e.message}", 1) from e


def _load_checked(scenarios_dir: Path, include_drafts: bool, sealed: bool) -> tuple[ScenarioSet, ApprovedSet | None]:
    """Load a scenario checkout's set after checking its approved files against the manifest.

    A manifest that does not read or does not match ends the command with exit code 2. Without a
    manifest the set loads with a warning, since nothing vouches for it; the report records that
    the set was not verified. Returns the set and, if it was verified, what the manifest vouches for.
    """
    manifest_path = find_manifest(scenarios_dir)
    if manifest_path is None:
        typer.echo(
            f"warning: no {MANIFEST_NAME} in {scenarios_dir} or its parents up to the checkout root; "
            + "the scenario set is not checked against a manifest",
            err=True,
        )
        return _load_set([scenarios_dir], include_drafts, sealed), None
    try:
        manifest = read_manifest(manifest_path)
        approved = _load_set([scenarios_dir], False, sealed)
        check_manifest(manifest_path, manifest, approved, scenarios_dir)
    except ManifestError as e:
        raise _fail(f"error manifest: {e}", 2) from e
    loaded = _load_set([scenarios_dir], True, sealed) if include_drafts else approved
    return loaded, ApprovedSet(manifest.scenario_set_sha256, manifest.approved_count)


@dataclass(frozen=True)
class _Loaded:
    """What `_load` read: the config, the set, and for the report its roots and approved set.

    Attributes:
        cfg: The evaluation config.
        scenarios: The scenario set.
        roots: The directories or files the set was loaded from.
        approved: What the manifest vouched for, when the set was verified against one.
    """

    cfg: EvalConfig
    scenarios: ScenarioSet
    roots: tuple[Path, ...]
    approved: ApprovedSet | None


def _load(
    scenarios: list[Path] | None,
    scenarios_dir: Path | None,
    config: Path,
    include_drafts: bool,
    sealed: bool,
) -> _Loaded:
    """Load the config and the scenario set."""
    source = _scenario_source(scenarios, scenarios_dir)
    cfg = _config(config)
    approved: ApprovedSet | None = None
    match source:
        case Path() as set_dir:
            roots = (set_dir,)
            loaded, approved = _load_checked(set_dir, include_drafts, sealed)
        case tuple() as roots:
            loaded = _load_set(list(roots), include_drafts, sealed)
    if sealed and loaded.warnings:  # the lines name files
        typer.echo(
            f"warning: {len(loaded.warnings)} scenario file warning(s), such as approvals that "
            "cannot be verified (details hidden by --sealed)",
            err=True,
        )
    elif loaded.warnings:
        for line in loaded.warnings:
            typer.echo(line, err=True)
    return _Loaded(cfg, loaded, roots, approved)


def _validate_all(scenarios: list[Scenario], sealed: bool) -> None:
    """Print every issue (sealed: only a count per issue code); exit 1 if any is an error."""
    found: list[tuple[str, Issue]] = []
    for dup, n in Counter(s.id for s in scenarios).items():
        if n > 1:
            found.append(
                (
                    dup,
                    Issue.error(
                        "duplicate_scenario_id",
                        f"scenario id appears {n} times",
                    ),
                )
            )
    for s in scenarios:
        found += [(s.id, issue) for issue in validate_scenario(s)]
    if sealed:
        for (level, code), n in Counter((i.level, i.code) for _, i in found).items():
            typer.echo(f"{level} {code}: {n}")
    else:
        for where, issue in found:
            _echo_issue(where, issue)
    if any(issue.level == "error" for _, issue in found):
        raise typer.Exit(1)


def _echo_checks(checks: list[CheckResult], sealed: bool) -> None:
    for c in checks:
        status = "PASS" if c.ok else "FAIL"
        typer.echo(
            f"{status}  {c.name}" if sealed else f"{status}  {c.name}  {c.detail}"
        )


def _selfcheck(
    scenarios: ScenarioSet, cfg: EvalConfig, sealed: bool, key: bytes = DEFAULT_BLIND_KEY
) -> tuple[list[CheckResult], dict[str, list[ScenarioRun]]]:
    if not scenarios.scenarios:
        raise _fail(NO_SCENARIOS, 2)
    _validate_all(scenarios.scenarios, sealed)
    return run_selfcheck(scenarios.scenarios, cfg, key)


@app.command()
def selfcheck(
    scenarios: ScenariosOpt = None,
    scenarios_dir: ScenariosDirOpt = None,
    config: ConfigOpt = Path("config/eval-v0.1.yaml"),
    include_drafts: DraftsOpt = False,
    sealed: SealedOpt = False,
) -> None:
    """Check that the four baselines order as designed on these scenarios."""
    got = _load(scenarios, scenarios_dir, config, include_drafts, sealed)
    cfg, loaded = got.cfg, got.scenarios
    checks, _ = _selfcheck(loaded, cfg, sealed)
    _echo_checks(checks, sealed)
    if not all(c.ok for c in checks):
        raise typer.Exit(1)


# ---- run --------------------------------------------------------------------------------------


def _checked_info(engine: BaseEngine) -> EngineInfo:
    """Return `engine.info()` after checking that it is an `EngineInfo` the report can write.

    Raises:
        TypeError: If `info()` returns something else, or a config the report cannot write as
            JSON (checked with the report's own conversion, `report.jsonable`).
    """
    info = engine.info()
    if not isinstance(info, EngineInfo):  # pyright: ignore[reportUnnecessaryIsInstance]  # third-party engines may return anything
        raise TypeError(f"info() returned {type(info).__name__}, expected EngineInfo")
    try:
        _ = json.dumps(jsonable(info))  # the same conversion the report uses
    except (TypeError, ValueError) as e:
        raise TypeError(f"info() is not JSON-serializable: {e}") from e
    return info


# An engine that was unavailable (no answer, or retryable errors after retries) for this many
# scenarios in a row is tripped: the rest of that repeat is recorded as skipped, so a dead server
# cannot stall the run (each unavailable scenario costs the HTTP client its retries, up to
# minutes). Only `unavailable` runs count; a scenario that fails fast (the server answered, with
# an error) resets the count and the engine keeps being measured. The count restarts every
# repeat, and a tripped engine is tried again with the first scenario of each later repeat.
MAX_CONSECUTIVE_ENGINE_ERRORS = 3


UNAVAILABLE = "unavailable (no answer, or retryable errors after retries)"


def _scenarios(n: int) -> str:
    return f"{n} scenario" if n == 1 else f"{n} scenarios"


def _run_extra(
    name: str,
    repeats: int,
    scenarios: list[Scenario],
    cfg: EvalConfig,
    run_id: str,
    infos: dict[str, EngineInfo],
    key: bytes,
    *,
    sealed: bool,
) -> list[list[ScenarioRun]]:
    """One list of scenario runs per repeat; every scenario gets a fresh engine; `key` blinds namespaces.

    After `MAX_CONSECUTIVE_ENGINE_ERRORS` `unavailable` runs in a row within a repeat the engine
    is tripped: the rest of that repeat is kept as `skipped` runs saying why, and a warning goes
    to stderr. Runs that are `ok` or `error` reset the count. Each later repeat runs its first
    scenario for real; if the engine answers (`ok` or `error`) it resumes, otherwise the rest of
    that repeat is skipped again. With `sealed` the warnings show only the kind of the last
    failure (`ScenarioRun.error_kind`), never engine error text, which can quote an engine reply
    and through it scenario content.

    A failure to build the engine is a result like any other (`unavailable` for
    `EngineUnavailable`, else `error`) and never ends the run; `run` already built every
    candidate once before starting, so a configuration problem is caught there.
    """
    all_runs: list[list[ScenarioRun]] = []
    tripped = False
    for r in range(1, repeats + 1):
        runs: list[ScenarioRun] = []
        streak = 0
        skip_reason: str | None = None
        skip_kind: str | None = None
        for i, s in enumerate(scenarios):
            if skip_reason is not None:
                runs.append(
                    ScenarioRun(s.id, s.family, s.mode, error=skip_reason, status="skipped", error_kind=skip_kind)
                )
                continue
            try:
                engine = make_engine(name, s, cfg)
                if name not in infos:  # safety net: `run` fills it in its pre-flight
                    infos[name] = _checked_info(engine)
            except Exception as e:
                run = ScenarioRun.failed(s.id, s.family, s.mode, e)
            else:
                run = run_scenario(engine, s, run_id=f"{run_id}-r{r}", cfg=cfg, blind_key=key)
            runs.append(run)
            streak = streak + 1 if run.status == "unavailable" else 0
            if tripped and i == 0:  # the check of a tripped engine
                if run.status == "unavailable":
                    last = f" (last: {run.error_kind})" if sealed else ""
                    typer.echo(f"warning: {name} still unavailable in repeat {r}{last}; skipping it", err=True)
                    skip_reason = f"skipped: {name} still unavailable in repeat {r}; last: {run.error}"
                    skip_kind = run.error_kind
                else:
                    tripped = False
                    typer.echo(f"warning: {name} answered again in repeat {r}; resuming", err=True)
            elif not tripped and streak >= MAX_CONSECUTIVE_ENGINE_ERRORS:
                tripped = True
                skip_reason = _skip_reason(name, streak, run.error)
                skip_kind = run.error_kind
                tail = (
                    "will check again next repeat"  # nothing left to skip in this repeat
                    if i == len(scenarios) - 1
                    else "skipping the rest of the repeat"
                )
                shown = f"{name} was {UNAVAILABLE} for {_scenarios(streak)} in a row"
                if sealed:
                    shown += f" (last: {run.error_kind}); {tail} (details hidden by --sealed)"
                elif i == len(scenarios) - 1:
                    shown += f"; last: {run.error}; {tail}"
                else:
                    shown = skip_reason
                typer.echo(f"warning: {shown}", err=True)
        all_runs.append(runs)
    return all_runs


def _preflight(
    names: list[str], scenario: Scenario, cfg: EvalConfig, infos: dict[str, EngineInfo], sealed: bool
) -> None:
    """Build each candidate once and record its `info()` in `infos`, before anything runs.

    The engines built here are discarded; every scenario still gets a fresh one.

    Raises:
        typer.Exit: With code 2 for the first engine that cannot be built or whose `info()` is
            unusable. With `sealed` the message has the kind of the failure, never its text.
    """
    for name in names:
        try:
            infos[name] = _checked_info(make_engine(name, scenario, cfg))
        except Exception as e:
            what = f"{error_kind_of(e)} (details hidden by --sealed)" if sealed else f"{type(e).__name__}: {e}"
            raise _fail(f"error: cannot build engine {name!r}: {what}", 2) from e


def _skip_reason(name: str, streak: int, last: str | None) -> str:
    return f"skipped: {name} was {UNAVAILABLE} for {_scenarios(streak)} in a row; last: {last}"


def _check_engine_specs(specs: list[str] | None) -> None:
    """Exit 2 on the first spec that is neither a baseline, an OSS engine nor 'package.module:Class'."""
    for name in specs or []:
        if name not in BASELINES and name not in OSS_ENGINES and ":" not in name:  # e.g. all_store_noacl
            raise _fail(
                f"error: unknown engine {name!r}; use {', '.join(map(repr, OSS_ENGINES))} or "
                f"'package.module:ClassName' (baselines {', '.join(BASELINES)} always run)",
                2,
            )


def _blind_seed(blind_seed: int | None) -> int:
    """The run's blind seed: the given one (with a warning when it is guessable), else a random one."""
    if blind_seed is None:
        return secrets.randbits(64)
    if blind_seed < 2**32:
        typer.echo(
            f"warning: --blind-seed {blind_seed} is small and guessable; the namespace key is "
            "derived from it, so use a high-entropy value (such as one recorded in engine_ids.json) "
            "unless you are only reproducing a run",
            err=True,
        )
    return blind_seed


def _dataset_types(types: list[str] | None) -> set[str] | None:
    """`--types` values, repeatable and comma separated, as a set; None when none is given."""
    return {t.strip() for arg in types or [] for t in arg.split(",") if t.strip()} or None


def _cannot_be_committed(path: Path) -> bool:
    """Whether `path` is git-ignored or outside every git work tree.

    Raises:
        typer.Exit: git is not installed, so this cannot be told (exit 2).
    """
    import subprocess

    path = path.resolve()
    anchor = next((p for p in (path, *path.parents) if p.is_dir()), Path.cwd())
    try:
        found = subprocess.run(["git", "-C", str(anchor), "check-ignore", "-q", str(path)], capture_output=True)
        if found.returncode in (0, 1):  # 0 ignored, 1 not ignored
            return found.returncode == 0
        inside = subprocess.run(
            ["git", "-C", str(anchor), "rev-parse", "--is-inside-work-tree"], capture_output=True, text=True
        )
    except FileNotFoundError as e:
        raise _fail("error: git is needed to check that --out cannot be committed, and it was not found", 2) from e
    return inside.returncode != 0 or inside.stdout.strip() != "true"


BenchConfigOpt = Annotated[
    Path, typer.Option("--config", help="Bench config YAML (default config/bench-v0.1.yaml).")
]
TypesOpt = Annotated[
    list[str] | None,
    typer.Option("--types", help="Only these dataset types (repeatable, or comma separated)."),
]


def _bench_config(config: Path) -> "BenchConfig":
    from harness.bench.config import load_bench_config

    try:
        return load_bench_config(config)
    except Exception as e:
        raise _fail(f"error: cannot load config {config}: {e}", 2) from e


@app.command()
def run(
    scenarios: ScenariosOpt = None,
    scenarios_dir: ScenariosDirOpt = None,
    engine: Annotated[
        list[str] | None,
        typer.Option(
            "--engine",
            help="Extra engine: 'hindsight', 'mem0' or 'pkg.module:Class' (repeatable). Baselines always run; other bare names are rejected.",
        ),
    ] = None,
    config: ConfigOpt = Path("config/eval-v0.1.yaml"),
    out: Annotated[
        Path, typer.Option("--out", help="Directory for run reports.")
    ] = Path("runs"),
    include_drafts: DraftsOpt = False,
    sealed: SealedOpt = False,
    repeat: Annotated[
        int | None, typer.Option("--repeat", min=1, help="Repeats per extra engine.")
    ] = None,
    blind_seed: Annotated[
        int | None,
        typer.Option(
            "--blind-seed",
            help="Reproduce a recorded run: the seed from its engine_ids.json. Sets the candidate ids (E1, E2, ...) and the namespace key; random by default, so use a high-entropy secret, not a small number.",
        ),
    ] = None,
) -> None:
    """Self-check the baselines, evaluate extra engines, judge, rank and write the report."""
    # First, so a typo does not pay for loading the scenarios and the baseline self-check.
    _check_engine_specs(engine)
    got = _load(scenarios, scenarios_dir, config, include_drafts, sealed)
    cfg, loaded = got.cfg, got.scenarios
    scenario_list = loaded.scenarios
    variants = sum(s.provenance.variant is not None for s in scenario_list)
    if variants:  # stress variants are not part of the pre-registered measurement
        raise _fail(
            f"error: {variants} stress variant(s) (provenance.variant); harness run judges only the measurement "
            "set, so run them with harness bench run --scenarios <dir> --include-drafts",
            2,
        )
    external = sum(s.family in EXT_FAMILIES for s in scenario_list)
    if external:  # the pre-registered verdict is not defined on external benchmark scenarios
        raise _fail(
            f"error: {external} scenario(s) of an external benchmark family ({', '.join(EXT_FAMILIES)}); "
            "harness run judges only the main families, so run them with harness bench run --scenarios "
            "(add --include-drafts for files from bench export, which are drafts)",
            2,
        )
    candidates = list(dict.fromkeys(n for n in engine or [] if n not in BASELINES))
    infos: dict[str, EngineInfo] = {}
    if candidates and scenario_list:  # no scenarios: _selfcheck reports it
        _preflight(candidates, scenario_list[0], cfg, infos, sealed)
    seed = _blind_seed(blind_seed)
    key = blind_key(seed)  # one seed: candidate ids and namespaces, so engine_ids.json reproduces both
    checks, base_runs = _selfcheck(loaded, cfg, sealed, key)
    if not all(c.ok for c in checks):
        _echo_checks(checks, sealed)
        raise typer.Exit(1)

    started_at = datetime.now().astimezone()
    run_id = started_at.strftime("%Y%m%d-%H%M%S")
    by_id = {s.id: s for s in scenario_list}
    infos = {  # baselines first, as in the report; the candidates' infos come from the pre-flight
        **{name: make_engine(name, scenario_list[0], cfg).info() for name in BASELINES},
        **infos,
    }

    base_metrics = {name: compute_metrics(base_runs[name], by_id) for name in BASELINES}
    base = base_metrics["all_store"]
    scores = [
        EngineScore.from_repeats(name, [base_metrics[name]], base, cfg)
        for name in BASELINES
    ]
    report_runs = dict(base_runs)
    repeats = repeat if repeat is not None else cfg.llm_repeats
    candidate_repeats = {
        name: _run_extra(name, repeats, scenario_list, cfg, run_id, infos, key, sealed=sealed) for name in candidates
    }
    candidate_scores = [
        EngineScore.from_repeats(
            name,
            [compute_metrics(runs, by_id) for runs in per_repeat],
            base,
            cfg,
            flip_rate(per_repeat) if repeats > 1 else None,
        )
        for name, per_repeat in candidate_repeats.items()
    ]
    candidate_runs = {name: per_repeat[0] for name, per_repeat in candidate_repeats.items()}
    repeat_counts = dict.fromkeys(BASELINES, 1) | dict.fromkeys(candidates, repeats)

    ranking = rank(candidate_scores, candidate_runs, cfg)
    meta = RunMeta(
        run_id=run_id,
        started_at=started_at,
        harness_version=harness_version(),
        config_hash=config_hash(cfg),
        scenario_set_hash=loaded.hash,
        approved=got.approved,
        n_scenarios=len(scenario_list),
        machine=machine_info(),
        engine_infos=infos,
        sealed=sealed,
        include_drafts=include_drafts,
        scenario_roots=[str(root) for root in got.roots],
        repeats=repeat_counts,
    )
    out_dir = out / run_id
    write_report(
        out_dir,
        meta,
        [*scores, *candidate_scores],
        ranking,
        {**report_runs, **candidate_runs},
        checks,
        blind_seed=seed,
        repeat_runs={
            **{name: [r] for name, r in report_runs.items()},
            **candidate_repeats,
        },
    )
    typer.echo(str(out_dir / "report.md"))


@app.command()
def seeds(
    scenarios: ScenariosOpt = None,
    scenarios_dir: ScenariosDirOpt = None,
    engine: Annotated[
        list[str] | None,
        typer.Option(
            "--engine",
            help="Extra engine, as in `run` (repeatable). Baselines always run.",
        ),
    ] = None,
    config: ConfigOpt = Path("config/eval-v0.1.yaml"),
    out: Annotated[
        Path, typer.Option("--out", help="Directory for run reports.")
    ] = Path("runs"),
    include_drafts: DraftsOpt = False,
    sealed: SealedOpt = False,
    n: Annotated[
        int | None, typer.Option("--n", min=2, help="Number of random blind seeds (default 5).")
    ] = None,
    blind_seed: Annotated[
        list[int] | None,
        typer.Option(
            "--blind-seed",
            help="Use these seeds (repeatable, at least two) instead of --n random ones, e.g. to reproduce a seed report.",
        ),
    ] = None,
) -> None:
    """Run every engine once per blind seed; report the mean and min-max of each metric.

    The blind seed decides the opaque event ids an engine sees, so an engine that breaks score
    ties on ids can pick a different result under another seed. One `run` is one draw of that
    tie order; this command shows the draws, per metric and per family, and lists the probes
    whose outcome changed. It writes report.md, summary.json and engine_ids.json to
    `<out>/<run id>-seeds/` and does not judge or rank.

    Each seed builds the candidate engines anew, so an engine that stops answering is skipped for
    the rest of a seed after MAX_CONSECUTIVE_ENGINE_ERRORS errors in a row and tried again on the
    next one (`run --repeat` checks only the first scenario of later repeats).
    """
    _check_engine_specs(engine)
    if blind_seed:
        if len(set(blind_seed)) < 2:
            raise _fail("error: give at least two different --blind-seed values", 2)
        if n is not None:
            typer.echo(f"warning: --n is ignored because --blind-seed values are given (n={n})", err=True)
        for s, count in Counter(blind_seed).items():
            if count > 1:
                typer.echo(f"warning: --blind-seed {s} is given more than once; it runs once", err=True)
        seed_list = list(dict.fromkeys(blind_seed))
        for s in seed_list:
            _ = _blind_seed(s)  # warns when the seed is guessable
    else:
        seed_list = [secrets.randbits(64) for _ in range(5 if n is None else n)]
    got = _load(scenarios, scenarios_dir, config, include_drafts, sealed)
    cfg, loaded = got.cfg, got.scenarios
    scenario_list = loaded.scenarios
    by_id = {s.id: s for s in scenario_list}
    candidates = list(dict.fromkeys(name for name in engine or [] if name not in BASELINES))
    infos: dict[str, EngineInfo] = {}
    if candidates and scenario_list:  # no scenarios: _selfcheck reports it
        _preflight(candidates, scenario_list[0], cfg, infos, sealed)

    started_at = datetime.now().astimezone()
    run_id = started_at.strftime("%Y%m%d-%H%M%S")
    runs: dict[str, list[list[ScenarioRun]]] = {name: [] for name in [*BASELINES, *candidates]}
    for i, seed in enumerate(seed_list, 1):
        key = blind_key(seed)
        if i == 1:
            checks, base_runs = _selfcheck(loaded, cfg, sealed, key)  # also validates the set
        else:
            checks, base_runs = run_selfcheck(scenario_list, cfg, key)
        if not all(c.ok for c in checks):
            typer.echo(f"self-check failed with seed #{i}", err=True)
            _echo_checks(checks, sealed)
            raise typer.Exit(1)
        for name in BASELINES:
            runs[name].append(base_runs[name])
        for name in candidates:
            runs[name] += _run_extra(name, 1, scenario_list, cfg, f"{run_id}-s{i}", infos, key, sealed=sealed)

    meta = RunMeta(
        run_id=run_id,
        started_at=started_at,
        harness_version=harness_version(),
        config_hash=config_hash(cfg),
        scenario_set_hash=loaded.hash,
        approved=got.approved,
        n_scenarios=len(scenario_list),
        machine=machine_info(),
        engine_infos=infos,
        sealed=sealed,
        include_drafts=include_drafts,
        scenario_roots=[str(root) for root in got.roots],
        repeats=dict.fromkeys(runs, 1),
    )
    metrics = {name: [compute_metrics(r, by_id) for r in per_seed] for name, per_seed in runs.items()}
    out_dir = out / f"{run_id}-seeds"
    write_seed_report(out_dir, meta, seed_list, metrics, runs)
    typer.echo(str(out_dir / "report.md"))


# ---- extbench ---------------------------------------------------------------------------------


@extbench_app.command("run")
def extbench_run(
    config: Annotated[Path, typer.Option("--config", help="Comparison config (tools/extbench/all-engines.example.yaml).")],
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print every step, whether it is done, and its command; run nothing.")
    ] = False,
    rerun: Annotated[bool, typer.Option("--rerun", help="Run every step again, finished ones included.")] = False,
) -> None:
    """Run each engine on the dev set, LoCoMo and LongMemEval-S, skipping finished steps, and write one table.

    Exits 1 when a step failed or left questions out (the others still run, the table shows what
    finished, and running again resumes), 2 when the
    config cannot be read or this is not a harness checkout with tools/extbench.
    """
    import shlex

    from harness.extbench_run import (
        Execution,
        absolute_paths,
        default_paths,
        load_run_config,
        plan,
        state,
    )
    from harness.extbench_summary import write_summary

    try:
        cfg = absolute_paths(load_run_config(config), Path.cwd())
    except Exception as e:
        raise _fail(f"error: cannot load config {config}: {e}", 2) from e
    try:
        run_sh, harness = default_paths()
    except FileNotFoundError as e:
        raise _fail(f"error: {e}", 2) from e
    steps = plan(cfg, run_sh, harness)
    if dry_run:
        for step in steps:
            env = " ".join(f"{k}={shlex.quote(v)}" for k, v in sorted(step.env.items()))
            typer.echo(f"{state(step)}  {step.key}\n    {env} {shlex.join(step.argv)}".rstrip())
        return
    outcomes = Execution(steps, cfg.budget, rerun=rerun).run()
    summary = write_summary(cfg, steps, outcomes)
    typer.echo(summary.read_text(encoding="utf-8"))
    typer.echo(f"written to {summary}")
    if any(o.status in ("failed", "blocked", "incomplete") for o in outcomes):
        raise typer.Exit(1)


# ---- bench ------------------------------------------------------------------------------------


def _mb(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB"


@bench_app.command("list")
def bench_list() -> None:
    """Show the registered external datasets and whether they are in the cache."""
    from harness.bench.dataset import is_cached
    from harness.bench.datasets import DATASETS

    for name in sorted(DATASETS):
        ds = DATASETS[name]
        size = sum(f.size for f in ds.files())
        typer.echo(f"{name}  {ds.license}  {_mb(size)}  cached: {'yes' if is_cached(ds) else 'no'}")


@bench_app.command("fetch")
def bench_fetch(
    dataset: Annotated[str, typer.Option("--dataset", help="Dataset name; see harness bench list.")],
    yes: Annotated[bool, typer.Option("--yes", help="Download without asking.")] = False,
    timeout: Annotated[
        float, typer.Option(help="Seconds a server may stay silent before giving up (>0).")
    ] = 60.0,
) -> None:
    """Download a dataset's files into the cache, after showing their size."""
    from harness.bench.dataset import FetchError, bench_cache, fetch_file
    from harness.bench.datasets import DATASETS

    if not timeout > 0:
        raise _fail(f"error: --timeout must be greater than 0, got {timeout:g}", 2)
    ds = DATASETS.get(dataset)
    if ds is None:
        raise _fail(f"error: unknown dataset {dataset!r}; choose from: {', '.join(sorted(DATASETS))}", 2)
    files = ds.files()
    for f in files:
        typer.echo(f"{f.name}  {_mb(f.size)}")
    if not yes and not typer.confirm("받을까요?", default=False):
        raise _fail("취소했습니다. 아무것도 받지 않았습니다.", 1)
    dest = bench_cache(ds.name)
    try:
        for f in files:
            _ = fetch_file(f, dest, timeout=timeout)
    except FetchError as e:
        raise _fail(f"error: {e}", 2) from e
    typer.echo(str(dest))


@bench_app.command("export")
def bench_export(
    dataset: Annotated[str, typer.Option("--dataset", help="Dataset name; see harness bench list.")],
    out: Annotated[Path, typer.Option("--out", help="Directory for the scenario files.")],
    types: TypesOpt = None,
    limit: Annotated[int | None, typer.Option(min=1, help="At most this many source items.")] = None,
    config: BenchConfigOpt = Path("config/bench-v0.1.yaml"),
) -> None:
    """Convert a cached dataset into scenario files, one per item that passes the same screening as bench run."""
    from harness.bench import check
    from harness.bench.convert import scenario_text
    from harness.bench.dataset import FetchError, bench_cache, is_cached, verify_cached
    from harness.bench.datasets import DATASETS

    ds = DATASETS.get(dataset)
    if ds is None:
        raise _fail(f"error: unknown dataset {dataset!r}; choose from: {', '.join(sorted(DATASETS))}", 2)
    if not ds.commit_ok and not _cannot_be_committed(out):
        raise _fail(f"error: {dataset} may not be committed; --out {out} must be git-ignored", 2)
    if not is_cached(ds):
        raise _fail(f"error: {dataset} is not in the cache; run harness bench fetch --dataset {dataset} first", 2)
    try:
        _ = verify_cached(ds)
    except FetchError as e:
        raise _fail(f"error: {e}", 2) from e
    cfg = _bench_config(config)
    out.mkdir(parents=True, exist_ok=True)
    written = skipped = 0
    for c in check.screened(ds.convert(bench_cache(ds.name), types=_dataset_types(types), limit=limit), cfg.eval):
        if c.scenario is None:
            skipped += 1
            typer.echo(f"skipped {c.source_id}: {c.skipped}")
            continue
        _ = (out / f"{c.scenario.id}.yaml").write_text(scenario_text(c.scenario), encoding="utf-8")
        written += 1
    typer.echo(f"wrote {written} scenarios to {out}, skipped {skipped}")


@bench_app.command("run")
def bench_run(
    dataset: Annotated[str | None, typer.Option("--dataset", help="Dataset name; see harness bench list.")] = None,
    scenarios_path: Annotated[
        Path | None,
        typer.Option("--scenarios", help="Scenario file or directory to run instead of a dataset (e.g. scenarios/dev)."),
    ] = None,
    engine: Annotated[
        list[str] | None,
        typer.Option(
            "--engine",
            help="Extra engine: 'hindsight', 'mem0' or 'pkg.module:Class' (repeatable). The baselines always run.",
        ),
    ] = None,
    types: TypesOpt = None,
    limit: Annotated[int | None, typer.Option(min=1, help="At most this many source items.")] = None,
    include_drafts: Annotated[
        bool,
        typer.Option(
            "--include-drafts",
            help="With --scenarios, also run draft scenarios, such as the files bench export or "
            + f"{STRESS_BUILD_COMMAND} writes. The report is marked as not for publication.",
        ),
    ] = False,
    gold: Annotated[bool, typer.Option("--gold", help="Also run with only the events of facts a probe asks about.")] = False,
    yes: Annotated[bool, typer.Option("--yes", help="Run without asking.")] = False,
    config: BenchConfigOpt = Path("config/bench-v0.1.yaml"),
    out: Annotated[Path, typer.Option("--out", help="Directory for bench reports.")] = Path("runs/bench"),
    blind_seed: Annotated[
        int | None,
        typer.Option(
            "--blind-seed",
            help="Reproduce a recorded run: the seed from its engine_ids.json. Random by default.",
        ),
    ] = None,
) -> None:
    """Run the baselines and extra engines on a converted external dataset and write its report."""
    import time

    from harness.bench.check import screened
    from harness.bench.config import bench_config_hash
    from harness.bench.report import write_bench_report
    from harness.bench.run import BenchMeta

    _check_engine_specs(engine)
    if (dataset is None) == (scenarios_path is None):
        raise _fail("error: give exactly one of --dataset and --scenarios", 2)
    if scenarios_path is not None and types:
        raise _fail("error: --types applies to --dataset only; it cannot be combined with --scenarios", 2)
    if dataset is not None and include_drafts:
        raise _fail("error: --include-drafts applies to --scenarios only; dataset items are converted on the fly", 2)
    cfg = _bench_config(config)
    found, facts, folder = _bench_source(dataset, scenarios_path, types, limit, include_drafts=include_drafts)
    items = list(screened(found, cfg.eval))
    if any(c.scenario is not None and c.scenario.provenance.variant is not None for c in items) and not _cannot_be_committed(out):
        # Results quote what engines returned, stress noise included: third-party trajectory text.
        raise _fail(f"error: --out {out} must be git-ignored or outside the repository for stress variants", 2)
    candidates = list(dict.fromkeys(n for n in engine or [] if n not in BASELINES))
    scenarios = _confirm_bench(items, candidates, gold=gold, yes=yes)

    infos: dict[str, EngineInfo] = {}
    _preflight(candidates, scenarios[0], cfg.eval, infos, False)
    seed = _blind_seed(blind_seed)
    started_at = datetime.now().astimezone()
    run_id = started_at.strftime("%Y%m%d-%H%M%S")
    t0 = time.monotonic()
    normal, gold_run = _bench_passes(
        items, [*BASELINES, *candidates], cfg, run_id=run_id, key=blind_key(seed), dataset=facts["dataset"], gold=gold
    )
    wall = time.monotonic() - t0
    for b in (normal, gold_run):
        if b is not None:
            b.infos.update(infos)  # the pre-flight checked these are writable
    meta = BenchMeta(
        **facts,
        run_id=run_id,
        started_at=started_at,
        harness_version=harness_version(),
        config_hash=bench_config_hash(cfg),
        machine=machine_info(),
        blind_seed=seed,
    )
    out_dir = out / folder / run_id
    write_bench_report(out_dir, meta, normal, gold_run)
    typer.echo(str(out_dir / "report.md"))
    typer.echo(f"wall time: {wall:.1f} s", err=True)


def _bench_source(
    dataset: str | None,
    scenarios_path: Path | None,
    types: list[str] | None,
    limit: int | None,
    *,
    include_drafts: bool = False,
) -> "tuple[Iterable[Converted], DatasetFacts, str]":
    """The items `bench run` converts, the facts its report records, and its report folder name.

    A dataset must be known and cached with the right sha256 (exit 2 otherwise); its items are
    converted lazily. Scenario files are loaded now: approved ones only unless `include_drafts`.
    When only drafts are found (such as `bench export` or `scenarios stress build` output), it
    exits 2 and says so; when some are drafts, it warns how many it leaves out. A stress variant's
    group is "<family>/<knob>=<value>", any other scenario's its family.
    """
    from harness.bench.dataset import Converted, FetchError, bench_cache, is_cached, verify_cached
    from harness.bench.datasets import DATASETS
    from harness.bench.run import dataset_facts, scenario_facts
    from harness.stress.groups import group_of

    if dataset is not None:
        ds = DATASETS.get(dataset)
        if ds is None:
            raise _fail(f"error: unknown dataset {dataset!r}; choose from: {', '.join(sorted(DATASETS))}", 2)
        if not is_cached(ds):
            raise _fail(f"error: run 'harness bench fetch --dataset {dataset}' first", 2)
        try:
            file_sha256 = verify_cached(ds)
        except FetchError as e:
            raise _fail(f"error: {e}", 2) from e
        found = ds.convert(bench_cache(ds.name), types=_dataset_types(types), limit=limit)
        return found, dataset_facts(ds, file_sha256), ds.name
    assert scenarios_path is not None
    loaded = _load_scenarios(scenarios_path, include_drafts=include_drafts)
    drafts = 0 if include_drafts else len(_load_scenarios(scenarios_path, include_drafts=True)) - len(loaded)
    if not loaded and drafts:
        raise _fail(
            f"error: the scenarios in {scenarios_path} are drafts (bench export and {STRESS_BUILD_COMMAND} "
            + "write drafts); pass --include-drafts to run them",
            2,
        )
    if drafts:
        typer.echo(
            f"warning: skipped {drafts} draft scenario(s) in {scenarios_path}; pass --include-drafts to run them",
            err=True,
        )
    found = [Converted(s, s.id, group_of(s), None) for s in loaded[:limit]]
    return found, scenario_facts(str(scenarios_path), include_drafts), "scenarios"


def _confirm_bench(items: "list[Converted]", candidates: list[str], *, gold: bool, yes: bool) -> list[Scenario]:
    """Show what `bench run` will replay and its LLM-call estimate, ask unless `yes`, and return the scenarios.

    Exits 2 when no scenario survived conversion and screening, 1 when the user declines.
    """
    from harness.bench.gold import gold_copy

    scenarios = [c.scenario for c in items if c.scenario is not None]
    if not scenarios:
        raise _fail("error: no scenario was converted; check --types and --limit", 2)
    n_events = sum(len(s.events) for s in scenarios)
    n_probes = sum(len(s.probes) for s in scenarios)
    typer.echo(f"scenarios: {len(scenarios)} (skipped {len(items) - len(scenarios)}), events: {n_events}, probes: {n_probes}")
    n_calls = n_events + (sum(len(gold_copy(s).events) for s in scenarios) if gold else 0)
    per = "one per recorded event, both passes" if gold else "one per recorded event"
    for name in candidates:
        if name in OSS_ENGINES:
            typer.echo(f"{name}: about {n_calls} LLM calls ({per})")
    if not yes and not typer.confirm("실행할까요?", default=False):
        raise _fail("취소했습니다. 아무것도 실행하지 않았습니다.", 1)
    return scenarios


def _bench_passes(
    items: "list[Converted]", names: list[str], cfg: "BenchConfig", *, run_id: str, key: bytes, dataset: str, gold: bool
) -> "tuple[BenchRun, BenchRun | None]":
    """The normal pass and, with `gold`, the gold pass, warning about engines that were tripped."""
    from harness.bench.run import run_bench

    trip = MAX_CONSECUTIVE_ENGINE_ERRORS
    normal = run_bench(items, names, cfg, run_id=run_id, key=key, dataset=dataset, max_unavailable=trip)
    gold_run = None
    if gold:
        gold_run = run_bench(
            items, names, cfg, run_id=run_id + "-gold", key=key, gold=True, dataset=dataset,
            max_unavailable=trip, tripped=normal.tripped,
        )
    for b in (normal, gold_run):
        if b is not None:
            for name in sorted(b.tripped):
                typer.echo(f"warning: {name} stayed unavailable in the {b.mode} pass; its remaining scenarios were skipped", err=True)
    return normal, gold_run


def _load_scenarios(path: Path, *, include_drafts: bool) -> list[Scenario]:
    """The scenarios under `path`; exit 2 with the reason when they do not load."""
    try:
        return load_set([path], include_drafts=include_drafts).scenarios
    except Exception as e:
        raise _fail(f"error: cannot load scenarios {path}: {e}", 2) from e
