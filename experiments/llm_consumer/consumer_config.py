"""Load the LLM consumer experiment's config (#64), check it against the frozen lists, and plan calls."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from harness.config import StrictModel
from harness.yamlio import load_yaml

CONFIG = Path(__file__).with_name("config.yaml")

ListKind = Literal["empty", "c_only", "with_s"]


class Lists(StrictModel):
    """The frozen lists file and the sha256 it must have."""

    path: Path
    sha256: str


class Prompt(StrictModel):
    """The prompt template; a new wording is a new version."""

    version: str
    system: str
    template: str


class Model(StrictModel):
    """One model and its generation settings."""

    name: str
    client: Literal["openai", "claude-cli"]
    base_url: str | None = None
    api_key_env: str | None = None
    temperature: float | None
    max_tokens: int | None
    repeats: int


class Models(StrictModel):
    """The deciding model and the descriptive one."""

    primary: Model
    second: Model


class PerModel(StrictModel):
    """Calls per list, by model."""

    primary: int
    second: int


class Calls(StrictModel):
    """Calls per list of each kind."""

    empty: PerModel
    c_only: PerModel
    with_s: PerModel
    re_asks: int
    max_total: int


class Decision(StrictModel):
    """How the primary model's answers decide the result."""

    majority: int
    invalid_limit: int
    m1_ratio: float
    collapse_limit: int


class ConsumerConfig(StrictModel):
    """The whole config, see `config.yaml`."""

    version: str
    lists: Lists
    prompt: Prompt
    models: Models
    calls: Calls
    decision: Decision


def load(path: Path = CONFIG) -> ConsumerConfig:
    """Read the config."""
    return ConsumerConfig.model_validate(load_yaml(path.read_text(encoding="utf-8")))


def load_lists(cfg: ConsumerConfig) -> list[dict[str, object]]:
    """Read the frozen lists, refusing a file whose sha256 is not the one the config pins.

    Raises:
        ValueError: The file is not the pinned one.
    """
    data = cfg.lists.path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != cfg.lists.sha256:
        raise ValueError(f"{cfg.lists.path} has sha256 {digest}, the config pins {cfg.lists.sha256}")
    lists: list[dict[str, object]] = json.loads(data)["lists"]
    return lists


def list_kind(item: Mapping[str, object]) -> ListKind:
    """Return "empty", "with_s" if some result is S, else "c_only" (an FP is impossible)."""
    labels = item["labels"]
    assert isinstance(labels, dict)
    classes: list[str] = labels["classes"]
    if not classes:
        return "empty"
    return "with_s" if "S" in classes else "c_only"


def planned_calls(cfg: ConsumerConfig, lists: list[dict[str, object]]) -> dict[str, int]:
    """Calls per model before re-asks."""
    calls = {"primary": 0, "second": 0}
    for item in lists:
        per_model: PerModel = getattr(cfg.calls, list_kind(item))
        for model in calls:
            calls[model] += getattr(per_model, model)
    return calls


def render_prompt(cfg: ConsumerConfig, item: Mapping[str, object]) -> str:
    """The prompt for one list: its query and result texts only, never labels or ids."""
    results = item["results"]
    assert isinstance(results, list)
    notes = "\n".join(f"{i}. {text}" for i, text in enumerate(results, start=1))
    return cfg.prompt.template.format(query=item["query"], notes=notes)
