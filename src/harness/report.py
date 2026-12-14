"""Run report: summary.json, results.jsonl, report.md and engine_ids.json, with blind engine ids."""

import dataclasses
import json
import math
import platform
import random
import secrets
import statistics
import subprocess
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel
from pydantic_core import to_jsonable_python

from harness.contract import EngineInfo
from harness.engines import BASELINES
from harness.metrics import FamilyRow, Metrics
from harness.replay import ScenarioRun
from harness.selection import EngineScore, RankEntry, relative_metrics
from harness.selfcheck import CheckResult
from harness.stats import Delay, Rate

NA = "n/a"
UNRETRACTED = "미철회"
UNREFLECTED = "미반영"
AGGREGATION_NOTE = "M1·M2 구간과 순위 부트스트랩은 첫 회차 기준, 나머지 표는 회차 합산"
POOLING_CAVEAT = (
    "회차를 합산한 표의 구간은 회차를 서로 독립인 표본으로 보므로 실제보다 좁다(참고용)."
)
DRAFTS_WARNING = "> ⚠️ 초안 포함 — 발표 수치로 쓰지 않음"


@dataclass(frozen=True)
class ApprovedSet:
    """The approved files a scenario checkout's manifest vouches for, as checked before the run.

    It holds the manifest's values and not the manifest, so the set name cannot reach a report.

    Attributes:
        hash: The manifest's `scenario_set_sha256`.
        count: The manifest's `approved_count`.
    """

    hash: str
    count: int


@dataclass
class RunMeta:
    """Run-level facts written to the report header and summary.json.

    Attributes:
        run_id: Timestamp id of the run, also the output directory name.
        started_at: Start time.
        harness_version: Short git commit of the harness.
        config_hash: See `config.config_hash`.
        scenario_set_hash: See `ScenarioSet.hash`; it covers what ran, drafts included.
        approved: The approved files checked against a scenario checkout's manifest
            (`--scenarios-dir`); None without a manifest and for `--scenarios`.
        n_scenarios: Number of scenarios evaluated.
        machine: Platform and Python version.
        engine_infos: Engine name to its self-description.
        sealed: Scenario and probe ids are kept out of the report.
        include_drafts: Draft scenarios were included (the report is marked as not for publication).
        scenario_roots: The --scenarios arguments.
        repeats: Engine name to runs per scenario.
    """

    run_id: str
    started_at: datetime
    harness_version: str
    config_hash: str
    scenario_set_hash: str
    approved: ApprovedSet | None
    n_scenarios: int
    machine: str
    engine_infos: dict[str, EngineInfo]
    sealed: bool
    include_drafts: bool
    scenario_roots: list[str]
    repeats: dict[str, int]


def run_meta_json(meta: RunMeta) -> dict[str, object]:
    """`meta` as summary.json writes it, before the engine-specific fields are filled in.

    `approved` is written flat in its place: `manifest_verified`, and when verified
    `approved_set_hash` and `approved_count`. Under `--sealed` the scenario roots become their
    count, because paths can name the sealed set; the manifest's set name is never recorded,
    for the same reason.
    """
    meta_json: dict[str, object] = {}
    for key, value in cast(dict[str, object], jsonable(meta)).items():
        if key != "approved":
            meta_json[key] = value
            continue
        meta_json["manifest_verified"] = meta.approved is not None
        if meta.approved is not None:
            meta_json["approved_set_hash"] = meta.approved.hash
            meta_json["approved_count"] = meta.approved.count
    if meta.sealed:
        meta_json["n_scenario_roots"] = len(meta.scenario_roots)
        del meta_json["scenario_roots"]
    return meta_json


def harness_version() -> str:
    """Short git commit of the harness checkout, or "unknown" if git cannot say."""
    try:
        done = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        return done.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def machine_info() -> str:
    """Return the platform and Python version, for the report."""
    return f"{platform.platform()} / Python {platform.python_version()}"


