# Contributing

한국어: [CONTRIBUTING.ko.md](CONTRIBUTING.ko.md). This English file is the source of truth; a PR that changes one changes the other.

## Workflow

1. **Start from an issue.** Pick one or open one with the bug, feature, task or discussion form. A follow-up that comes out of a review is a task.
2. **Branch from `main`.** Name the branch `type/short-name`, for example `fix/engine-start-failure`.
   If your branch is stacked on another branch that is not merged yet, move it after that one is squash-merged: `git rebase --onto origin/main <base-branch> <your-branch>`. The squash commit on `main` replaces the base branch's commits, so changing the PR base alone leaves them in your PR.
3. **Open a pull request** and fill in the template. Link the issue with `Fixes #123`, or `Part of #123` when the PR does not finish it. Dependabot's PRs are exempt.
4. **Merge by squash** once CI passes and a reviewer approves. The branch is deleted automatically.

## Issues

Every issue has a type, labels, a priority and an effort, and a design reference when it is based on a design document. Whoever opens an issue proposes them in the issue or in a comment, with a one-line reason for the priority, and a maintainer sets them when triaging. An issue that nobody has assessed stays empty until triage; there are no default levels. When the situation changes, for example a blocker lands or a bug turns out to change scores, change the field and say why in a comment.

### Type

The kind of issue is its GitHub issue type, not a label or a title prefix. Each issue form sets it.

- **Bug**: the harness errors out or gives a wrong result.
- **Feature**: a new capability, or an improvement that people running the harness or reading its reports can see.
- **Task**: any other work, such as a refactor, tests, docs or CI, or a follow-up from a review.
- **Discussion**: a question for the team to discuss and decide, such as a design choice or a proposal. Close it when the outcome is recorded in a comment and, for a design question, in the design document.

Planned work from a design document uses the task form, and a maintainer sets its type to Feature when triaging if it adds a capability.

The forms set the type only for issues opened on the web. From the command line, pass it to `gh issue create --type Task` (GitHub CLI 2.94 or later), or set it afterwards with `gh issue edit <number> --type Task`. Through the API, send `type`, as in `gh api repos/dure-ai/harness/issues -f title=... -f body=... -f type=Task`. Only people with push access can set the type; for anyone else GitHub drops it silently, and a maintainer sets it when triaging.

### Labels

Labels say what an issue is about. Give an issue every area label it touches. A file name without a directory is a module in `src/harness/`.

- `area: scenarios`: `scenarios/`, `schemas/`, `src/harness/scenario/` and `yamlio.py`, the scenario sets, their manifests and schemas, and the code that loads and checks them.
- `area: replay`: `contract.py`, `replay.py`, `agent.py` and `seeds.py`, the engine contract, the replay of a scenario against an engine, the rule-based agent and the blind seeds.
- `area: scoring`: `scoring.py`, `metrics.py`, `stats.py`, `selection.py`, `selfcheck.py`, `world.py`, `text.py` and `report.py`, the ground truth, scores, metrics and statistics, the judgment against the baselines, the self-check and the run report.
- `area: engines`: `core_bridge.py`, `core_embedding.py`, `engines.py`, `src/harness/baselines/`, `src/harness/oss/` and `engines/docker/`, the core bridge, the baselines, the open-source adapters and their containers.
- `area: benchmarks`: `tools/extbench/`, `extbench_run.py`, `extbench_summary.py`, `src/harness/bench/` and `src/harness/stress/`, the external benchmarks (LoCoMo, LongMemEval), bench runs and stress variants.
- `area: experiments`: `experiments/`.
- `area: cli`: `cli.py`, and `config.py` with the settings under `config/`. A change to a value in `config/eval-v0.1.yaml` changes scores, so it also takes `area: scoring`.
- `area: tests`: test helpers and fixtures. A test that comes with a code change takes that code's area.
- `area: ci`: the workflows and the build setup (`pyproject.toml`, `uv.lock`).
- `area: docs`: the README, `docs/`, the guides in the repository root, and the issue and PR templates.

State labels go on top of the areas. `needs decision` marks a Task, Bug or Feature that cannot start until a question is answered; take it off once it is answered. A question that is itself the work is a Discussion issue instead. `good first issue`, `help wanted`, `duplicate`, `invalid` and `wontfix` mean what they usually mean on GitHub.

### Priority

Priority is how important an issue is: Urgent, High, Medium or Low. It is not about timing: what an issue waits for goes in the issue body.

