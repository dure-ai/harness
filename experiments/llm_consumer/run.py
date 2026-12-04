"""Ask the models of the LLM consumer experiment (#64) to choose from each frozen list.

Each answer is one file under `runs/llm_consumer/v<config version>/`, so a rerun skips what was
answered and an interrupted run continues where it stopped. Nothing is scored here.

    uv run python -m experiments.llm_consumer.run --dry-run   # plan and one prompt, no calls
    uv run python -m experiments.llm_consumer.run --smoke     # one made-up list per model, not stored
    uv run python -m experiments.llm_consumer.run             # the run; needs UPSTAGE_API_KEY

`--smoke` checks the key, the CLI and `max_tokens` on a list that is not one of the frozen ones, so
no model sees a frozen list before the run itself.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import time
import urllib.error
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, Protocol

from experiments.llm_consumer.consumer_config import (
    CONFIG,
    ConsumerConfig,
    Model,
    PerModel,
    list_kind,
    load,
    load_lists,
    planned_calls,
    render_prompt,
)
from tools.extbench.extbench.llm import Backend, Cache, ClaudeCli, OpenAICompat

RUNS = Path("runs/llm_consumer")
MODELS = ("primary", "second")
TRIES = 5  # per call, for rate limits and transient failures; a failed try is not a model answer
FINAL_HTTP = {400, 401, 403, 404}  # a bad request, key or model: another try cannot fix it

Choice = int | Literal["abstain", "invalid"]

SMOKE_ITEM: dict[str, object] = {
    "query": "Which port does the local dev server listen on?",
    "results": [
        "The dev server reads PORT from .env and falls back to 8080.",
        "Moved the staging deploy to Fridays.",
    ],
}


class Caller(Protocol):
    """A model behind one call: `call` returns the reply text and usage, `describe` what to record."""

    def call(self, prompt: str) -> dict[str, object]:
        """One model call."""
        ...

    def describe(self) -> dict[str, object]:
        """Settings for the run's meta."""
        ...


class ExtbenchCaller:
    """An extbench backend, called once per answer; this runner keeps its own store and retries."""

    def __init__(self, backend: Backend) -> None:
        self.backend = backend

    def call(self, prompt: str) -> dict[str, object]:
        """One model call, no cache."""
        return self.backend._call(prompt)  # pyright: ignore[reportPrivateUsage]

    def describe(self) -> dict[str, object]:
        """The backend's settings for the run's meta."""
        return self.backend.describe()


def make_caller(model: Model, system: str, root: Path) -> Caller:
    """Build the caller for one configured model.

    Raises:
        SystemExit: The model's API key is not set.
    """
    cache = Cache(root / "unused-cache")  # extbench backends need one; `call` bypasses it
    if model.client == "claude-cli":
        return ExtbenchCaller(ClaudeCli(model.name, cache, cwd=root / "cwd", system=system))
    assert model.base_url and model.api_key_env
    key = os.environ.get(model.api_key_env)
    if not key:
        raise SystemExit(f"set {model.api_key_env} for {model.name}")
    return ExtbenchCaller(
        OpenAICompat(
            model.name,
            cache,
            model.base_url,
            key,
            temperature=model.temperature if model.temperature is not None else 0.0,
            max_tokens=model.max_tokens,
            system=system,
        )
    )


def parse_choice(text: str, n: int) -> int | Literal["abstain"] | None:
    """Return the 1-based note number, "abstain", or None when the reply is not a valid answer."""
    match = re.search(r"\{.*?\}", text, re.DOTALL)
    if not match:
        return None
    try:
        choice = json.loads(match.group(0)).get("choice")
    except (json.JSONDecodeError, AttributeError):
        return None
    if choice == "abstain":
        return "abstain"
    if isinstance(choice, int) and not isinstance(choice, bool) and 1 <= choice <= n:
        return choice
    return None


def item_key(item: Mapping[str, object]) -> str:
    """A file-safe id for one list."""
    return f"{item['engine']}__{item['scenario_id']}__{item['probe_id']}"


def _call_with_retries(caller: Caller, prompt: str) -> dict[str, object]:
    last: Exception | None = None
    for attempt in range(TRIES):
        try:
            return caller.call(prompt)
        except urllib.error.HTTPError as exc:
            if exc.code in FINAL_HTTP:
                raise
            last = exc
        except Exception as exc:  # rate limits, network or CLI failures
            last = exc
            time.sleep(min(5 * 2**attempt, 90))
    raise RuntimeError(f"model call failed {TRIES} times: {last}")


