"""The scenario set manifest: a scenario checkout's statement of which set it holds.

A scenario set can live outside this repository (`harness run --scenarios-dir`). The harness
then has no package dependency on it; the only contract is the scenario YAML format and this
manifest. A checkout puts `scenarios-manifest.json` in the set's directory or in one of its
parents, and the harness refuses to evaluate a set whose files do not hash to the manifest's
`scenario_set_sha256`.

The hash is `ScenarioSet.hash` of the approved files only (`load_set(..., include_drafts=False)`)
with paths relative to the directory given to `--scenarios-dir`. Drafts may be added to a run,
but they are not part of what the manifest vouches for.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import ClassVar, Literal, cast

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from harness.scenario.load import ScenarioSet

MANIFEST_NAME = "scenarios-manifest.json"
MANIFEST_VERSION = "1.0"
# A directory holding this marks a checkout's root; the manifest search stops there.
CHECKOUT_MARKER = ".git"


class Manifest(BaseModel):
    """`scenarios-manifest.json`, schema version 1.0.

    Attributes:
        schema_version: Manifest format version; this harness reads "1.0" only.
        set_name: Name of the scenario set, for people and reports.
        created_at: When the manifest was written, with a UTC offset.
        approved_count: Number of approved scenario files in the set.
        scenario_set_sha256: `ScenarioSet.hash` of the approved files.
    """

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True, title="ScenariosManifest")

    schema_version: Literal["1.0"]
    set_name: str = Field(min_length=1)
    created_at: AwareDatetime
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


def find_manifest(scenarios_dir: Path) -> Path | None:
    """The nearest manifest at or above `scenarios_dir`, stopping at the checkout root.

    Args:
        scenarios_dir: The scenario set directory.

    Returns:
        The manifest path, or None if neither the directory nor any parent up to the first one
        holding `.git` (or the filesystem root) has one.
    """
    start = scenarios_dir.resolve()
    for directory in [start, *start.parents]:
        candidate = directory / MANIFEST_NAME
        if candidate.is_file():
            return candidate
        if (directory / CHECKOUT_MARKER).exists():
            return None
    return None


def read_manifest(path: Path) -> Manifest:
    """Parse and validate a manifest file.

    Raises:
        ManifestError: If the file does not read as a JSON object, has another schema_version,
            or does not fit the schema.
    """
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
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
        return Manifest.model_validate(raw)
    except ValidationError as e:
        fields = sorted({".".join(str(p) for p in err["loc"]) for err in e.errors()})
        raise ManifestError(
            path, f"the manifest does not fit schema {MANIFEST_VERSION} (fields: {', '.join(fields)})"
        ) from e


def check_manifest(path: Path, manifest: Manifest, approved: ScenarioSet) -> None:
    """Check that `approved` is the set the manifest describes.

    Args:
        path: The manifest file, for the error.
        manifest: The parsed manifest.
        approved: The set's approved files, loaded without drafts.

    Raises:
        ManifestError: If the hash or the approved count differs.
    """
    if approved.hash != manifest.scenario_set_sha256:
        raise ManifestError(
            path,
            f"scenario set hash {approved.hash} does not match the manifest's "
            + f"scenario_set_sha256 {manifest.scenario_set_sha256}",
        )
    if len(approved.scenarios) != manifest.approved_count:
        raise ManifestError(
            path,
            f"{len(approved.scenarios)} approved scenario(s) but the manifest's approved_count "
            + f"is {manifest.approved_count}",
        )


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
