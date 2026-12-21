# 기여 안내

English: [CONTRIBUTING.md](CONTRIBUTING.md). 영어 문서가 기준입니다. 한쪽을 고치는 PR은 다른 쪽도 같이 고칩니다.

## 작업 흐름

1. **이슈에서 시작합니다.** 기존 이슈를 고르거나 bug, feature, task, discussion 양식으로 새로 엽니다. 리뷰에서 나온 후속 작업은 task입니다.
2. **`main`에서 브랜치를 만듭니다.** 이름은 `type/short-name` 형식입니다. 예: `fix/engine-start-failure`
   아직 머지되지 않은 다른 브랜치 위에 쌓은 브랜치는, 그 브랜치가 스쿼시 머지된 뒤 옮깁니다: `git rebase --onto origin/main <base-branch> <your-branch>`. `main`에는 base 브랜치의 커밋들 대신 스쿼시 커밋 하나가 들어가므로, PR의 base만 바꾸면 그 커밋들이 내 PR에 남습니다.
3. **PR을 열고** 템플릿을 채웁니다. 이슈는 `Fixes #123`으로 연결하고, PR 하나로 이슈가 끝나지 않으면 `Part of #123`을 씁니다. Dependabot이 여는 PR은 예외입니다.
4. CI가 통과하고 리뷰어가 승인하면 **스쿼시로 머지합니다.** 브랜치는 자동으로 삭제됩니다.

## 이슈

모든 이슈에는 타입, 라벨, 우선순위, 작업량이 있고, 설계 문서를 바탕으로 한 이슈에는 설계 참조도 있습니다. 이슈를 연 사람이 이슈 본문이나 코멘트에 제안하고(우선순위에는 한 줄 이유를 붙입니다), 메인테이너가 분류(triage)할 때 설정합니다. 아무도 평가하지 않은 이슈는 분류 전까지 비어 있으며, 기본 등급은 없습니다. 상황이 바뀌면, 예를 들어 막고 있던 작업이 머지되거나 버그가 점수를 바꾼다는 것이 드러나면, 필드를 바꾸고 코멘트에 이유를 적습니다.

### 타입

이슈의 종류는 라벨이나 제목 접두어가 아니라 GitHub 이슈 타입으로 나타냅니다. 이슈 양식마다 타입이 정해져 있습니다.

- **Bug**: 하네스가 오류를 내거나 틀린 결과를 줍니다.
- **Feature**: 새 기능, 또는 하네스를 돌리거나 리포트를 읽는 사람이 알아챌 수 있는 개선입니다.
- **Task**: 그 밖의 작업입니다. 리팩터링, 테스트, 문서, CI, 리뷰에서 나온 후속 작업이 여기에 듭니다.
- **Discussion**: 설계 선택이나 제안처럼 팀이 논의해서 정해야 하는 질문입니다. 결론을 코멘트에 기록하고, 설계 질문이라면 설계 문서에도 기록한 뒤 닫습니다.

설계 문서에서 계획한 작업은 task 양식으로 열고, 새 기능을 더하는 작업이면 메인테이너가 분류할 때 타입을 Feature로 바꿉니다.

양식은 웹에서 연 이슈에만 타입을 정해 줍니다. 명령줄에서는 `gh issue create --type Task`(GitHub CLI 2.94 이상)로 넘기거나, 연 뒤에 `gh issue edit <number> --type Task`로 정합니다. API로는 `gh api repos/dure-ai/harness/issues -f title=... -f body=... -f type=Task`처럼 `type`을 보냅니다. 타입은 push 권한이 있는 사람만 정할 수 있습니다. 다른 사람이 보내면 GitHub가 알리지 않고 버리며, 메인테이너가 분류할 때 정합니다.

### 라벨

라벨은 이슈가 무엇에 관한 것인지를 나타냅니다. 이슈가 걸치는 영역의 라벨을 모두 붙입니다. 디렉터리 없이 적은 파일 이름은 `src/harness/`의 모듈입니다.

- `area: scenarios`: `scenarios/`, `schemas/`, `src/harness/scenario/`, `yamlio.py`. 시나리오 세트, 그 매니페스트와 스키마, 이들을 읽고 검사하는 코드입니다.
- `area: replay`: `contract.py`, `replay.py`, `agent.py`, `seeds.py`. 엔진 계약, 엔진에 시나리오를 재생하는 부분, 규칙 기반 에이전트, 블라인드 시드입니다.
- `area: scoring`: `scoring.py`, `metrics.py`, `stats.py`, `selection.py`, `selfcheck.py`, `world.py`, `text.py`, `report.py`. 정답(ground truth), 점수, 지표, 통계, 기준선 대비 판정, 자가 검증, 실행 리포트입니다.
- `area: engines`: `core_bridge.py`, `core_embedding.py`, `engines.py`, `src/harness/baselines/`, `src/harness/oss/`, `engines/docker/`. core 브리지, 기준선, 오픈소스 어댑터와 그 컨테이너입니다.
- `area: benchmarks`: `tools/extbench/`, `extbench_run.py`, `extbench_summary.py`, `src/harness/bench/`, `src/harness/stress/`. 외부 벤치마크(LoCoMo, LongMemEval), bench 실행, 스트레스 변형입니다.
- `area: experiments`: `experiments/`입니다.
- `area: cli`: `cli.py`, 그리고 `config.py`와 `config/` 아래 설정입니다. `config/eval-v0.1.yaml`의 값을 바꾸면 점수가 바뀌므로 `area: scoring`도 붙입니다.
- `area: tests`: 테스트 헬퍼와 픽스처입니다. 코드 변경에 딸린 테스트는 그 코드의 영역을 따릅니다.
- `area: ci`: 워크플로와 빌드 설정(`pyproject.toml`, `uv.lock`)입니다.
- `area: docs`: README, `docs/`, 저장소 루트의 안내 문서, 이슈와 PR 템플릿입니다.