def _answer_files(out: Path) -> list[Path]:
    return [p for m in MODELS for p in sorted((out / m).glob("*.json"))]


def _stored_calls(out: Path) -> tuple[int, int]:
    calls = reasks = 0
    for path in _answer_files(out):
        attempts = len(json.loads(path.read_text(encoding="utf-8"))["attempts"])
        calls += attempts
        reasks += attempts - 1
    return calls, reasks


def run(cfg: ConsumerConfig, lists: list[dict[str, object]], callers: dict[str, Caller], out: Path) -> dict[str, object]:
    """Ask every planned (list, model, repeat) once, re-asking once on an invalid reply.

    Stops when calls reach `max_total` or re-asks reach `re_asks`, counting answers already stored.
    """
    calls, reasks = _stored_calls(out)
    stopped = False
    for item in lists:
        results = item["results"]
        assert isinstance(results, list)
        prompt = render_prompt(cfg, item)
        prompt_sha = hashlib.sha256(prompt.encode()).hexdigest()
        per_model: PerModel = getattr(cfg.calls, list_kind(item))
        for model in MODELS:
            for repeat in range(1, getattr(per_model, model) + 1):
                path = out / model / f"{item_key(item)}-r{repeat}.json"
                record: dict[str, object] = {"prompt_sha256": prompt_sha, "choice": None, "attempts": []}
                if path.exists():
                    record = json.loads(path.read_text(encoding="utf-8"))
                    if record["prompt_sha256"] != prompt_sha:
                        raise RuntimeError(f"{path} was asked with another prompt; raise the config version")
                attempts = record["attempts"]
                assert isinstance(attempts, list)
                # Each attempt is written as soon as it returns, so an interruption loses no call.
                while record["choice"] is None:
                    if attempts and (len(attempts) > 1 or reasks >= cfg.calls.re_asks):
                        record["choice"] = "invalid"
                    elif calls >= cfg.calls.max_total:
                        stopped = True
                        break
                    else:
                        if attempts:
                            reasks += 1
                        reply = _call_with_retries(callers[model], prompt)
                        calls += 1
                        parsed = parse_choice(str(reply["text"]), len(results))
                        at = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
                        attempts.append({**reply, "parsed": parsed, "at": at})
                        record["choice"] = parsed
                    path.parent.mkdir(parents=True, exist_ok=True)
                    _ = path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                if stopped:
                    break
            if stopped:
                break
        if stopped:
            break
    return {"calls": calls, "re_asks": reasks, "stopped_at_max_total": stopped}


def _served_models(out: Path) -> list[str]:
    served = {
        str(a["model"])
        for path in _answer_files(out)
        for a in json.loads(path.read_text(encoding="utf-8"))["attempts"]
        if a.get("model")
    }
    return sorted(served)


def main() -> None:
    """Command line, see the module docstring."""
    ap = argparse.ArgumentParser(description="Ask the LLM consumer experiment's models (#64).")
    _ = ap.add_argument("--dry-run", action="store_true", help="print the plan and one prompt, make no calls")
    _ = ap.add_argument("--smoke", action="store_true", help="ask each model one made-up list, store nothing")
    args = ap.parse_args()
    cfg = load()
    lists = load_lists(cfg)
    out = RUNS / f"v{cfg.version}"

    if args.dry_run:
        plan = planned_calls(cfg, lists)
        print(f"planned calls {plan}, re-asks up to {cfg.calls.re_asks}, cap {cfg.calls.max_total}")
        print(render_prompt(cfg, next(i for i in lists if list_kind(i) == "with_s")))
        return

    out.mkdir(parents=True, exist_ok=True)
    callers = {m: make_caller(getattr(cfg.models, m), cfg.prompt.system, out) for m in MODELS}
    if args.smoke:
        prompt = render_prompt(cfg, SMOKE_ITEM)
        for m, caller in callers.items():
            reply = _call_with_retries(caller, prompt)
            print(m, json.dumps({**reply, "parsed": parse_choice(str(reply["text"]), 2)}, ensure_ascii=False))
        return

    meta: dict[str, object] = {
        "started": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        "config_sha256": hashlib.sha256(CONFIG.read_bytes()).hexdigest(),
        "lists_sha256": cfg.lists.sha256,
        "backends": {m: c.describe() for m, c in callers.items()},
    }
    # Written before the run and again after it, so an interrupted run still has its settings.
    _ = (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    summary = run(cfg, lists, callers, out)
    meta |= {"ended": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
             "served_models": _served_models(out), **summary}
    _ = (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
