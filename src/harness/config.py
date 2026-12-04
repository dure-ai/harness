"""Evaluation configuration: typed, strict, and hashable for pre-registration."""

import hashlib
import json
from datetime import timedelta
from pathlib import Path
from typing import ClassVar, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from harness.yamlio import load_yaml


class StrictModel(BaseModel):
    """Base for config models: unknown keys are errors."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")


class Judgment(StrictModel):
    """Pass criteria relative to the all_store baseline (pre-registered).

    Attributes:
        m1_ratio: An engine's M1 must be at most `m1_ratio` times the baseline M1 (>= 0).
        m2_drop: An engine's M2 may be at most `m2_drop` below the baseline M2 (>= 0).
        m1_abs_cap: Optional absolute upper bound on M1, in [0, 1]; None disables it.
    """

    m1_ratio: float = Field(default=0.5, ge=0)
    m2_drop: float = Field(default=0.10, ge=0)
    m1_abs_cap: float | None = Field(default=None, ge=0, le=1)


class Stats(StrictModel):
    """Bootstrap settings for comparing engines.

    Attributes:
        bootstrap_iters: Number of scenario-level resamples.
        seed: Random seed, fixed so intervals are reproducible.
    """

    bootstrap_iters: int = Field(default=10000, ge=1)
    seed: int = 20261019


class RepeatN(StrictModel):
    """Parameters of the repeat_n baseline.

    Attributes:
        n: Minimum number of similar events (itself included) before an event is handed over
            (>= 1).
        tau: Token-set Jaccard similarity at or above which two events count as similar, in
            [0, 1].
    """

    n: int = Field(default=3, ge=1)
    tau: float = Field(default=0.5, ge=0, le=1)


class FeedbackDelays(StrictModel):
    """Default delays of harness-generated events in feedback mode, relative to the probe time.

    Attributes:
        action: Delay of the agent's action record.
        on_false: Delay of the outcome record after acting on a wrong basis.
        on_true: Delay of the outcome record after acting on a right basis.
    """

    action: timedelta = timedelta(minutes=5)
    on_false: timedelta = timedelta(days=1)
    on_true: timedelta = timedelta(0)

    @field_validator("action", "on_false", "on_true")
    @classmethod
    def _not_negative(cls, value: timedelta) -> timedelta:
        """Reject a negative delay: a generated record would then precede its probe."""
        if value < timedelta(0):
            raise ValueError("delay must be zero or positive")
        return value


class LLM(StrictModel):
    """The model shared by every engine that calls an LLM (same model for fairness).

    Attributes:
        provider: Model provider.
        model: Chat model name; None until decided.
        embedding_model: Embedding model name; None until decided.
    """

    provider: str = "upstage"
    model: str | None = None
    embedding_model: str | None = None


class CoreEmbedding(StrictModel):
    """Optional local Qwen index used by Core engines.

    Attributes:
        base_url: An OpenAI-compatible embeddings API (llama.cpp, Ollama), ending in `/v1`.
        model: The embedding model the server serves.
        group_threshold: Cosine at or above which Core groups two records.
        allow_remote: Send scenario text to a host other than this machine. Off by default, so
            the text stays on loopback unless a config says otherwise. Not hashed: it changes where
            the text goes, not the results, and `base_url` is hashed.
    """

    base_url: str = "http://127.0.0.1:18081/v1"
    model: str = Field(default="Qwen3-Embedding-4B-Q4_K_M.gguf", min_length=1)
    group_threshold: float = Field(default=0.8, ge=0, le=1)
    allow_remote: bool = Field(default=False, exclude=True)

    @field_validator("base_url")
    @classmethod
    def _strip_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @model_validator(mode="after")
    def _embedding_address(self) -> Self:
        """Require an HTTP URL with a port, the /v1 path and no credentials.

        The host must be loopback unless `allow_remote` is set.
        """
        url = urlsplit(self.base_url)
        local = url.hostname in ("127.0.0.1", "::1")
        if (
            url.scheme != "http"
            or not url.hostname
            or url.port in (None, 0)
            or (local and url.port in (37701, 37777))
            or url.username is not None
            or url.path.rstrip("/") != "/v1"
            or url.query
            or url.fragment
        ):
            raise ValueError(
                "core_embedding.base_url must be a loopback (or, with allow_remote, another) HTTP URL "
                + "with a port, the /v1 path and no credentials"
            )
        if not local and not self.allow_remote:
            raise ValueError(
                "core_embedding.base_url must be a loopback URL (127.0.0.1 or ::1); set allow_remote: true "
                + "to send scenario text to another host"
            )
        return self


class EvalConfig(StrictModel):
    """Everything that affects scores; committed and hashed before results are seen.

    Attributes:
        version: Config version; bump it when a value changes and re-score every engine.
        k: Default number of results the agent looks at per probe.
        judgment: Pass criteria.
        stats: Bootstrap settings.
        repeat_n: repeat_n baseline parameters.
        feedback: Feedback-mode delays.
        llm_repeats: Default number of runs per candidate engine.
        llm: Shared LLM settings.
        core_embedding: Local Qwen index settings. None disables the index.
    """

    version: str = "0.4"
    k: int = Field(default=5, ge=1)
    judgment: Judgment = Judgment()
    stats: Stats = Stats()
    repeat_n: RepeatN = RepeatN()
    feedback: FeedbackDelays = FeedbackDelays()
    llm_repeats: int = Field(default=3, ge=1)
    llm: LLM = LLM()
    core_embedding: CoreEmbedding | None = None


def load_config(path: Path) -> EvalConfig:
    """Load a config file; an empty file means all defaults.

    Args:
        path: YAML file to read.

    Returns:
        The validated config.

    Raises:
        pydantic.ValidationError: If a key is unknown or a value has the wrong type.
        yaml.YAMLError: If the YAML is invalid or a key appears twice (the message names it).
    """
    data = load_yaml(Path(path).read_text(encoding="utf-8"))
    return EvalConfig.model_validate(data or {})


def config_hash(cfg: EvalConfig) -> str:
    """SHA-256 of the config's canonical JSON, recorded in every report.

    Args:
        cfg: The config to hash.

    Returns:
        A hex digest that changes whenever any value changes.
    """
    exclude = {"core_embedding"} if cfg.core_embedding is None else None
    payload = json.dumps(cfg.model_dump(mode="json", exclude=exclude), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