- **Urgent**: something is wrong now on `main`: CI on `main` is red, there is a security problem (a leaked API key or model credential), or hidden answers or scenario data leak to the engines under test in runs on `main`. Drop other work and fix it before the next merge.
- **High**: a score or report can be wrong or misleading (for example, a family can be solved without the signal it claims to test, or there is a path by which hidden facts could reach an engine); code is copied between this repository and the scenario repository and must stay in step, such as `src/harness/stress/groups.py` or the scenario model, and a wrong copy would change scores; or the issue blocks the next one on the critical path. Pick it up as soon as what it waits for has landed.
- **Medium**: no score or report is wrong today, but leaving it costs more later: it is cheapest to do now, copies have already drifted in tests or docs, or someone running the harness can be misled by its output or the docs. Schedule it with related work.
- **Low**: readability, or duplication with no risk of drift today. Do it when you are already changing that code.

### Effort

Effort is how much work an issue is: High, Medium or Low. It says nothing about importance or timing.

- **Low**: one small PR, about a day or less.
- **Medium**: one PR of normal size, up to a few days.
- **High**: more than one PR, or more than a week. Make it a parent issue with sub-issues, and give each sub-issue its own effort.

### Design ref

Design ref is the design document and section the issue is based on. For the harness design, [docs/specs/2026-10-19-memory-eval-harness-design.md](docs/specs/2026-10-19-memory-eval-harness-design.md), write `harness design <section>`, for example `harness design 5.3`. For a section of another spec in `docs/specs/`, name that spec instead, as in `oss-adapters design 5.2`. Separate several sections with commas. An issue that is not based on a design, such as CI, tooling or a review follow-up with no design section, leaves it empty. Only organization members can see the field, so the issue body still names the design section. When a revision of the design moves the section, update the field.

### Sub-issues

When one change is too big for one reviewable PR, split it with GitHub sub-issues.

- **Parent issue**: states the whole goal and the "Done when" for the whole. If the split is only to keep each PR small, say so here, so reviewers know the pieces are one change.
- **Sub-issues**: one per PR-sized piece, each with its own "Done when". Add them with GitHub's sub-issue feature, not only a `Part of #123` line, so the parent shows progress.
- **Pull requests** link their sub-issue with `Fixes #123`. No PR closes the parent; close it when its sub-issues are done.
- **Order**: when a piece has to wait for another, say so in its sub-issue and mark it as blocked by that issue.
- **Priority**: each sub-issue gets its own level. The parent takes the highest level among its open sub-issues.

## Pull requests

We squash-merge, so each PR becomes one commit on `main`: the PR title is the commit subject and the PR description is the commit body.

- **Title**: `type(scope): description`, for example `fix(bridge): close the session on error`. The scope is optional. CI checks the format.
- **Types**: `feat`, `fix`, `docs`, `data`, `test`, `refactor`, `perf`, `ci`, `build`, `chore`, `revert`. Use `data` for changes to scenario sets.
- **Description**: write it for someone reading `git log` a year from now. Say what changes and why, and how you tested it. Put questions for the reviewer, screenshots and other discussion in PR comments, not in the description.
- **One PR, one change.** Leave unrelated cleanup for another PR.
- Write titles, descriptions and commit messages in English.

## Development

Python 3.12 or later and [uv](https://docs.astral.sh/uv/). The [README](README.md) covers setup and the commands in detail.

```bash
uv sync --extra core            # install, including the cortex-mem engine
uv run ruff check src tests     # lint
uv run basedpyright src         # type check
uv run pytest -q -W error       # tests, warnings as errors
```

CI runs these four on every PR. Run them before you push. The ruff rules are in `pyproject.toml`: docstrings, pyflakes, import order, bugbear, pyupgrade and simplifications; `uv run ruff check --fix src tests` fixes most findings. The code is not run through `ruff format`. basedpyright fails on any warning that is not in `.basedpyright/baseline.json`. When you fix a warning, the next run drops it from that file; commit the change. Accept a new warning on purpose with a targeted `# pyright: ignore[rule]` on its line, not a new baseline entry.

If you change scenarios, also run `uv run harness scenario check <path>`. Scenarios are generated, reviewed and approved in the scenario repository (`scenarios review set <id> approved --reviewer <name>`), never by editing `review.status` by hand; the harness checks the approval hash that command records. The scenario repository is private, so if you change an approved file under `scenarios/dev`, a maintainer re-approves the change there; until then the harness refuses the edited file. Run outputs under `runs/` are not committed.

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) describes the structure and the rules the harness must keep, such as no randomness and no LLM on the scoring path.

## Use of AI

AI tools are welcome here, including agents that open issues and pull requests and write their descriptions.

- **You are responsible for what you submit.** Read the whole diff before you ask for review, be able to explain every change in it, and answer review comments yourself.
- **Disclose it in the PR.** Check "AI assistance was used to create this PR" in the template and name the tool. Because the PR description becomes the commit body, this is also the record in git history.
- **Do not credit a model in commits.** No `Co-Authored-By` or similar trailer for an AI tool. The repository's `.claude/settings.json` turns this off for Claude Code; if you use another tool, turn it off there.

Instructions for coding agents are in [AGENTS.md](AGENTS.md).
