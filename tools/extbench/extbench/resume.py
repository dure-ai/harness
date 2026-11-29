"""What a `--resume` keeps from an earlier run's answers.jsonl, and what it leaves to run again.

Kept apart from the runners so it can be tested without their dependencies (nltk for LoCoMo).
"""

import json
from collections import Counter
from pathlib import Path

LocomoKey = tuple[str, str, int]  # (arm, conversation, question index)


def read_rows(path: str | Path) -> list[dict]:
    """The rows of an answers.jsonl, skipping lines that do not parse.

    A run stopped mid-write leaves a truncated last line; dropping it only means that question
    is asked again.
    """
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
    return rows


def locomo_questions(conv: dict, categories: set[int], per_category: int | None) -> list[tuple[int, dict]]:
    """The questions of a conversation a run asks, with their index: the first `per_category` per category."""
    taken: Counter = Counter()
    chosen = []
    for i, qa in enumerate(conv["qa"]):
        cat = qa["category"]
        if cat not in categories or "answer" not in qa:
            continue
        taken[cat] += 1
        if per_category and taken[cat] > per_category:
            continue
        chosen.append((i, qa))
    return chosen


def locomo_prior(path: str | None) -> dict[LocomoKey, dict]:
    """Rows of an earlier LoCoMo run, by (arm, conversation, question index); later rows win."""
    if not path:
        return {}
    out = {}
    for r in read_rows(path):
        try:
            out[(r["arm"], r["conversation"], int(r["q"]))] = r
        except (KeyError, TypeError, ValueError):
            continue
    return out


def locomo_split(arm: str, conversation: str, questions: list[tuple[int, dict]],
                 prior: dict[LocomoKey, dict]) -> tuple[list[dict], list[tuple[int, dict]]]:
    """The prior rows kept for these questions, and the questions that still have to be asked.

    A question has a row only once it was answered, so one whose recall failed is asked again.
    Prior rows of questions this run does not ask (other categories) are not kept.
    """
    kept, missing = [], []
    for i, qa in questions:
        row = prior.get((arm, conversation, i))
        if row is None:
            missing.append((i, qa))
        else:
            kept.append(row)
    return kept, missing