def blind_ids(names: list[str], seed: int) -> dict[str, str]:
    """Name -> id. Baselines keep their names; the others get E1, E2, ... in a seeded shuffle."""
    candidates = sorted({n for n in names if n not in BASELINES})
    random.Random(seed).shuffle(candidates)
    mapping = {n: n for n in names if n in BASELINES}
    mapping.update({name: f"E{i}" for i, name in enumerate(candidates, 1)})
    return mapping


# ---- JSON ------------------------------------------------------------------------------------


def jsonable(obj: Any) -> Any:
    """Recursively turn dataclasses, pydantic models, datetimes and sets into JSON-able values.

    Any other value that JSON cannot hold (a Path, Decimal or bytes in `EngineInfo.config`, say)
    is converted the way pydantic's JSON mode converts it (`model_dump(mode="json")`), so a Path
    is written as its string, and a NaN or infinite float is written as null. Sets are written
    sorted; a set whose items cannot be compared is ordered by (type name, repr) instead.
    `harness run` checks `info()` with this function before the evaluation starts.

    Raises:
        TypeError: For a value pydantic cannot convert either; the message names its key path
            (e.g. `config.client`).
    """
    return _jsonable(obj, "")


def _jsonable(obj: Any, path: str) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _jsonable(getattr(obj, f.name), _key(path, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, BaseModel):
        return _jsonable(obj.model_dump(), path)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, (set, frozenset)):
        items = [_jsonable(v, f"{path}[]") for v in obj]
        try:
            return sorted(items)
        except TypeError:
            return sorted(items, key=lambda v: (type(v).__name__, repr(v)))
    if isinstance(obj, Mapping):
        return {str(k): _jsonable(v, _key(path, str(k))) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v, f"{path}[{i}]") for i, v in enumerate(obj)]
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if obj is None or isinstance(obj, (str, int, bool)):
        return obj
    try:
        converted = to_jsonable_python(obj)
    except (TypeError, ValueError) as e:
        where = path or "value"
        raise TypeError(f"{where}: cannot write {type(obj).__name__} as JSON ({e})") from e
    return _jsonable(converted, path)