상태 라벨은 영역 라벨에 더해 붙입니다. `needs decision`은 질문에 답이 나오기 전에는 시작할 수 없는 Task, Bug, Feature에 붙이며, 답이 나오면 뗍니다. 질문 자체가 할 일이라면 이 라벨 대신 Discussion 이슈로 엽니다. `good first issue`, `help wanted`, `duplicate`, `invalid`, `wontfix`는 GitHub에서 흔히 쓰는 뜻 그대로입니다.

### 우선순위

우선순위는 이슈가 얼마나 중요한지를 나타내며 값은 Urgent, High, Medium, Low입니다. 시점과는 상관이 없습니다. 이슈가 무엇을 기다리는지는 이슈 본문에 적습니다.

- **Urgent**: 지금 `main`에 문제가 생긴 상태입니다. `main`의 CI가 실패하거나, 보안 문제(유출된 API 키나 모델 자격 증명)가 있거나, 숨겨진 정답이나 시나리오 데이터가 `main`의 실행에서 평가받는 엔진에 새는 경우입니다. 다른 작업을 멈추고 다음 머지 전에 고칩니다.
- **High**: 점수나 리포트가 틀리거나 오해를 부를 수 있는 경우(예를 들어 어떤 계열이 시험한다고 내세운 신호 없이도 풀리거나, 숨겨진 사실이 엔진에 닿을 수 있는 경로가 있는 경우), `src/harness/stress/groups.py`나 시나리오 모델처럼 이 저장소와 시나리오 저장소에 복사되어 서로 어긋나면 안 되는 코드가 있고 잘못된 사본이 점수를 바꾸는 경우, 또는 크리티컬 패스의 다음 이슈를 막고 있는 경우입니다. 기다리던 작업이 머지되는 대로 바로 맡습니다.
- **Medium**: 지금 틀린 점수나 리포트는 없지만 미룰수록 비용이 커지는 경우입니다. 지금 하는 것이 가장 싸거나, 사본이 이미 테스트나 문서에서 어긋났거나, 하네스를 돌리는 사람이 출력이나 문서 때문에 오해할 수 있는 경우입니다. 관련 작업과 함께 일정을 잡습니다.
- **Low**: 가독성 문제나, 지금은 어긋날 위험이 없는 중복입니다. 그 코드를 어차피 고칠 때 함께 합니다.

### 작업량

작업량(Effort)은 이슈가 얼마나 큰 일인지를 나타내며 값은 High, Medium, Low입니다. 중요도나 시점과는 상관이 없습니다.

- **Low**: 작은 PR 하나, 하루 정도 이하입니다.
- **Medium**: 보통 크기의 PR 하나, 며칠 이내입니다.
- **High**: PR이 둘 이상 필요하거나 일주일을 넘깁니다. 하위 이슈를 둔 상위 이슈로 만들고, 하위 이슈마다 작업량을 따로 매깁니다.

### 설계 참조

설계 참조(Design ref)는 이슈가 바탕으로 삼은 설계 문서와 절입니다. 하네스 설계 [docs/specs/2026-10-19-memory-eval-harness-design.md](docs/specs/2026-10-19-memory-eval-harness-design.md)의 절은 `harness design <절>`로 적습니다. 예: `harness design 5.3`. `docs/specs/`의 다른 설계 문서의 절이라면 `oss-adapters design 5.2`처럼 그 문서 이름을 씁니다. 절이 여럿이면 쉼표로 구분합니다. CI, 도구, 설계 절이 없는 리뷰 후속 작업처럼 설계를 바탕으로 하지 않는 이슈는 비워 둡니다. 이 필드는 조직 멤버만 볼 수 있으므로, 이슈 본문에도 설계 절을 적습니다. 설계를 고치면서 절이 옮겨지면 필드를 고칩니다.

### 하위 이슈

변경 하나가 리뷰할 수 있는 PR 하나에 담기지 않을 만큼 크면 GitHub 하위 이슈(sub-issue)로 나눕니다.

