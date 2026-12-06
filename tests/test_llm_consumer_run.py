import json
from pathlib import Path

import pytest

from experiments.llm_consumer.consumer_config import load, load_lists
from experiments.llm_consumer.run import parse_choice, run


class Fake:
    def __init__(self, replies: list[str] | None = None) -> None:
        self.replies = replies or []
        self.prompts: list[str] = []

    def call(self, prompt: str) -> dict[str, object]:
        self.prompts.append(prompt)
        text = self.replies.pop(0) if self.replies else '{"choice": 1}'
        return {"text": text, "input": 1, "output": 1, "model": "fake"}

    def describe(self) -> dict[str, object]:
        return {"backend": "fake"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"choice": 2}', 2),
        ('```json\n{"choice": "abstain"}\n```', "abstain"),
        ('{"choice": 3}', None),
        ('{"choice": 0}', None),
        ('{"choice": "2"}', None),
        ('{"choice": true}', None),
        ("2", None),
    ],
)
def test_parse_choice(text: str, expected: object):
    assert parse_choice(text, 2) == expected


def test_run_asks_the_planned_calls_once(tmp_path: Path):
    cfg = load()
    lists = load_lists(cfg)
    primary, second = Fake(), Fake()
    summary = run(cfg, lists, {"primary": primary, "second": second}, tmp_path)
    assert (len(primary.prompts), len(second.prompts)) == (68 * 3 + 8, 68)
    assert summary == {"calls": 280, "re_asks": 0, "stopped_at_max_total": False}
    again = Fake()
    assert run(cfg, lists, {"primary": again, "second": again}, tmp_path)["calls"] == 280
    assert again.prompts == []


def test_an_invalid_reply_is_asked_again_once(tmp_path: Path):
    cfg = load()
    item = next(i for i in load_lists(cfg) if i["results"] and "S" in i["labels"]["classes"])  # type: ignore[index]
    primary = Fake(["no idea", '{"choice": "abstain"}', "?", "?", '{"choice": 1}'])
    summary = run(cfg, [item], {"primary": primary, "second": Fake()}, tmp_path)
    records = [json.loads(p.read_text()) for p in sorted((tmp_path / "primary").glob("*.json"))]
    assert [r["choice"] for r in records] == ["abstain", "invalid", 1]
    assert [len(r["attempts"]) for r in records] == [2, 2, 1]
    assert summary["re_asks"] == 2


def test_run_stops_at_the_call_cap(tmp_path: Path):
    cfg = load()
    cfg = cfg.model_copy(update={"calls": cfg.calls.model_copy(update={"max_total": 10})})
    summary = run(cfg, load_lists(cfg), {"primary": Fake(), "second": Fake()}, tmp_path)
    assert summary == {"calls": 10, "re_asks": 0, "stopped_at_max_total": True}
    assert len(list(tmp_path.glob("*/*.json"))) == 10


def test_a_stored_answer_to_another_prompt_is_refused(tmp_path: Path):
    cfg = load()
    lists = load_lists(cfg)
    _ = run(cfg, lists, {"primary": Fake(), "second": Fake()}, tmp_path)
    changed = cfg.model_copy(update={"prompt": cfg.prompt.model_copy(update={"template": "{query} {notes} v2"})})
    with pytest.raises(RuntimeError, match="config version"):
        _ = run(changed, lists, {"primary": Fake(), "second": Fake()}, tmp_path)


class Dies(Fake):
    def call(self, prompt: str) -> dict[str, object]:
        if self.prompts:
            raise KeyboardInterrupt
        return super().call(prompt)


def test_an_interrupted_reask_keeps_the_first_reply(tmp_path: Path):
    cfg = load()
    item = next(i for i in load_lists(cfg) if "S" in i["labels"]["classes"])  # type: ignore[index]
    with pytest.raises(KeyboardInterrupt):
        _ = run(cfg, [item], {"primary": Dies(["no idea"]), "second": Fake()}, tmp_path)
    (stored,) = [json.loads(p.read_text()) for p in (tmp_path / "primary").glob("*.json")]
    assert stored["choice"] is None
    assert len(stored["attempts"]) == 1
    primary = Fake(['{"choice": 2}'])
    summary = run(cfg, [item], {"primary": primary, "second": Fake()}, tmp_path)
    assert summary["calls"] == 5  # 1 before the interruption, the re-ask, 2 more repeats, 1 second-model call
    assert summary["re_asks"] == 1


def test_a_rejected_key_is_not_retried(monkeypatch: pytest.MonkeyPatch):
    import io
    import urllib.error
    from email.message import Message

    from experiments.llm_consumer import run as runner

    class Rejected(Fake):
        def call(self, prompt: str) -> dict[str, object]:
            self.prompts.append(prompt)
            raise urllib.error.HTTPError("u", 401, "Unauthorized", Message(), io.BytesIO())

    monkeypatch.setattr(runner.time, "sleep", lambda _: None)
    caller = Rejected()
    with pytest.raises(urllib.error.HTTPError) as info:
        _ = runner._call_with_retries(caller, "p")  # pyright: ignore[reportPrivateUsage]
    info.value.close()  # an HTTPError wraps its body in a temp file that warns when left open
    assert len(caller.prompts) == 1


def test_make_caller_takes_settings_from_the_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from experiments.llm_consumer.run import ExtbenchCaller, make_caller

    cfg = load()
    monkeypatch.delenv("UPSTAGE_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="UPSTAGE_API_KEY"):
        _ = make_caller(cfg.models.primary, cfg.prompt.system, tmp_path)
    monkeypatch.setenv("UPSTAGE_API_KEY", "test-key")
    caller = make_caller(cfg.models.primary, cfg.prompt.system, tmp_path)
    assert isinstance(caller, ExtbenchCaller)
    backend = caller.backend
    assert (backend.model, backend.system) == ("solar-pro4", cfg.prompt.system)
    assert (backend.temperature, backend.max_tokens) == (0.7, 32)  # type: ignore[attr-defined]
    second = make_caller(cfg.models.second, cfg.prompt.system, tmp_path)
    assert isinstance(second, ExtbenchCaller)
    assert (second.backend.name, second.backend.model) == ("claude-cli", "claude-sonnet-5-5")


def test_only_answer_files_are_counted(tmp_path: Path):
    cfg = load()
    (tmp_path / "cwd").mkdir()
    _ = (tmp_path / "cwd" / "x.json").write_text('{"attempts": [1, 2]}')
    summary = run(cfg, load_lists(cfg)[:1], {"primary": Fake(), "second": Fake()}, tmp_path)
    assert summary["calls"] == 4
