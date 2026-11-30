from pathlib import Path
from typing import cast

from experiments.llm_consumer.freeze_lists import freeze, render
from harness.config import EvalConfig
from harness.replay import blind_key
from harness.scenario.load import load_set

BASELINES = {"all_store": "all_store", "repeat_n": "repeat_n"}


def _examples():
    return load_set([Path("scenarios/examples")], include_drafts=True).scenarios


def test_keeps_block_probes_of_read_only_scenarios_only():
    scenarios = _examples()
    read_only = {s.id for s in scenarios if s.mode == "read_only"}
    lists = freeze(scenarios, EvalConfig(), BASELINES)
    assert lists
    assert {item["scenario_id"] for item in lists} <= read_only
    blocks = {(s.id, p.id) for s in scenarios if s.id in read_only for p in s.probes if p.kind == "block"}
    for engine in BASELINES:
        assert {(i["scenario_id"], i["probe_id"]) for i in lists if i["engine"] == engine} == blocks


def test_labels_match_the_rule_based_choice():
    for item in freeze(_examples(), EvalConfig(), BASELINES):
        labels = item["labels"]
        assert isinstance(labels, dict)
        classes = cast(list[str], labels["classes"])
        choice = cast(int | None, labels["rule_choice"])
        assert isinstance(item["results"], list)
        assert len(classes) == len(item["results"])
        assert labels["rule_fp"] == (choice is not None and classes[choice] == "S")


def test_bytes_do_not_depend_on_the_blind_key():
    scenarios, cfg = _examples(), EvalConfig()
    a = render({}, freeze(scenarios, cfg, BASELINES, blind_key(1)))
    b = render({}, freeze(scenarios, cfg, BASELINES, blind_key(2)))
    assert a == b
