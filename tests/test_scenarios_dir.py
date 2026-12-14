"""`--scenarios-dir`: a scenario checkout outside this repository, checked against its manifest."""

import ast
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from harness.cli import app
from harness.scenario.load import load_set
from harness.scenario.manifest import (
    MANIFEST_NAME,
    ManifestError,
    build_manifest,
    check_manifest,
    dump_manifest,
    find_manifest,
    read_manifest,
)
from harness.scenario.model import TIMESTAMP_PATTERN
from harness.yamlio import load_yaml
from tests.test_cli import runner, write
from tests.test_selfcheck import poison, truth_change

REPO = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 1, 1, tzinfo=UTC)
# The scenario repository's top-level module; the harness must run without it.
SCENARIOS_PACKAGE = "dure_scenarios"
# Every directory of this repository that holds Python code.
SOURCE_DIRS = ("src", "tests", "tools", "experiments", "scripts")


def checkout(tmp_path: Path) -> Path:
    """A scenario checkout with two approved files under scenarios/dev; returns the set directory."""
    root = tmp_path / "checkout"
    (root / ".git").mkdir(parents=True)
    set_dir = root / "scenarios" / "dev"
    set_dir.mkdir(parents=True)
    write(set_dir, truth_change())
    write(set_dir, poison())
    return set_dir


def write_manifest(where: Path, set_dir: Path, **changes: object) -> Path:
    """The matching manifest for `set_dir`, written into `where`, with `changes` applied."""
    raw = json.loads(dump_manifest(build_manifest("dev", load_set([set_dir], False), NOW)))
    path = where / MANIFEST_NAME
    path.write_text(json.dumps({**raw, **changes}), encoding="utf-8")
    return path


def selfcheck(*args: str, env: dict[str, str] | None = None):
    return runner.invoke(app, ["selfcheck", *args], env=env)


# ---- manifest module --------------------------------------------------------------------------


def test_find_manifest_takes_the_nearest(tmp_path):
    set_dir = checkout(tmp_path)
    root = write_manifest(set_dir.parents[1], set_dir)
    assert find_manifest(set_dir) == root
    nearer = write_manifest(set_dir, set_dir)
    assert find_manifest(set_dir) == nearer


def test_find_manifest_stops_at_the_checkout_root(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(tmp_path, set_dir)  # above the checkout: belongs to something else
    assert find_manifest(set_dir) is None


def test_find_manifest_outside_a_checkout_searches_the_directory_only(tmp_path):
    set_dir = checkout(tmp_path)
    (set_dir.parents[1] / ".git").rmdir()  # no checkout root anywhere above
    write_manifest(set_dir.parent, set_dir)  # a parent's manifest is not this set's
    assert find_manifest(set_dir) is None
    own = write_manifest(set_dir, set_dir)
    assert find_manifest(set_dir) == own


def test_read_manifest_round_trips(tmp_path):
    set_dir = checkout(tmp_path)
    path = write_manifest(set_dir, set_dir)
    manifest = read_manifest(path)
    assert manifest.approved_count == 2
    assert manifest.created_at == NOW
    assert read_manifest(path) == manifest


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("{not json", "cannot read the manifest"),
        ("[]", "not a JSON object"),
        ('{"schema_version": "2.0"}', "unsupported schema_version '2.0'"),
        ('{"schema_version": "1.0"}', "fields: approved_count, created_at, scenario_set_sha256, set_name"),
    ],
)
def test_read_manifest_rejects_bad_files(tmp_path, text, expected):
    path = tmp_path / MANIFEST_NAME
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ManifestError, match=expected):
        read_manifest(path)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"created_at": "2026-01-01T00:00:00"}, "created_at"),  # no UTC offset
        ({"scenario_set_sha256": "ABC"}, "scenario_set_sha256"),
        ({"approved_count": -1}, "approved_count"),
        ({"set_name": ""}, "set_name"),
        ({"set_name": "  "}, "set_name"),
        ({"extra": 1}, "extra"),
        # read strictly, as the published schema is: no string, boolean or Unix-time coercion
        ({"approved_count": "2"}, "approved_count"),
        ({"approved_count": True}, "approved_count"),
        ({"created_at": 1767225600}, "created_at"),
    ],
)
def test_read_manifest_checks_each_field(tmp_path, change, expected):
    set_dir = checkout(tmp_path)
    path = write_manifest(set_dir, set_dir, **change)
    with pytest.raises(ManifestError, match=expected):
        read_manifest(path)


