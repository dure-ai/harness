"""The scenario set manifest: a scenario checkout's statement of which set it holds.

A scenario set can live outside this repository (`harness run --scenarios-dir`). The harness
then has no package dependency on it; the only contract is the scenario YAML format and this
manifest. A checkout puts `scenarios-manifest.json` in the set's directory or in one of its
parents. The search goes up to the nearest directory holding `.git`, which for a copy without its
own `.git` inside another repository is that repository's root. The harness refuses to evaluate a
set whose files do not hash to the manifest's `scenario_set_sha256`.

The hash is `ScenarioSet.hash` of the approved files only (`load_set(..., include_drafts=False)`)
with paths relative to the directory given to `--scenarios-dir`. Drafts may be added to a run,
but they are not part of what the manifest vouches for.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import ClassVar, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from harness.scenario.load import ScenarioSet
from harness.scenario.model import Timestamp

MANIFEST_NAME = "scenarios-manifest.json"
MANIFEST_VERSION = "1.0"
# The manifest search stops at the nearest directory holding this.
CHECKOUT_MARKER = ".git"


class Manifest(BaseModel):
    """`scenarios-manifest.json`, schema version 1.0.

    Attributes:
        schema_version: Manifest format version, "1.0" for this schema.
        set_name: Name of the scenario set, for people; not blank.
        created_at: When the manifest was written, with a UTC offset.
        approved_count: Number of approved scenario files in the set.
        scenario_set_sha256: SHA-256 over (relative path, content hash) of the approved files,
            with paths relative to the set directory; the scenario set hash a report records
            for a run of exactly those files.
    """

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, title="ScenariosManifest")

    schema_version: Literal["1.0"]
    set_name: str = Field(min_length=1, pattern=r"\S")
    created_at: Timestamp
    approved_count: int = Field(ge=0)
    scenario_set_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class ManifestError(Exception):
    """A manifest could not be read, or does not match the scenario set.

    Attributes:
        path: The manifest file.
        message: What went wrong; it holds hashes, counts and field names, never scenario content.
    """

    def __init__(self, path: Path, message: str):
        super().__init__(f"{path}: {message}")
        self.path: Path = path
        self.message: str = message


def _search_dirs(start: Path) -> list[Path]:
    """`start` and its parents up to the nearest one holding `.git`; only `start` if none does."""
    chain = [start, *start.parents]
    for i, directory in enumerate(chain):
        if (directory / CHECKOUT_MARKER).exists():
            return chain[: i + 1]
    return [start]


def find_manifest(scenarios_dir: Path) -> Path | None:
    """The nearest manifest at or above `scenarios_dir`, stopping at the nearest `.git`.

    With no `.git` at or above `scenarios_dir`, only the directory itself is searched. A copy
    without its own `.git` placed inside another repository (an unpacked archive, say) is searched
    up to that repository's root, so a manifest there can be picked; its hash then does not
    match and the command stops with exit code 2.

    Args:
        scenarios_dir: The scenario set directory.

    Returns:
        The manifest path, or None if no searched directory has one.
    """
    for directory in _search_dirs(scenarios_dir.resolve()):
        candidate = directory / MANIFEST_NAME
        if candidate.is_file():
            return candidate
    return None


def read_manifest(path: Path) -> Manifest:
    """Parse and validate a manifest file.

    Validation is strict, so the reader is never looser than the published schema: a count
    written as a string or a boolean, or a time written as a number, is refused rather than
    converted. A time without a UTC offset is refused by both: the schema's `created_at` pattern
    requires the offset, since validators need not check `format: date-time`, and every string
    the pattern matches is one this reader accepts.

    Raises:
        ManifestError: If the file does not read as a JSON object, has another schema_version,
            or does not fit the schema.
    """
    try:
        text = path.read_text(encoding="utf-8")
        raw = cast(object, json.loads(text))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ManifestError(path, f"cannot read the manifest: {e}") from e
    if not isinstance(raw, dict):
        raise ManifestError(path, "the manifest is not a JSON object")
    version = cast(dict[str, object], raw).get("schema_version")
    if version != MANIFEST_VERSION:
        raise ManifestError(
            path, f"unsupported schema_version {version!r}; this harness reads {MANIFEST_VERSION!r}"
        )
    try:
        return Manifest.model_validate_json(text, strict=True)
    except ValidationError as e:
        fields = sorted({".".join(str(p) for p in err["loc"]) for err in e.errors()})
        raise ManifestError(
            path, f"the manifest does not fit schema {MANIFEST_VERSION} (fields: {', '.join(fields)})"
        ) from e


def check_manifest(path: Path, manifest: Manifest, approved: ScenarioSet, scenarios_dir: Path) -> None:
    """Check that `approved` is the set the manifest describes.

    Args:
        path: The manifest file, for the error.
        manifest: The parsed manifest.
        approved: The set's approved files, loaded without drafts.
        scenarios_dir: The directory the set was loaded from; the hash's paths are relative to it.

    Raises:
        ManifestError: If the hash or the approved count differs; its message names every
            difference, so a reader sees at once whether files were added or removed (both
            differ) or only changed (the hash alone).
    """
    problems: list[str] = []
    if approved.hash != manifest.scenario_set_sha256:
        # The manifest does not record the directory it was built for, so a manifest from a
        # parent directory also mismatches when a different directory was passed.
        hint = (
            ""
            if path.resolve().parent == scenarios_dir.resolve()
            else " (the manifest is in a parent directory; its hash uses paths relative to the "
            + "directory it was built for, so pass that directory)"
        )
        problems.append(
            f"scenario set hash {approved.hash} does not match the manifest's "
            + f"scenario_set_sha256 {manifest.scenario_set_sha256}{hint}"
        )
    if len(approved.scenarios) != manifest.approved_count:
        problems.append(
            f"{len(approved.scenarios)} approved scenario(s) but the manifest's approved_count "
            + f"is {manifest.approved_count}"
        )
    if problems:
        raise ManifestError(path, "; ".join(problems))


def build_manifest(set_name: str, approved: ScenarioSet, created_at: datetime) -> Manifest:
    """The manifest that describes `approved`, the set's approved files loaded without drafts."""
    return Manifest(
        schema_version=MANIFEST_VERSION,
        set_name=set_name,
        created_at=created_at,
        approved_count=len(approved.scenarios),
        scenario_set_sha256=approved.hash,
    )


def dump_manifest(manifest: Manifest) -> str:
    """The manifest as the JSON text a checkout commits (two-space indent, trailing newline)."""
    return json.dumps(manifest.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
