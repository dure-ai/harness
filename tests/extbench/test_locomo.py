import importlib
import json
import sys
import types
from pathlib import Path
from types import ModuleType

import pytest
from extbench import memory, resume

DATE = "1:56 pm on 8 May, 2023"


def conversation(sample_id: str = "conv-1") -> dict:
    turns = [{"speaker": "Ann", "dia_id": "D1:1", "text": "I adopted a cat named Miso"},
             {"speaker": "Bo", "dia_id": "D1:2", "text": "Lovely name"}]
    qa = [{"question": "What is the cat's name?", "answer": "Miso", "category": 4, "evidence": ["D1:1"]},
          {"question": "Who adopted a cat?", "answer": "Ann", "category": 4, "evidence": ["D1:1"]},
          {"question": "When did Ann adopt?", "answer": "May 2023", "category": 2, "evidence": ["D1:1"]},
          {"question": "Adversarial", "category": 5, "adversarial_answer": "x"}]
    return {"sample_id": sample_id, "qa": qa,
            "conversation": {"speaker_a": "Ann", "speaker_b": "Bo", "session_1": turns, "session_1_date_time": DATE}}


def row(arm: str, conv: str, q: int, f1: float = 1.0) -> dict:
    return {"arm": arm, "conversation": conv, "q": q, "category": 4, "f1": f1, "evidence_recall": None,
            "prompt_chars": 10}


class FakeModel:
    """A reader that answers 'Miso' to every prompt and counts what it was asked."""

    def __init__(self) -> None:
        self.calls = self.hits = 0
        self.usage = {"input": 0, "output": 0, "seconds": 0.0}
        self.prompts: list[str] = []

    def describe(self) -> dict:
        return {"backend": "fake"}

    def ask_many(self, prompts: list[str]) -> list[str]:
        self.calls += len(prompts)
        self.prompts.extend(prompts)
        return ["Miso" for _ in prompts]


@pytest.fixture
def locomo(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The LoCoMo runner; nltk comes in through run.sh only, so a stemmer that keeps words stands in for it."""
    try:
        importlib.import_module("nltk.stem")
    except ImportError:
        stem = types.ModuleType("nltk.stem")
        stem.PorterStemmer = type("PorterStemmer", (), {"stem": lambda self, w: w})  # pyright: ignore[reportAttributeAccessIssue]
        monkeypatch.setitem(sys.modules, "nltk", types.ModuleType("nltk"))
        monkeypatch.setitem(sys.modules, "nltk.stem", stem)
        monkeypatch.delitem(sys.modules, "extbench.locomo", raising=False)
    return importlib.import_module("extbench.locomo")


@pytest.fixture
def model(locomo: ModuleType, monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(locomo.llm, "make", lambda *a, **kw: fake)
    return fake


def run(locomo: ModuleType, tmp_path: Path, *extra: str) -> dict:
    data = tmp_path / "locomo.json"
    _ = data.write_text(json.dumps([conversation()]))
    out = locomo.main(["--data", str(data), "--root", str(tmp_path / "bench"), "--model", "openai:reader",
                       "--arm", "full", "--name", "r", *extra])
    return json.loads((out / "summary.json").read_text())


def test_questions_are_the_selected_categories_with_an_answer_capped_per_category() -> None:
    # Arrange
    conv = conversation()

    # Act
    chosen = resume.locomo_questions(conv, {2, 4, 5}, per_category=1)

    # Assert
    assert [i for i, _ in chosen] == [0, 2]


def test_split_keeps_answered_questions_and_leaves_the_others_to_ask() -> None:
    # Arrange
    questions = resume.locomo_questions(conversation(), {2, 4}, None)
    prior = {("full", "conv-1", 0): row("full", "conv-1", 0), ("full", "conv-1", 3): row("full", "conv-1", 3),
             ("none", "conv-1", 1): row("none", "conv-1", 1)}

    # Act
    kept, missing = resume.locomo_split("full", "conv-1", questions, prior)

    # Assert
    assert [r["q"] for r in kept] == [0]
    assert [i for i, _ in missing] == [1, 2]


def test_prior_rows_skip_malformed_lines_and_later_rows_win(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "answers.jsonl"
    lines = [json.dumps(row("full", "conv-1", 0, f1=0.1)), '{"arm": "full", "conv', "[1, 2]",
             json.dumps({"arm": "full"}), json.dumps(row("full", "conv-1", 0, f1=0.9))]
    _ = path.write_text("\n".join(lines) + "\n")

    # Act
    prior = resume.locomo_prior(str(path))

    # Assert
    assert list(prior) == [("full", "conv-1", 0)]
    assert prior[("full", "conv-1", 0)]["f1"] == 0.9


def test_resume_asks_only_the_questions_an_earlier_run_did_not_answer(
    locomo: ModuleType, model: FakeModel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange: the first run's recall fails on question 1
    real_recall = memory.FullContext.recall

    def recall(self: memory.FullContext, query: str, k: int) -> list[str]:
        if query == "Who adopted a cat?":
            raise RuntimeError("timeout")
        return real_recall(self, query, k)

    monkeypatch.setattr(memory.FullContext, "recall", recall)
    first = run(locomo, tmp_path)
    earlier = tmp_path / "earlier.jsonl"
    _ = earlier.write_text((tmp_path / "bench" / "runs" / "r" / "answers.jsonl").read_text())
    monkeypatch.setattr(memory.FullContext, "recall", real_recall)
    asked_before = model.calls

    # Act
    second = run(locomo, tmp_path, "--resume", str(earlier))

    # Assert
    assert first["arms"]["full"]["n"] == 2
    assert [f[:2] for f in first["failed"]] == [["full", "conv-1"]]
    assert model.calls - asked_before == 1
    assert second["kept"] == [["full", "conv-1", 0], ["full", "conv-1", 2]]
    assert second["failed"] == []
    assert second["arms"]["full"]["n"] == 3
    answers = (tmp_path / "bench" / "runs" / "r" / "answers.jsonl").read_text().splitlines()
    assert sorted(json.loads(line)["q"] for line in answers) == [0, 1, 2]


def test_resume_of_a_finished_conversation_asks_nothing(
    locomo: ModuleType, model: FakeModel, tmp_path: Path
) -> None:
    # Arrange
    _ = run(locomo, tmp_path)
    earlier = tmp_path / "earlier.jsonl"
    _ = earlier.write_text((tmp_path / "bench" / "runs" / "r" / "answers.jsonl").read_text() + '{"arm": "fu')
    asked_before = model.calls

    # Act
    summary = run(locomo, tmp_path, "--resume", str(earlier))

    # Assert
    assert model.calls == asked_before
    assert summary["arms"]["full"]["n"] == 3


def test_resume_from_the_runs_own_answers_keeps_them(
    locomo: ModuleType, model: FakeModel, tmp_path: Path
) -> None:
    # Arrange: rerunning with the same --name and resuming from that run's own answers file
    _ = run(locomo, tmp_path)
    own = tmp_path / "bench" / "runs" / "r" / "answers.jsonl"
    asked_before = model.calls

    # Act
    summary = run(locomo, tmp_path, "--resume", str(own))

    # Assert
    assert model.calls == asked_before
    assert summary["kept"] == [["full", "conv-1", 0], ["full", "conv-1", 1], ["full", "conv-1", 2]]
    assert sorted(json.loads(line)["q"] for line in own.read_text().splitlines()) == [0, 1, 2]