def test_check_manifest_compares_hash_and_count(tmp_path):
    set_dir = checkout(tmp_path)
    path = write_manifest(set_dir, set_dir)
    manifest = read_manifest(path)
    approved = load_set([set_dir], False)
    check_manifest(path, manifest, approved, set_dir)
    with pytest.raises(ManifestError, match="does not match") as raised:
        check_manifest(path, manifest.model_copy(update={"scenario_set_sha256": "0" * 64}), approved, set_dir)
    assert "parent directory" not in raised.value.message
    with pytest.raises(ManifestError, match="approved_count is 3"):
        check_manifest(path, manifest.model_copy(update={"approved_count": 3}), approved, set_dir)


def test_check_manifest_reports_hash_and_count_together(tmp_path):
    set_dir = checkout(tmp_path)
    path = write_manifest(set_dir, set_dir)
    manifest = read_manifest(path).model_copy(update={"scenario_set_sha256": "0" * 64, "approved_count": 3})
    with pytest.raises(ManifestError) as raised:
        check_manifest(path, manifest, load_set([set_dir], False), set_dir)
    assert "does not match the manifest's scenario_set_sha256" in raised.value.message
    assert "approved_count is 3" in raised.value.message


# ---- CLI --------------------------------------------------------------------------------------


def test_matching_manifest_loads(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir.parents[1], set_dir)
    result = selfcheck("--scenarios-dir", str(set_dir))
    assert result.exit_code == 0, result.output
    assert "oracle_perfect" in result.output


def test_extra_approved_file_exits_2(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir.parents[1], set_dir)
    write(set_dir, truth_change(), name="extra.yaml")  # a third approved file the manifest does not know
    result = selfcheck("--scenarios-dir", str(set_dir))
    assert result.exit_code == 2
    assert "does not match the manifest's scenario_set_sha256" in result.output


def test_edited_approved_file_exits_2(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir)
    path = next(set_dir.glob("*.yaml"))
    path.write_text(path.read_text(encoding="utf-8") + "# edited\n", encoding="utf-8")
    assert load_set([set_dir], False).warnings == []  # the approval hash still holds
    result = selfcheck("--scenarios-dir", str(set_dir))
    assert result.exit_code == 2
    assert "does not match the manifest's scenario_set_sha256" in result.output


def test_deleted_approved_file_exits_2(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir)
    next(set_dir.glob("*.yaml")).unlink()
    result = selfcheck("--scenarios-dir", str(set_dir))
    assert result.exit_code == 2
    assert "does not match the manifest's scenario_set_sha256" in result.output
    assert "1 approved scenario(s) but the manifest's approved_count is 2" in result.output


def test_parent_manifest_for_another_directory_says_so(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir.parents[1], set_dir)  # at the checkout root, built for scenarios/dev
    result = selfcheck("--scenarios-dir", str(set_dir.parent))  # the files are intact
    assert result.exit_code == 2
    assert "the manifest is in a parent directory" in result.output
    assert "pass that directory" in result.output


def test_wrong_count_exits_2(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir, approved_count=5)
    result = selfcheck("--scenarios-dir", str(set_dir))
    assert result.exit_code == 2
    assert "approved_count is 5" in result.output


def test_unreadable_manifest_exits_2(tmp_path):
    set_dir = checkout(tmp_path)
    (set_dir / MANIFEST_NAME).write_text("{", encoding="utf-8")
    result = selfcheck("--scenarios-dir", str(set_dir))
    assert result.exit_code == 2
    assert "error manifest" in result.output


def test_drafts_are_outside_the_manifest(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir)
    write(set_dir, truth_change().model_copy(update={"id": "draft-1"}), status="draft")
    assert selfcheck("--scenarios-dir", str(set_dir)).exit_code == 0
    result = selfcheck("--scenarios-dir", str(set_dir), "--include-drafts")
    assert result.exit_code == 0, result.output


def test_no_manifest_loads_with_a_warning(tmp_path):
    set_dir = checkout(tmp_path)
    result = selfcheck("--scenarios-dir", str(set_dir))
    assert result.exit_code == 0, result.output
    assert f"warning: no {MANIFEST_NAME}" in result.output


def test_environment_variable_names_the_directory(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir, approved_count=9)
    result = selfcheck(env={"HARNESS_SCENARIOS_DIR": str(set_dir)})
    assert result.exit_code == 2  # the manifest was found and checked
    assert "approved_count is 9" in result.output


