"""Versioned JSON Schemas for the files a scenario repository shares with the harness.

The harness owns the scenario YAML format (`scenario.model.Scenario`) and the set manifest
(`scenario.manifest.Manifest`). A scenario repository that does not import the harness checks its
files against these schemas instead. The committed files under `schemas/` are generated from the
models; a test fails when they drift. Regenerate with:

    uv run python -m harness.scenario.schema schemas

Raise the version in a file name when a change makes files that the old schema accepted fail, or
the other way round; the scenario repository pins the version it was written for.
"""

import json
import sys
from pathlib import Path

from pydantic import BaseModel

from harness.scenario.manifest import MANIFEST_VERSION, Manifest
from harness.scenario.model import Scenario

SCENARIO_SCHEMA_VERSION = "1.0"
DRAFT = "https://json-schema.org/draft/2020-12/schema"
ID_BASE = "https://raw.githubusercontent.com/dure-ai/harness/main/schemas/"
SCHEMAS: dict[str, tuple[type[BaseModel], str]] = {
    "scenario": (Scenario, SCENARIO_SCHEMA_VERSION),
    "scenarios-manifest": (Manifest, MANIFEST_VERSION),
}


def schema_file_name(name: str, version: str) -> str:
    """`<name>-<version>.schema.json`."""
    return f"{name}-{version}.schema.json"


def schema_text(model: type[BaseModel], file_name: str) -> str:
    """The JSON Schema of `model` as committed: sorted keys, two-space indent, trailing newline."""
    schema = {"$schema": DRAFT, "$id": ID_BASE + file_name, **model.model_json_schema(mode="validation")}
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def schema_files() -> dict[str, str]:
    """File name to text for every shared schema."""
    files: dict[str, str] = {}
    for name, (model, version) in sorted(SCHEMAS.items()):
        file_name = schema_file_name(name, version)
        files[file_name] = schema_text(model, file_name)
    return files


def write_schemas(out: Path) -> list[Path]:
    """Write every shared schema into `out`; returns the paths written."""
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for file_name, text in schema_files().items():
        path = out / file_name
        _ = path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m harness.scenario.schema <out-dir>")
    for written_path in write_schemas(Path(sys.argv[1])):
        print(written_path)
