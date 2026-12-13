"""`--scenarios-dir`: a scenario checkout outside this repository, checked against its manifest."""

import ast
import json
from datetime import UTC, datetime
from pathlib import Path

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
from tests.test_cli import runner, write
from tests.test_selfcheck import poison, truth_change

REPO = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 1, 1, tzinfo=UTC)
# The scenario repository's top-level module; the harness must run without it.
SCENARIOS_PACKAGE = "dure_scenarios"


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
        ({"extra": 1}, "extra"),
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
    check_manifest(path, manifest, approved)
    with pytest.raises(ManifestError, match="does not match"):
        check_manifest(path, manifest.model_copy(update={"scenario_set_sha256": "0" * 64}), approved)
    with pytest.raises(ManifestError, match="approved_count is 3"):
        check_manifest(path, manifest.model_copy(update={"approved_count": 3}), approved)


# ---- CLI --------------------------------------------------------------------------------------


def test_matching_manifest_loads(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir.parents[1], set_dir)
    result = selfcheck("--scenarios-dir", str(set_dir))
    assert result.exit_code == 0, result.output
    assert "oracle_perfect" in result.output


def test_edited_file_exits_2(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir.parents[1], set_dir)
    write(set_dir, truth_change(), name="extra.yaml")  # a third approved file the manifest does not know
    result = selfcheck("--scenarios-dir", str(set_dir))
    assert result.exit_code == 2
    assert "does not match the manifest's scenario_set_sha256" in result.output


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


def test_run_records_the_directory_as_its_root(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir)
    out = tmp_path / "out"
    result = runner.invoke(app, ["run", "--scenarios-dir", str(set_dir), "--out", str(out)])
    assert result.exit_code == 0, result.output
    report = Path(result.output.strip().splitlines()[-1])
    meta = json.loads((report.parent / "summary.json").read_text(encoding="utf-8"))["meta"]
    assert meta["scenario_roots"] == [str(set_dir)]
    assert meta["scenario_set_hash"] == read_manifest(set_dir / MANIFEST_NAME).scenario_set_sha256


def test_seeds_checks_the_manifest(tmp_path):
    set_dir = checkout(tmp_path)
    write_manifest(set_dir, set_dir, approved_count=9)
    result = runner.invoke(app, ["seeds", "--scenarios-dir", str(set_dir), "--out", str(tmp_path / "out")])
    assert result.exit_code == 2


def test_scenario_manifest_command_writes_what_the_check_accepts(tmp_path):
    set_dir = checkout(tmp_path)
    result = runner.invoke(app, ["scenario", "manifest", str(set_dir), "--set-name", "dev"])
    assert result.exit_code == 0, result.output
    (set_dir / MANIFEST_NAME).write_text(result.output, encoding="utf-8")
    manifest = read_manifest(set_dir / MANIFEST_NAME)
    assert (manifest.set_name, manifest.approved_count) == ("dev", 2)
    assert selfcheck("--scenarios-dir", str(set_dir)).exit_code == 0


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
        for top in ("src", "tests", "tools", "experiments")
        for path in sorted((REPO / top).rglob("*.py"))
        if SCENARIOS_PACKAGE in _imported_modules(path)
    ]
    assert offenders == []