- **상위 이슈**: 전체 목표와 전체의 "Done when"을 적습니다. PR 크기 때문에만 나눈 것이라면 여기에 그렇게 적어, 리뷰어가 조각들이 하나의 변경임을 알 수 있게 합니다.
- **하위 이슈**: PR 하나 크기의 조각마다 하나씩 만들고, 각각 자기 "Done when"을 적습니다. `Part of #123` 한 줄로만 잇지 말고 GitHub의 하위 이슈 기능으로 추가해야 상위 이슈에 진행 상황이 보입니다.
- **PR**은 자기 하위 이슈를 `Fixes #123`으로 연결합니다. 상위 이슈는 PR로 닫지 않고, 하위 이슈가 모두 끝나면 닫습니다.
- **순서**: 한 조각이 다른 조각을 기다려야 하면 그 하위 이슈에 적고, 그 이슈에 막혀 있다(blocked by)고 표시합니다.
- **우선순위**: 하위 이슈마다 자기 등급을 매깁니다. 상위 이슈는 열려 있는 하위 이슈 중 가장 높은 등급을 따릅니다.

## Pull request

스쿼시 머지를 쓰므로 PR 하나가 `main`의 커밋 하나가 됩니다. PR 제목이 커밋 제목이 되고, PR 설명이 커밋 본문이 됩니다.

- **제목**: `type(scope): description` 형식입니다. 예: `fix(bridge): close the session on error`. scope는 생략할 수 있습니다. CI가 형식을 검사합니다.
- **type**: `feat`, `fix`, `docs`, `data`, `test`, `refactor`, `perf`, `ci`, `build`, `chore`, `revert`. 시나리오 세트를 바꾸는 작업은 `data`를 씁니다.
- **설명**: 1년 뒤 `git log`를 읽는 사람을 위해 씁니다. 무엇을 왜 바꿨는지, 어떻게 확인했는지 적습니다. 리뷰어에게 묻는 질문, 스크린샷, 그 밖의 논의는 설명이 아니라 PR 코멘트에 씁니다.
- **PR 하나에 변경 하나.** 관련 없는 정리는 다른 PR로 보냅니다.
- 제목, 설명, 커밋 메시지는 영어로 씁니다.

## 개발

Python 3.12 이상과 [uv](https://docs.astral.sh/uv/)가 필요합니다. 설치와 명령의 자세한 설명은 [README](README.md)에 있습니다.

```bash
uv sync --extra core            # 설치 (cortex-mem 엔진 포함)
uv run ruff check src tests     # 린트
uv run basedpyright src         # 타입 검사
uv run pytest -q -W error       # 테스트 (경고를 오류로 처리)
```

CI가 모든 PR에서 이 네 가지를 돌립니다. 푸시하기 전에 직접 돌려 보세요. ruff 규칙은 `pyproject.toml`에 있습니다. 독스트링, pyflakes, import 순서, bugbear, pyupgrade, 단순화를 검사하고, 대부분은 `uv run ruff check --fix src tests`로 고칩니다. 코드에 `ruff format`은 돌리지 않습니다. basedpyright는 `.basedpyright/baseline.json`에 없는 경고가 하나라도 나오면 실패합니다. 경고를 고치면 다음 실행에서 그 항목이 그 파일에서 빠지니 바뀐 파일을 커밋하세요. 일부러 받아들이는 경고는 기준선에 더하지 말고 그 줄에 `# pyright: ignore[규칙]`을 다세요.

시나리오를 바꿨다면 `uv run harness scenario check <경로>`도 돌립니다. 시나리오 생성·검토·승인은 시나리오 저장소에서 합니다. 승인은 `review.status`를 손으로 고치지 말고 그 저장소의 `scenarios review set <id> approved --reviewer <이름>`으로 하며, 하네스는 그 명령이 적은 승인 해시를 확인합니다. 시나리오 저장소는 비공개이므로 `scenarios/dev`의 승인된 파일을 바꾸면 메인테이너가 그 저장소에서 다시 승인합니다. 그 전까지 하네스는 바뀐 파일을 거부합니다. `runs/` 아래 실행 결과는 커밋하지 않습니다.

구조와 하네스가 지켜야 할 규칙(채점 경로에 무작위성과 LLM을 넣지 않는다 등)은 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)에 있습니다.

## AI 사용

AI 도구를 써도 됩니다. 에이전트가 이슈와 PR을 열고 설명을 쓰는 것도 괜찮습니다.

- **제출한 사람이 책임집니다.** 리뷰를 요청하기 전에 diff 전체를 읽고, 그 안의 모든 변경을 설명할 수 있어야 하며, 리뷰 코멘트에는 직접 답합니다.
- **PR에 표기합니다.** 템플릿의 "AI assistance was used to create this PR"에 체크하고 도구 이름을 적습니다. PR 설명이 커밋 본문이 되므로 이 표기가 git 기록에도 남습니다.
- **커밋에 모델을 올리지 않습니다.** AI 도구에 대한 `Co-Authored-By` 같은 트레일러를 넣지 않습니다. Claude Code는 저장소의 `.claude/settings.json`이 꺼 줍니다. 다른 도구를 쓴다면 그 도구에서 끄세요.

코딩 에이전트용 지시는 [AGENTS.md](AGENTS.md)에 있습니다.