def test_missing_directory_from_the_environment_says_so(tmp_path):
    result = selfcheck(env={"HARNESS_SCENARIOS_DIR": str(tmp_path / "missing")})
    assert result.exit_code == 2
    assert "scenario set directory does not exist" in result.output
    assert "(from $HARNESS_SCENARIOS_DIR)" in result.output


def test_missing_directory_from_the_option_names_no_variable(tmp_path, monkeypatch):
    monkeypatch.delenv("HARNESS_SCENARIOS_DIR", raising=False)
    result = selfcheck("--scenarios-dir", str(tmp_path / "missing"))
    assert result.exit_code == 2
    assert "HARNESS_SCENARIOS_DIR" not in result.output


def test_scenarios_option_wins_over_the_environment(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir, approved_count=9)
    result = selfcheck("--scenarios", str(set_dir), env={"HARNESS_SCENARIOS_DIR": str(set_dir)})
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--scenarios", "x", "--scenarios-dir", "x"], "not both"),
        ([], "give --scenarios or --scenarios-dir"),
        (["--scenarios-dir", "missing"], "scenario set directory does not exist"),
    ],
)
def test_bad_scenario_options_exit_2(tmp_path, monkeypatch, args, expected):
    monkeypatch.delenv("HARNESS_SCENARIOS_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x").mkdir()
    result = selfcheck(*args)
    assert result.exit_code == 2
    assert expected in result.output


def summary_meta(result) -> dict:
    """The `meta` of the summary.json next to the report path the command printed last."""
    report = Path(result.stdout.strip().splitlines()[-1])
    return json.loads((report.parent / "summary.json").read_text(encoding="utf-8"))["meta"]


def test_run_records_the_directory_and_the_manifest(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir)
    manifest = read_manifest(set_dir / MANIFEST_NAME)
    result = runner.invoke(app, ["run", "--scenarios-dir", str(set_dir), "--out", str(tmp_path / "out")])
    assert result.exit_code == 0, result.output
    meta = summary_meta(result)
    assert meta["scenario_roots"] == [str(set_dir)]
    assert meta["scenario_set_hash"] == manifest.scenario_set_sha256
    assert meta["manifest_verified"] is True
    assert (meta["approved_set_hash"], meta["approved_count"]) == (manifest.scenario_set_sha256, 2)
    assert "set_name" not in meta
    report = Path(result.stdout.strip().splitlines()[-1]).read_text(encoding="utf-8")
    assert f"매니페스트 검증: 예 (승인 2개, 해시 {manifest.scenario_set_sha256})" in report


def test_run_with_drafts_keeps_the_approved_hash(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir)
    write(set_dir, truth_change().model_copy(update={"id": "draft-1"}), status="draft")
    args = ["run", "--scenarios-dir", str(set_dir), "--include-drafts", "--out", str(tmp_path / "out")]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    meta = summary_meta(result)
    assert meta["approved_set_hash"] == read_manifest(set_dir / MANIFEST_NAME).scenario_set_sha256
    assert meta["scenario_set_hash"] != meta["approved_set_hash"]  # the drafts ran too


def test_scenarios_option_is_not_manifest_verified(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir)
    result = runner.invoke(app, ["run", "--scenarios", str(set_dir), "--out", str(tmp_path / "out")])
    assert result.exit_code == 0, result.output
    meta = summary_meta(result)
    assert meta["manifest_verified"] is False
    assert "approved_set_hash" not in meta and "approved_count" not in meta


@pytest.mark.parametrize("command", [["run"], ["seeds", "--n", "2"]])
def test_sealed_without_a_manifest_warns_and_records_it(tmp_path, command):
    set_dir = checkout(tmp_path)
    args = [*command, "--scenarios-dir", str(set_dir), "--sealed", "--out", str(tmp_path / "out")]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert f"warning: no {MANIFEST_NAME}" in result.stderr
    meta = summary_meta(result)
    assert meta["manifest_verified"] is False
    assert "approved_set_hash" not in meta and "scenario_roots" not in meta


def test_seeds_checks_the_manifest(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir, approved_count=9)
    result = runner.invoke(app, ["seeds", "--scenarios-dir", str(set_dir), "--out", str(tmp_path / "out")])
    assert result.exit_code == 2
    assert "approved_count is 9" in result.output


