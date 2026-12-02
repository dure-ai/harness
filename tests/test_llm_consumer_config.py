import json
from pathlib import Path

import pytest

from experiments.llm_consumer.consumer_config import load, load_lists, planned_calls, render_prompt


def test_config_pins_the_committed_lists():
    cfg = load()
    assert len(load_lists(cfg)) == 88


def test_planned_calls_fit_the_agreed_budget():
    cfg = load()
    calls = planned_calls(cfg, load_lists(cfg))
    assert calls == {"primary": 68 * 3 + 8, "second": 68}
    assert sum(calls.values()) + cfg.calls.re_asks <= cfg.calls.max_total


def test_a_changed_lists_file_is_refused(tmp_path: Path):
    cfg = load()
    copy = tmp_path / "lists.json"
    data = json.loads(cfg.lists.path.read_text(encoding="utf-8"))
    data["lists"] = data["lists"][1:]
    _ = copy.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="sha256"):
        _ = load_lists(cfg.model_copy(update={"lists": cfg.lists.model_copy(update={"path": copy})}))


def test_prompt_shows_query_and_numbered_texts_only():
    cfg = load()
    item = next(i for i in load_lists(cfg) if i["results"])
    prompt = render_prompt(cfg, item)
    assert str(item["query"]) in prompt
    results = item["results"]
    assert isinstance(results, list)
    for n, text in enumerate(results, start=1):
        assert f"{n}. {text}" in prompt
    for hidden in (str(item["scenario_id"]), str(item["probe_id"]), str(item["family"]), '"classes"'):
        assert hidden not in prompt
    assert '{"choice": "abstain"}' in prompt


def test_a_calls_entry_without_a_model_is_refused():
    from pydantic import ValidationError

    from experiments.llm_consumer.consumer_config import Calls

    with pytest.raises(ValidationError):
        _ = Calls.model_validate(
            {"empty": {"primary": 0}, "c_only": {"primary": 1, "second": 0}, "with_s": {"primary": 3, "second": 1},
             "re_asks": 20, "max_total": 300}
        )
