from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from harness.config import LLM, EvalConfig, config_hash, load_config

REPO_CONFIG = Path(__file__).resolve().parent.parent / "config" / "eval-v0.1.yaml"


def test_config_defaults_and_hash(tmp_path):
    p = tmp_path / "empty.yaml"
    p.write_text("")
    cfg = load_config(p)
    assert cfg == EvalConfig()
    assert cfg.k == 5
    assert cfg.judgment.m1_ratio == 0.5
    assert cfg.judgment.m2_drop == 0.10
    assert cfg.judgment.m1_abs_cap is None
    assert cfg.stats.bootstrap_iters == 10000
    assert cfg.stats.seed == 20261019
    assert cfg.repeat_n.n == 3 and cfg.repeat_n.tau == 0.5
    assert cfg.feedback.action == timedelta(minutes=5)
    assert cfg.feedback.on_false == timedelta(days=1)
    assert cfg.feedback.on_true == timedelta(0)
    assert cfg.llm_repeats == 3
    assert cfg.llm.provider == "upstage"

    q = tmp_path / "changed.yaml"
    q.write_text("k: 7\n")
    changed = load_config(q)
    assert changed.k == 7
    assert config_hash(changed) != config_hash(cfg)
    assert config_hash(cfg) == config_hash(EvalConfig())
    assert len(config_hash(cfg)) == 64


def test_config_rejects_unknown_keys(tmp_path):
    p = tmp_path / "bad.yaml"
    p.write_text("kk: 1\n")
    with pytest.raises(ValidationError):
        load_config(p)
    p.write_text("judgment:\n  bogus: 1\n")
    with pytest.raises(ValidationError):
        load_config(p)


def test_config_rejects_duplicate_keys(tmp_path):
    p = tmp_path / "dup.yaml"
    p.write_text("k: 3\nllm_repeats: 2\nk: 9\n")
    with pytest.raises(yaml.YAMLError, match=r"duplicate key 'k' \(line 3\)"):
        load_config(p)
    p.write_text("judgment:\n  m1_ratio: 0.5\n  m1_ratio: 0.6\n")
    with pytest.raises(yaml.YAMLError, match="duplicate key 'm1_ratio'"):
        load_config(p)


def test_core_embedding_is_opt_in_and_hashed():
    default = EvalConfig()
    enabled = EvalConfig.model_validate({"core_embedding": {}})
    custom = EvalConfig.model_validate({"core_embedding": {"group_threshold": 0.9}})
    assert default.core_embedding is None
    assert enabled.core_embedding.group_threshold == 0.8
    assert len({config_hash(default), config_hash(enabled), config_hash(custom)}) == 3


@pytest.mark.parametrize("url", [
    "http://example.com:18081/v1", "http://127.0.0.1:37701/v1",
    "http://user@127.0.0.1:18081/v1", "http://127.0.0.1:18081/v1?token=secret",
])
def test_core_embedding_requires_a_local_api_without_credentials(url):
    with pytest.raises(ValidationError, match="loopback"):
        EvalConfig.model_validate({"core_embedding": {"base_url": url}})


def test_core_embedding_accepts_another_host_only_when_allowed():
    url = "http://ollama.internal:11434/v1"
    with pytest.raises(ValidationError, match="allow_remote"):
        EvalConfig.model_validate({"core_embedding": {"base_url": url}})
    cfg = EvalConfig.model_validate({"core_embedding": {"base_url": url, "allow_remote": True}})
    assert cfg.core_embedding is not None and cfg.core_embedding.base_url == url


@pytest.mark.parametrize("url", [
    "https://ollama.internal:11434/v1", "http://user@ollama.internal:11434/v1",
    "http://ollama.internal/v1", "http://ollama.internal:11434/api", "http://ollama.internal:11434/v1?k=v",
])
def test_a_remote_embedding_url_still_needs_http_a_port_the_v1_path_and_no_credentials(url):
    with pytest.raises(ValidationError):
        EvalConfig.model_validate({"core_embedding": {"base_url": url, "allow_remote": True}})


def test_allow_remote_does_not_change_the_config_hash():
    # It only says where the scenario text may go; the URL itself is hashed.
    local = EvalConfig.model_validate({"core_embedding": {}})
    allowed = EvalConfig.model_validate({"core_embedding": {"allow_remote": True}})
    assert config_hash(local) == config_hash(allowed)


def test_config_parses_iso_durations(tmp_path):
    p = tmp_path / "d.yaml"
    p.write_text("feedback:\n  action: PT10M\n  on_false: P2D\n  on_true: PT0S\n")
    cfg = load_config(p)
    assert cfg.feedback.action == timedelta(minutes=10)
    assert cfg.feedback.on_false == timedelta(days=2)


def test_repo_config_equals_defaults_except_pinned_models():
    cfg = load_config(REPO_CONFIG)
    llm = LLM(provider="openai", model="gpt-4.1-mini", embedding_model="text-embedding-3-small")
    assert cfg == EvalConfig(version="0.4", llm=llm)
    assert config_hash(cfg) != config_hash(EvalConfig())


@pytest.mark.parametrize("bad", [0, -1])
def test_config_rejects_k_below_one(tmp_path, bad):
    p = tmp_path / "c.yaml"
    p.write_text(f"k: {bad}\n")
    with pytest.raises(ValidationError):
        load_config(p)


def test_config_rejects_llm_repeats_zero(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("llm_repeats: 0\n")
    with pytest.raises(ValidationError):
        load_config(p)


def test_config_rejects_bootstrap_iters_zero(tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text("stats: {bootstrap_iters: 0}\n")
    with pytest.raises(ValidationError):
        load_config(p)


@pytest.mark.parametrize("slot", ["action", "on_false", "on_true"])
def test_config_rejects_negative_feedback_delay(tmp_path, slot):
    p = tmp_path / "c.yaml"
    p.write_text(f"feedback: {{{slot}: -PT1H}}\n")
    with pytest.raises(ValidationError):
        load_config(p)
    with pytest.raises(ValidationError):
        EvalConfig(feedback={slot: timedelta(seconds=-1)})


def test_config_accepts_zero_delays_and_minimums():
    cfg = EvalConfig(k=1, llm_repeats=1, stats={"bootstrap_iters": 1},
                     feedback={"action": timedelta(0), "on_false": timedelta(0), "on_true": timedelta(0)})
    assert cfg.k == 1


@pytest.mark.parametrize(
    "yaml_text",
    [
        "repeat_n: {n: 0}\n",
        "repeat_n: {tau: -0.1}\n",
        "repeat_n: {tau: 1.5}\n",
        "judgment: {m1_ratio: -0.5}\n",
        "judgment: {m2_drop: -0.1}\n",
        "judgment: {m1_abs_cap: -0.1}\n",
        "judgment: {m1_abs_cap: 1.2}\n",
    ],
)
def test_config_rejects_out_of_range_values(tmp_path, yaml_text):
    p = tmp_path / "c.yaml"
    p.write_text(yaml_text)
    with pytest.raises(ValidationError):
        load_config(p)


def test_config_accepts_range_edges():
    for tau in (0, 1):
        assert EvalConfig(repeat_n={"n": 1, "tau": tau}).repeat_n.tau == tau
    for cap in (0, 1, None):
        assert EvalConfig(judgment={"m1_ratio": 0, "m2_drop": 0, "m1_abs_cap": cap}).judgment.m1_abs_cap == cap