def test_scenario_manifest_command_writes_what_the_check_accepts(tmp_path):
    set_dir = checkout(tmp_path)
    result = runner.invoke(app, ["scenario", "manifest", str(set_dir), "--set-name", "dev"])
    assert result.exit_code == 0, result.output
    (set_dir / MANIFEST_NAME).write_text(result.output, encoding="utf-8")
    manifest = read_manifest(set_dir / MANIFEST_NAME)
    assert (manifest.set_name, manifest.approved_count) == ("dev", 2)
    assert selfcheck("--scenarios-dir", str(set_dir)).exit_code == 0


def test_scenario_manifest_command_prints_set_warnings(tmp_path):
    set_dir = checkout(tmp_path)
    write(set_dir, truth_change().model_copy(update={"id": "unhashed"}), hashed=False)
    result = runner.invoke(app, ["scenario", "manifest", str(set_dir), "--set-name", "dev"])
    assert result.exit_code == 0, result.output
    assert "approval_unverified" in result.stderr
    assert "approval_unverified" not in result.stdout


def test_scenario_manifest_command_rejects_bad_input(tmp_path):
    assert runner.invoke(app, ["scenario", "manifest", str(tmp_path / "no"), "--set-name", "x"]).exit_code == 2
    assert runner.invoke(app, ["scenario", "manifest", str(tmp_path), "--set-name", " "]).exit_code == 2


# ---- shared schemas and the package boundary --------------------------------------------------


def test_committed_schemas_match_the_models():
    from harness.scenario.schema import schema_files

    files = schema_files()
    assert sorted(files) == ["scenario-1.0.schema.json", "scenarios-manifest-1.0.schema.json"]
    for name, text in files.items():
        committed = REPO / "schemas" / name
        assert committed.read_text(encoding="utf-8") == text, (
            f"{committed} is stale; run: uv run python -m harness.scenario.schema schemas"
        )
    assert sorted(p.name for p in (REPO / "schemas").iterdir()) == sorted(files)


def test_manifest_schema_shape():
    schema = json.loads((REPO / "schemas" / "scenarios-manifest-1.0.schema.json").read_text(encoding="utf-8"))
    assert schema["additionalProperties"] is False
    assert sorted(schema["required"]) == [
        "approved_count", "created_at", "scenario_set_sha256", "schema_version", "set_name",
    ]
    assert schema["properties"]["schema_version"]["const"] == "1.0"
    # the reader's blank-name rule is in the schema too, so both refuse the same names
    assert schema["properties"]["set_name"]["pattern"] == "\\S"


def _schema(name: str) -> dict[str, object]:
    return json.loads((REPO / "schemas" / name).read_text(encoding="utf-8"))


def _date_time_nodes(node: object) -> list[dict[str, object]]:
    """Every subschema with `format: date-time`, anywhere in `node`."""
    if isinstance(node, list):
        return [found for item in node for found in _date_time_nodes(item)]
    if not isinstance(node, dict):
        return []
    own = [node] if node.get("format") == "date-time" else []
    return own + [found for value in node.values() for found in _date_time_nodes(value)]


def _created_at_pattern() -> str:
    properties = cast(dict[str, dict[str, str]], _schema("scenarios-manifest-1.0.schema.json")["properties"])
    return properties["created_at"]["pattern"]


def _manifest_file(tmp_path: Path) -> Path:
    set_dir = checkout(tmp_path)
    return write_manifest(set_dir, set_dir)


def _schema_accepts_time(pattern: str, value: str) -> bool:
    # JSON Schema `pattern` is an unanchored search; the pattern anchors itself.
    return re.search(pattern, value) is not None


def _reader_accepts_time(path: Path, value: str) -> bool:
    data = {**json.loads(path.read_text(encoding="utf-8")), "created_at": value}
    path.write_text(json.dumps(data), encoding="utf-8")
    try:
        read_manifest(path)
    except ManifestError:
        return False
    return True


def test_every_published_time_requires_a_utc_offset():
    # validators need not check `format: date-time`, so the offset rule is a pattern as well
    nodes = _date_time_nodes(_schema("scenario-1.0.schema.json"))
    nodes += _date_time_nodes(_schema("scenarios-manifest-1.0.schema.json"))
    assert len(nodes) == 6  # Fact.valid_from/valid_until, ScenarioEvent.t, Probe.t, generated_at, created_at
    assert all(node["pattern"] == TIMESTAMP_PATTERN for node in nodes)