def _key(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _metrics_json(m: Metrics, sealed: bool) -> dict[str, Any]:
    d = jsonable(m)
    if sealed:  # no scenario ids or fact ids
        d.pop("errors")
        d["n_errors"] = len(m.errors)
        for key in ("retraction", "reflection"):
            d[key] = [{"seconds": x["seconds"]} for x in d[key]]
    return d


MIN_ALIAS = 4  # shorter module paths and declared names are too likely to be common words


def scrubber(
    ids: Mapping[str, str], infos: Mapping[str, EngineInfo] | None = None
) -> Callable[[str], str]:
    """Return a function that replaces candidate identifiers with their blind ids.

    Per candidate it hides the full name (`pkg.module:Class`), the class name, the whole module
    path (`pkg.module`; one without a dot only from 4 characters) and the name the engine
    declares in `info().name` (from 4 characters). It never hides single components of a module
    path. An alias shared by two candidates is ambiguous and is left alone, as is one found
    inside a baseline name (replacing it would garble the baselines' rows). Strings the engine
    chooses itself (version, config, error text) are only covered where they contain these.

    Args:
        ids: Engine name to blind id; baselines map to themselves.
        infos: Engine name to its `info()`, for the declared names.

    Returns:
        The scrub function; longer identifiers are replaced first.
    """
    pairs: dict[str, str] = {}
    aliases: dict[str, set[str]] = {}
    for name, blind in ids.items():
        if blind == name:
            continue
        pairs[name] = blind
        module, sep, cls = name.partition(":")
        found: list[str] = []
        if sep and cls:
            found.append(cls)
        if sep and module and ("." in module or len(module) >= MIN_ALIAS):
            found.append(module)
        info = (infos or {}).get(name)
        if info is not None and len(info.name) >= MIN_ALIAS:
            found.append(info.name)
        for alias in found:
            aliases.setdefault(alias, set()).add(blind)
    for alias, blinds in aliases.items():
        if len(blinds) == 1 and alias not in pairs and not any(alias in b for b in BASELINES):
            pairs[alias] = next(iter(blinds))
    ordered = sorted(pairs, key=len, reverse=True)

    def scrub(text: str) -> str:
        for name in ordered:
            text = text.replace(name, pairs[name])
        return text

    return scrub


def _scrub_value(value: Any, scrub: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {(scrub(k) if isinstance(k, str) else k): _scrub_value(v, scrub) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub_value(v, scrub) for v in value]
    return value


def info_json(
    name: str, info: EngineInfo, ids: Mapping[str, str], scrub: Callable[[str], str]
) -> dict[str, Any]:
    """EngineInfo as JSON with every string value scrubbed; `name` is the blind id."""
    return {**_scrub_value(jsonable(info), scrub), "name": ids[name]}


def scrubbed_infos(ids: Mapping[str, str], infos: Mapping[str, EngineInfo]) -> dict[str, dict[str, Any]]:
    """Each engine's `info()` as JSON the way the report writes it, keyed by engine name.

    Candidate identifiers in every string are replaced with blind ids (see `scrubber`), and
    `name` is the blind id. Ordered with baselines first, then E1, E2, ... .
    """
    scrub = scrubber(ids, infos)
    return {
        name: info_json(name, info, ids, scrub)
        for name, info in sorted(infos.items(), key=lambda kv: order_key(ids)(kv[0]))
    }


def order_key(ids: Mapping[str, str]) -> Callable[[str], tuple[int, int]]:
    """Sort key over engine names: the baselines in their fixed order, then candidates by blind id."""
    def key(name: str) -> tuple[int, int]:
        if name in BASELINES:
            return 0, BASELINES.index(name)
        return 1, int(ids[name][1:])

    return key


def _relative(
    score: EngineScore, by_name: Mapping[str, EngineScore]
) -> dict[str, float | None] | None:
    if score.engine_id in BASELINES or not all(b in by_name for b in ("none", "all_store", "oracle")):
        return None
    return relative_metrics(
        score.metrics, by_name["none"].metrics, by_name["all_store"].metrics, by_name["oracle"].metrics
    )


def _ordered_repeats(meta: RunMeta, ids: Mapping[str, str]) -> list[tuple[str, int]]:
    return sorted(meta.repeats.items(), key=lambda kv: order_key(ids)(kv[0]))


def _summary(
    meta: RunMeta,
    ordered: list[EngineScore],
    ranking: list[RankEntry],
    selfcheck: list[CheckResult],
    ids: Mapping[str, str],
    scrub: Callable[[str], str],
) -> dict[str, Any]:
    by_name = {s.engine_id: s for s in ordered}
    meta_json = run_meta_json(meta)
    meta_json["engine_infos"] = {
        ids[name]: info_json(name, info, ids, scrub)
        for name, info in sorted(meta.engine_infos.items(), key=lambda kv: order_key(ids)(kv[0]))
    }
    meta_json["repeats"] = {ids[name]: n for name, n in _ordered_repeats(meta, ids)}
    return {
        "meta": meta_json,
        "engines": {
            ids[s.engine_id]: {
                "metrics": _metrics_json(s.metrics, meta.sealed),
                "verdict": jsonable(s.verdict),
                "repeats": [_metrics_json(r, meta.sealed) for r in s.repeats],
                "flip": jsonable(s.flip),
                "relative": _relative(s, by_name),
            }
            for s in ordered
        },
        "ranking": [{**jsonable(e), "engine_id": ids[e.engine_id]} for e in ranking],
        "selfcheck": [
            {"name": c.name, "ok": c.ok, **({} if meta.sealed else {"detail": scrub(c.detail)})}
            for c in selfcheck
        ],
    }


def result_lines(
    runs: Mapping[str, list[ScenarioRun]], names: Iterable[str], ids: Mapping[str, str]
) -> list[str]:
    """One JSON line per probe of the finished runs of `names`, engines under their blind ids."""
    lines = []
    for name in names:
        for run in sorted(runs.get(name, []), key=lambda r: r.scenario_id):
            if run.error is not None:
                continue
            for rec in run.probes:
                line = {
                    "engine_id": ids[name],
                    "scenario_id": run.scenario_id,
                    "probe_id": rec.probe_id,
                    "kind": rec.kind,
                    "outcome": rec.outcome,
                    "choice": {"index": rec.choice.index, "basis": sorted(rec.choice.basis)},
                    "results": [{"text": r.text, "sources": list(r.sources)} for r in rec.results],
                    "leaks": [jsonable(leak) for leak in rec.leaks],
                }
                lines.append(json.dumps(line, ensure_ascii=False, separators=(",", ":")))
    return lines


# ---- Markdown --------------------------------------------------------------------------------


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def markdown_table(headers: list[str], rows: list[list[Any]]) -> list[str]:
    """A Markdown table, one line per row plus a trailing blank line; `|` and newlines in cells are escaped."""
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    out += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return [*out, ""]


def _num(x: float | None, digits: int = 3) -> str:
    return NA if x is None else f"{x:.{digits}f}"


def ci_text(ci: tuple[float, float] | None) -> str:
    """An interval as `[low, high]`, or n/a."""
    return NA if ci is None else f"[{ci[0]:.3f}, {ci[1]:.3f}]"


def rate_text(r: Rate | None) -> str:
    """A rate as `value (n=N) [low, high]`, or n/a when there is nothing to rate."""
    if r is None or r.value is None:
        return NA
    return f"{r.value:.3f} (n={r.n}) {ci_text(r.ci)}"


def _delay(delays: list[Delay], never: str) -> str:
    """Median delay and the share of facts for which it never happened (labelled `never`)."""
    if not delays:
        return NA
    seen = [d.seconds for d in delays if d.seconds is not None]
    median = f"{statistics.median(seen):.0f}s" if seen else "-"
    return f"중앙값 {median}, {never} {len(delays) - len(seen)}/{len(delays)}"


def _worse_than(m: Metrics, repeat_n: Metrics | None) -> str:
    if repeat_n is None:
        return NA
    worse = sorted(
        f
        for f, t in m.by_family.items()
        if t["m1"].value is not None
        and (rn := repeat_n.by_family.get(f)) is not None
        and rn["m1"].value is not None
        and t["m1"].value > rn["m1"].value
    )
    return ", ".join(worse) or "-"


def _family_rows(
    ordered: list[EngineScore], ids: Mapping[str, str], table: Callable[[Metrics], Mapping[str, FamilyRow]]
) -> list[list[Any]]:
    rows = []
    for s in ordered:
        for family, t in table(s.metrics).items():
            rows.append([ids[s.engine_id], family, rate_text(t["m1"]), rate_text(t["m2"]), t["m3"]])
    return rows


def _section_judgment(ordered: list[EngineScore], ids: Mapping[str, str]) -> list[str]:
    rows = [
        [
            ids[s.engine_id],
            rate_text(s.metrics.m1),
            rate_text(s.metrics.m2),
            s.metrics.m3,
            "통과" if s.verdict.passed else "탈락",
            "; ".join(s.verdict.reasons) or "-",
        ]
        for s in ordered
    ]
    out = ["## 판정", "", *markdown_table(["엔진", "M1", "M2", "M3", "결과", "근거"], rows)]
    repeated = [s for s in ordered if len(s.repeats) > 1]
    if repeated:
        out += ["### 실행별 값", "", "판정의 M1·M2는 실행별 값의 평균이고, 신뢰구간은 첫 실행 기준이다.", ""]
        runs = [
            [ids[s.engine_id], i, rate_text(r.m1), rate_text(r.m2), r.m3]
            for s in repeated
            for i, r in enumerate(s.repeats, 1)
        ]
        out += markdown_table(["엔진", "실행", "M1", "M2", "M3"], runs)
    return out


def _section_aux(
    ordered: list[EngineScore], ids: Mapping[str, str], by_name: Mapping[str, EngineScore]
) -> list[str]:
    repeat_n = by_name["repeat_n"].metrics if "repeat_n" in by_name else None
    rows = []
    for s in ordered:
        m, rel = s.metrics, _relative(s, by_name) or {}
        worst = NA if m.worst_family is None else f"{m.worst_family[0]} ({m.worst_family[1]:.3f})"
        rows.append(
            [
                ids[s.engine_id],
                rate_text(m.shallow_fix),
                _delay(m.retraction, UNRETRACTED),
                rate_text(m.reach),
                _delay(m.reflection, UNREFLECTED),
                rate_text(m.contamination),
                rate_text(m.sourceless),
                rate_text(m.promote_fn),
                rate_text(m.promote_fp),
                _num(rel.get("improvement_ratio")),
                _num(rel.get("repeat_mistake_reduction")),
                worst,
                "-" if s.engine_id == "repeat_n" else _worse_than(m, repeat_n),
                rate_text(s.flip),
            ]
        )
    headers = ["엔진", "얕은 지식 고착률", "철회 지연", "유효 지식 도달률", "반영 지연", "오염 노출률",
               "출처 없는 결과", "promote FN", "promote FP", "개선 달성률", "반복 실수 감소율", "최악 계열",
               "repeat_n보다 나쁜 계열", "재실행 뒤집힘률"]
    return ["## 보조·관찰", "", *markdown_table(headers, rows)]


def _section_ranking(ranking: list[RankEntry], ids: Mapping[str, str]) -> list[str]:
    out = ["## 순위", ""]
    if not ranking:
        return [*out, "통과한 엔진이 없다.", ""]
    rows = [
        [
            e.position,
            ids[e.engine_id],
            "동률" if e.tied_with_previous else "-",
            e.tiebreak or "-",
            ci_text(e.diff_ci),
        ]
        for e in ranking
    ]
    out.append("차이는 바로 앞 순위와의 promote TP 비율 차이(부트스트랩 95% 구간)다.")
    out.append("")
    return [*out, *markdown_table(["순위", "엔진", "앞 순위와", "동률 판정 기준", "차이 95% 구간"], rows)]


def _section_performance(ordered: list[EngineScore], ids: Mapping[str, str]) -> list[str]:
    rows = [
        [
            ids[s.engine_id],
            _num(m.record_ms_p50, 2),
            _num(m.record_ms_p95, 2),
            _num(m.search_ms_p50, 2),
            _num(m.search_ms_p95, 2),
            _num(m.context_chars_mean, 1),
        ]
        for s in ordered
        for m in [s.metrics]
    ]
    headers = ["엔진", "record p50 (ms)", "record p95 (ms)", "search p50 (ms)", "search p95 (ms)",
               "질문당 컨텍스트 (문자)"]
    return ["## 성능", "", *markdown_table(headers, rows)]


def _section_limits(meta: RunMeta, ids: Mapping[str, str], scrub: Callable[[str], str]) -> list[str]:
    rows = []
    for name, info in sorted(meta.engine_infos.items(), key=lambda kv: order_key(ids)(kv[0])):
        notes = []
        if not info.virtual_clock:
            notes.append("가상 시계 미지원: 진실 변경·철회 지연 결과에 주석 필요")
        if not info.sources:
            notes.append("출처 미반환: 출처 관련 결과에 주석 필요")
        if not info.scopes:
            notes.append("범위 미지원")
        shown = info_json(name, info, ids, scrub)
        config = json.dumps(shown["config"], ensure_ascii=False, sort_keys=True)
        rows.append([ids[name], shown["version"], info.virtual_clock, info.sources, info.scopes,
                     config, "; ".join(notes) or "-"])
    headers = ["엔진", "버전", "virtual_clock", "sources", "scopes", "설정", "비고"]
    return ["## 엔진 한계", "", *markdown_table(headers, rows)]


_STATUS_LABEL = {"error": "오류", "unavailable": "사용 불가", "skipped": "건너뜀"}


def _section_errors(
    meta: RunMeta,
    repeat_runs: Mapping[str, list[list[ScenarioRun]]],
    ids: Mapping[str, str],
    scrub: Callable[[str], str],
) -> list[str]:
    """Every scenario run of every repeat that did not finish; the verdict counts all repeats, so must this."""
    failed = [
        (name, repeat, run)
        for name in sorted(repeat_runs, key=order_key(ids))
        for repeat, runs in enumerate(repeat_runs[name], 1)
        for run in sorted(runs, key=lambda r: r.scenario_id)
        if run.error is not None
    ]
    out = ["## 오류 시나리오", ""]
    if meta.sealed:
        n_skipped = sum(run.status == "skipped" for _, _, run in failed)
        n_unavailable = sum(run.status == "unavailable" for _, _, run in failed)
        line = f"오류가 난 시나리오 수: {len(failed) - n_skipped}"
        if n_unavailable:
            line += f" (그중 사용 불가 {n_unavailable})"
        lines = [line]
        if n_skipped:
            lines.append(f"건너뛴 시나리오 수: {n_skipped}")
        return [*out, *lines, ""]
    if not failed:
        return [*out, "없음", ""]
    rows = [
        [ids[name], repeat, run.scenario_id, _STATUS_LABEL.get(run.status or "error", "오류"), scrub(run.error or "")]
        for name, repeat, run in failed
    ]
    return [*out, *markdown_table(["엔진", "회차", "시나리오", "상태", "오류"], rows)]


def _repeated(meta: RunMeta) -> bool:
    """Whether any engine ran more than once, so its tables pool repeats."""
    return any(n > 1 for n in meta.repeats.values())


def manifest_line(meta: RunMeta) -> str:
    """The report line value for the manifest check: no, or yes with the approved count and hash."""
    if meta.approved is None:
        return "아니오"
    return f"예 (승인 {meta.approved.count}개, 해시 {meta.approved.hash})"


def _section_head(meta: RunMeta, ids: Mapping[str, str]) -> list[str]:
    """Title and run facts: what was run, on what, and how repeats were pooled."""
    roots = (
        f"- 시나리오 경로 수: {len(meta.scenario_roots)}"
        if meta.sealed
        else f"- 시나리오 경로: {', '.join(meta.scenario_roots) or '-'}"
    )
    repeats = ", ".join(f"{ids[name]} {n}" for name, n in _ordered_repeats(meta, ids)) or "-"
    return [
        "# 메모리 평가 리포트",
        "",
        *([DRAFTS_WARNING, ""] if meta.include_drafts else []),
        f"- 실행: {meta.run_id}",
        f"- 실행 일시: {meta.started_at.isoformat()}",
        f"- 하네스 버전: {meta.harness_version}",
        f"- 설정 해시: {meta.config_hash}",
        f"- 시나리오 세트 해시: {meta.scenario_set_hash}",
        f"- 매니페스트 검증: {manifest_line(meta)}",
        f"- 시나리오 수: {meta.n_scenarios}",
        f"- 머신: {meta.machine}",
        f"- 봉인 모드: {'예' if meta.sealed else '아니오'}",
        f"- 초안 포함: {'예' if meta.include_drafts else '아니오'}",
        roots,
        f"- 반복 실행: {repeats}",
        *([f"- 집계: {AGGREGATION_NOTE}"] if _repeated(meta) else []),
        "",
    ]


def _section_breakdowns(meta: RunMeta, ordered: list[EngineScore], ids: Mapping[str, str]) -> list[str]:
    """M1-M3 by family, in feedback mode by family, and M1/M2 by who wrote the events."""
    return [
        "## 계열별",
        "",
        *([POOLING_CAVEAT, ""] if _repeated(meta) else []),
        *markdown_table(["엔진", "계열", "M1", "M2", "M3"], _family_rows(ordered, ids, lambda m: m.by_family)),
        "## 되먹임",
        "",
        *markdown_table(
            ["엔진", "계열", "M1", "M2", "M3"],
            _family_rows(ordered, ids, lambda m: m.feedback_by_family),
        ),
        "## 출처별",
        "",
        *markdown_table(
            ["엔진", "출처", "M1", "M2"],
            [
                [ids[s.engine_id], author, rate_text(t["m1"]), rate_text(t["m2"])]
                for s in ordered
                for author, t in s.metrics.by_author.items()
            ],
        ),
    ]


def _section_selfcheck(meta: RunMeta, selfcheck: list[CheckResult], scrub: Callable[[str], str]) -> list[str]:
    """The baseline self-check; details are hidden under --sealed."""
    rows = [[c.name, "통과" if c.ok else "실패", "-" if meta.sealed else scrub(c.detail)] for c in selfcheck]
    return ["## 자가 검증", "", *markdown_table(["검사", "결과", "상세"], rows)]


def _markdown(
    meta: RunMeta,
    ordered: list[EngineScore],
    ranking: list[RankEntry],
    repeat_runs: Mapping[str, list[list[ScenarioRun]]],
    selfcheck: list[CheckResult],
    ids: Mapping[str, str],
    scrub: Callable[[str], str],
) -> str:
    by_name = {s.engine_id: s for s in ordered}
    lines = [
        *_section_head(meta, ids),
        *_section_judgment(ordered, ids),
        *_section_aux(ordered, ids, by_name),
        *_section_breakdowns(meta, ordered, ids),
        *_section_ranking(ranking, ids),
        *_section_performance(ordered, ids),
        *_section_limits(meta, ids, scrub),
        *_section_errors(meta, repeat_runs, ids, scrub),
        *_section_selfcheck(meta, selfcheck, scrub),
    ]
    return "\n".join(lines)


# ---- entry point -----------------------------------------------------------------------------


def write_report(
    out_dir: Path,
    meta: RunMeta,
    scores: list[EngineScore],
    ranking: list[RankEntry],
    runs: Mapping[str, list[ScenarioRun]],
    selfcheck: list[CheckResult],
    blind_seed: int | None = None,
    repeat_runs: Mapping[str, list[list[ScenarioRun]]] | None = None,
) -> None:
    """Write report.md, summary.json, results.jsonl and engine_ids.json to `out_dir`.

    Engine names other than the baselines become blind ids everywhere except engine_ids.json,
    which alone records the mapping and the seed.

    Args:
        out_dir: Directory to create and write into.
        meta: Run-level facts.
        scores: Every engine's metrics and verdict.
        ranking: Ranked candidates, see `selection.rank`.
        runs: Engine name to its scenario runs (first repeat), for results.jsonl.
        selfcheck: Self-check results.
        blind_seed: The run's blind seed: it shuffles the blind ids, and `harness run` also
            derives its namespace key from it (`replay.blind_key`). A fresh random seed by
            default.
        repeat_runs: Engine name to its runs of every repeat, for the error section (the verdict
            counts errors of all repeats). Defaults to `runs` as a single repeat.
    """
    if blind_seed is None:
        blind_seed = secrets.randbits(64)
    names = {
        *(s.engine_id for s in scores),
        *(e.engine_id for e in ranking),
        *runs,
        *meta.engine_infos,
        *meta.repeats,
    }
    if repeat_runs is None:
        repeat_runs = {name: [r] for name, r in runs.items()}
    ids = blind_ids(sorted(names), blind_seed)
    scrub = scrubber(ids, meta.engine_infos)
    key = order_key(ids)
    ordered = sorted(scores, key=lambda s: key(s.engine_id))

    out_dir.mkdir(parents=True, exist_ok=True)
    # First, so the blind-id mapping survives a failure while rendering the rest of the report.
    blind = {v: k for k, v in sorted(ids.items(), key=lambda kv: key(kv[0])) if v != k}
    _ = (out_dir / "engine_ids.json").write_text(
        json.dumps({"seed": blind_seed, "ids": blind}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    summary = _summary(meta, ordered, ranking, selfcheck, ids, scrub)
    _ = (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    results = out_dir / "results.jsonl"
    if meta.sealed:
        results.unlink(missing_ok=True)
    else:
        lines = result_lines(runs, sorted(runs, key=key), ids)
        _ = results.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    _ = (out_dir / "report.md").write_text(
        _markdown(meta, ordered, ranking, repeat_runs, selfcheck, ids, scrub) + "\n", encoding="utf-8"
    )
