"""The comparison table of `harness extbench run`, built from what each step wrote.

Each reader names only the fields it uses, so a summary with more in it still reads; a file in
another shape leaves its cells empty rather than failing the table.
"""

import json
from collections.abc import Callable, Sequence
from pathlib import Path

from pydantic import Field

from harness.config import StrictModel
from harness.extbench_run import ExtbenchRunConfig, LaxModel, Outcome, Step, read_model, state, summary_path


class _Rate(LaxModel):
    k: int
    n: int
    value: float | None


class _DevMetrics(LaxModel):
    m1: _Rate
    m2: _Rate
    m3: int


class _DevVerdict(LaxModel):
    passed: bool


class _DevEngine(LaxModel):
    metrics: _DevMetrics
    verdict: _DevVerdict | None = None


class _DevSummary(LaxModel):
    engines: dict[str, _DevEngine]


class _EngineIds(LaxModel):
    ids: dict[str, str]


class _LocomoArm(LaxModel):
    n: int
    f1: float | None
    evidence_recall: float | None = None


class _LocomoSummary(LaxModel):
    arms: dict[str, _LocomoArm]
    failed: list[list[str]] = Field(default_factory=list)


class _JudgedArm(LaxModel):
    judged_correct: float | None


class _JudgedSummary(LaxModel):
    arms: dict[str, _JudgedArm]


class _LmeRate(LaxModel):
    n: int
    accuracy: float | None


class _LmeArm(_LmeRate):
    abstention: _LmeRate
    evidence_recall: float | None = None


class _LmeSummary(LaxModel):
    arms: dict[str, _LmeArm]
    failed: list[list[str]] = Field(default_factory=list)


class Row(StrictModel):
    """One engine's line in the comparison table; None where a step was not configured or not done."""

    id: str
    arm: str
    core: str | None
    dev_m1: float | None = None
    dev_m2: float | None = None
    dev_m3: int | None = None
    dev_passed: bool | None = None
    locomo_f1: float | None = None
    locomo_judged: float | None = None
    locomo_evidence: float | None = None
    locomo_failed: int | None = None
    lme_accuracy: float | None = None
    lme_abstention: float | None = None
    lme_evidence: float | None = None
    lme_failed: int | None = None
    incomplete: list[str] = Field(default_factory=list)


def _dev_row(row: Row, step: Step, name: str) -> Row:
    path = summary_path(step)
    if path is None:
        return row
    latest = path.parent
    summary = read_model(_DevSummary, path)
    ids = read_model(_EngineIds, latest / "engine_ids.json")
    if summary is None:
        return row
    blind = {engine: blind_id for blind_id, engine in (ids.ids if ids else {}).items()}
    scored = summary.engines.get(blind.get(name, name))
    if scored is None:
        return row
    return row.model_copy(update={
        "dev_m1": scored.metrics.m1.value, "dev_m2": scored.metrics.m2.value, "dev_m3": scored.metrics.m3,
        "dev_passed": None if scored.verdict is None else scored.verdict.passed,
    })


def _bench_row(row: Row, step: Step) -> Row:
    path, arm = summary_path(step), row.arm
    if path is None:
        return row
    if step.kind == "locomo" and (s := read_model(_LocomoSummary, path)) and arm in s.arms:
        return row.model_copy(update={
            "locomo_f1": s.arms[arm].f1, "locomo_evidence": s.arms[arm].evidence_recall, "locomo_failed": len(s.failed),
        })
    if step.kind == "locomo-judge" and (j := read_model(_JudgedSummary, path)) and arm in j.arms:
        return row.model_copy(update={"locomo_judged": j.arms[arm].judged_correct})
    if step.kind == "longmemeval" and (m := read_model(_LmeSummary, path)) and arm in m.arms:
        return row.model_copy(update={
            "lme_accuracy": m.arms[arm].accuracy, "lme_abstention": m.arms[arm].abstention.accuracy,
            "lme_evidence": m.arms[arm].evidence_recall, "lme_failed": len(m.failed),
        })
    return row