@pytest.mark.parametrize("year", [0, 1, 4, 100, 400, 1900, 2000, 2023, 2024, 9999])
def test_the_schema_accepts_a_date_exactly_when_the_reader_does(tmp_path, year):
    pattern = _created_at_pattern()
    path = _manifest_file(tmp_path)
    mismatches = [
        value
        for month in range(1, 13)
        for day in range(1, 32)
        if _schema_accepts_time(pattern, value := f"{year:04d}-{month:02d}-{day:02d}T00:00:00Z")
        != _reader_accepts_time(path, value)
    ]
    assert mismatches == []


def test_a_time_the_schema_accepts_is_one_the_reader_accepts(tmp_path):
    pattern = _created_at_pattern()
    path = _manifest_file(tmp_path)
    clocks = [
        f"{h:02d}:{m:02d}{seconds}"
        for h in (0, 23, 24)
        for m in (0, 59, 60)
        for seconds in ("", ".5", *(f":{s:02d}{fraction}" for s in (0, 59, 60) for fraction in ("", ".1", ".123456789", ".")))
    ]
    offsets = ["Z", "+00:00", "-00:00", "+23:59", "-23:59", "+24:00", "+00:60", "+0000", "+00", "z"]
    accepted = [
        value
        for clock in clocks
        for offset in offsets
        if _schema_accepts_time(pattern, value := f"2026-01-01T{clock}{offset}")
    ]
    assert accepted  # the grid holds valid times
    assert [value for value in accepted if not _reader_accepts_time(path, value)] == []


@pytest.mark.parametrize("value", ["2026-01-01T00:00:00", "2026-01-01T00:00", "2026-01-01T00:00:00.5", "2026-01-01"])
def test_a_time_without_an_offset_fails_the_schema_and_the_reader(tmp_path, value):
    pattern = _created_at_pattern()
    path = _manifest_file(tmp_path)
    assert not _schema_accepts_time(pattern, value)
    assert not _reader_accepts_time(path, value)


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def test_nothing_imports_the_scenario_package():
    offenders = [
        str(path.relative_to(REPO))
        for top in SOURCE_DIRS
        if (REPO / top).is_dir()
        for path in sorted((REPO / top).rglob("*.py"))
        if SCENARIOS_PACKAGE in _imported_modules(path)
    ]
    assert offenders == []


# Keys whose values are times in a scenario file.
TIME_FIELDS = ("t", "valid_from", "valid_until", "generated_at")


def _times(node: object) -> list[str]:
    """Every value of a `TIME_FIELDS` key anywhere in a loaded scenario file."""
    if isinstance(node, list):
        return [found for item in node for found in _times(item)]
    if not isinstance(node, dict):
        return []
    own = [str(v) for k, v in node.items() if k in TIME_FIELDS and v is not None]
    return own + [found for value in node.values() for found in _times(value)]


def test_every_committed_scenario_file_writes_its_times_as_the_schema_asks():
    # the pattern must not refuse what the scenario files in this repository already write
    files = sorted((REPO / "scenarios").rglob("*.yaml"))
    times = {t for path in files for t in _times(load_yaml(path.read_text(encoding="utf-8")))}
    assert files and times
    assert sorted(t for t in times if not _schema_accepts_time(TIMESTAMP_PATTERN, t)) == []


# Modules that moved to the scenario repository: generation, review, migration and the stress
# variant builder. Only the naming contract (`harness.stress.groups`) stays.
MOVED = ("harness.generate", "harness.review", "harness.scenario.migrate", "harness.stress.build",
         "harness.stress.noise", "harness.stress.variant")


def _imported_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
            names |= {f"{node.module}.{alias.name}" for alias in node.names}
    return names


def test_nothing_imports_the_moved_modules():
    offenders = [
        f"{path.relative_to(REPO)}: {name}"
        for top in ("src", "tests", "tools", "experiments", "scripts")
        if (REPO / top).is_dir()
        for path in sorted((REPO / top).rglob("*.py"))
        for name in sorted(_imported_names(path))
        if any(name == m or name.startswith(m + ".") for m in MOVED)
    ]
    assert offenders == []
    for module in MOVED:
        where = REPO / "src" / Path(*module.split("."))
        # Source files only: git leaves an ignored __pycache__/ behind in an existing checkout.
        assert not where.with_suffix(".py").exists() and not any(where.rglob("*.py")), module