def collect(cfg: ExtbenchRunConfig, steps: Sequence[Step], outcomes: Sequence[Outcome] = ()) -> list[Row]:
    """One row per engine, in config order, from the steps' current outputs.

    A step that failed or was blocked in this invocation shows nothing, so an earlier result is
    never read as this one's. A partial step shows what it has and is named under `incomplete`.
    """
    engines = {e.id: e for e in cfg.engines}
    rows = {e.id: Row(id=e.id, arm=e.arm, core=None if e.core is None else str(e.core)) for e in cfg.engines}
    unusable = {o.key for o in outcomes if o.status in ("failed", "blocked")}
    for step in steps:
        now = state(step)
        if step.key in unusable or now == "todo":
            continue
        for engine_id in step.engines:
            if now == "partial":
                rows[engine_id] = rows[engine_id].model_copy(
                    update={"incomplete": [*rows[engine_id].incomplete, step.kind]}
                )
            if step.kind == "dev":
                rows[engine_id] = _dev_row(rows[engine_id], step, engines[engine_id].dev_engine or "")
            else:
                rows[engine_id] = _bench_row(rows[engine_id], step)
    return [rows[e.id] for e in cfg.engines]


_COLUMNS: tuple[tuple[str, Callable[[Row], object]], ...] = (
    ("engine", lambda r: r.id),
    ("dev M1", lambda r: r.dev_m1),
    ("dev M2", lambda r: r.dev_m2),
    ("dev M3", lambda r: r.dev_m3),
    ("dev pass", lambda r: r.dev_passed),
    ("LoCoMo F1", lambda r: r.locomo_f1),
    ("LoCoMo judged", lambda r: r.locomo_judged),
    ("LoCoMo evidence", lambda r: r.locomo_evidence),
    ("LoCoMo failed", lambda r: r.locomo_failed),
    ("LME accuracy", lambda r: r.lme_accuracy),
    ("LME abstention", lambda r: r.lme_abstention),
    ("LME evidence", lambda r: r.lme_evidence),
    ("LME failed", lambda r: r.lme_failed),
    ("incomplete", lambda r: ", ".join(r.incomplete) or None),
)
_NOTE = (
    "LoCoMo and LongMemEval-S columns are extbench results (a model answers and a model judges); "
    + "they are not the pre-registered measurement. Dev columns come from `harness run`. "
    + "A failed count above 0 means the scores beside it cover only what was answered, and the LoCoMo "
    + "judge waits until its run has none."
)


def _cell(value: object) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def summary_markdown(cfg: ExtbenchRunConfig, rows: Sequence[Row], outcomes: Sequence[Outcome]) -> str:
    """The comparison table, the settings it was made with, and what happened to each step."""
    lines = [
        f"# {cfg.name}",
        "",
        _NOTE,
        "",
        f"Reader `{cfg.reader}`, judge `{cfg.judge}`, k = {cfg.k}.",
        "",
        "| " + " | ".join(title for title, _ in _COLUMNS) + " |",
        "| " + " | ".join("---" for _ in _COLUMNS) + " |",
    ]
    for row in rows:
        cells = [_cell(value(row)) for _, value in _COLUMNS]
        lines.append("| " + " | ".join(cells) + " |")
    if outcomes:
        lines += ["", "| step | status | detail |", "| --- | --- | --- |"]
        lines += [f"| {o.key} | {o.status} | {o.detail} |" for o in outcomes]
    return "\n".join(lines) + "\n"


def write_summary(cfg: ExtbenchRunConfig, steps: Sequence[Step], outcomes: Sequence[Outcome]) -> Path:
    """Write `<name>-summary.md` and `.json` under the runs directory; return the markdown path."""
    rows = collect(cfg, steps, outcomes)
    out = cfg.root / "runs"
    out.mkdir(parents=True, exist_ok=True)
    md = out / f"{cfg.name}-summary.md"
    _ = md.write_text(summary_markdown(cfg, rows, outcomes), encoding="utf-8")
    payload = {
        "name": cfg.name, "reader": cfg.reader, "judge": cfg.judge, "k": cfg.k,
        "rows": [r.model_dump(mode="json") for r in rows],
        "steps": [{"key": o.key, "status": o.status, "detail": o.detail} for o in outcomes],
    }
    _ = (out / f"{cfg.name}-summary.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return md
