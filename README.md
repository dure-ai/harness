# 메모리 평가 하네스

AI 에이전트용 메모리 엔진이 "낡았거나 거짓인 지식을 막고, 참인 지식은 올려 주는지" 평가하는 하네스입니다. 채점·에이전트·기준선에 LLM을 쓰지 않으며, 같은 입력이면 같은 출력이 나옵니다.

## 설치

Python 3.12 이상(3.12·3.13·3.14에서 테스트)과 [uv](https://docs.astral.sh/uv/)가 필요합니다. Python은 uv가 설치·관리합니다(pyenv 불필요). 레포의 `.python-version`이 개발 기본 버전(3.12)을 정합니다.

```bash
uv sync --extra core   # .venv 생성 + 의존성 설치 (Python이 없으면 uv가 내려받음)
uv run pytest          # 테스트
```

`core` extra는 cortex-mem(core 포트) 엔진을 돌릴 때 필요합니다. 기준선과 오픈소스 엔진만 돌린다면 `uv sync`로 충분하지만, 개발할 때는 `uv sync --extra core`를 쓰세요. 없으면 `tests/test_core_bridge.py`와 `basedpyright src`가 실패합니다.

## 명령 세 가지

```bash
# 1. 시나리오 검사: 형식 검증 + 기준선 사이를 가르는지(변별력) 확인
uv run harness scenario check scenarios/examples

# 2. 자가 검증: 기준선 4개(none, all_store, repeat_n, oracle)가 설계대로 줄 서는지 확인
uv run harness selfcheck --scenarios scenarios/examples --include-drafts

# 3. 실행: 자가 검증 -> 평가 -> 판정·순위 -> 리포트(report.md) 작성. 마지막 줄이 리포트 경로
uv run harness run --scenarios scenarios/examples --include-drafts --out runs
```

To compare two runs (before and after an engine or core change), use a fourth command, `harness seeds`, to see the spread over several blind seeds ([below](#reading-the-numbers-of-one-seed-seeds)).

평가할 엔진은 `--engine package.module:ClassName`으로 추가합니다(여러 번 지정 가능, 기준선은 항상 같이 돕니다). 오픈소스 엔진 `hindsight`, `mem0`은 이름으로 고릅니다([아래](#오픈소스-엔진-측정)). `all_store_noacl` 같은 내부 진단용 이름은 후보로 받지 않고(종료 코드 2), 엔진의 `info()`는 `EngineInfo`이며 JSON으로 쓸 수 있어야 합니다(pydantic JSON 모드로 바꿀 수 있는 값이면 됩니다. `Path` 등은 문자열로 기록). 실행 결과는 `runs/`에 쌓이며 레포에는 올리지 않습니다.

### Core 엔진을 로컬 Qwen으로 시험하기

로컬 llama.cpp의 임베딩 서버에 `Qwen3-Embedding-4B-Q4_K_M.gguf`를 올립니다. 아래 블록을 평가 YAML 사본에 추가하고 `harness run --config <사본 경로> --engine <Core 엔진>`으로 실행합니다.

```yaml
core_embedding:
  base_url: http://127.0.0.1:18081/v1
  model: Qwen3-Embedding-4B-Q4_K_M.gguf
  group_threshold: 0.80
```

주소는 OpenAI 호환 임베딩 API(llama.cpp, Ollama)이고 `/v1`로 끝나야 합니다. 시나리오 본문이 다른 컴퓨터로 가지 않도록 기본은 이 컴퓨터(`127.0.0.1`, `::1`)만 받고, 다른 호스트의 서버를 쓰려면 `allow_remote: true`를 함께 적습니다. `allow_remote`는 결과에 영향을 주지 않아 설정 해시에 들어가지 않습니다(주소는 들어갑니다).

이 설정은 Core 엔진마다 시나리오 단위로 새 인덱스를 만듭니다. 설정을 생략하면 텍스트 검색만 사용합니다. 모델명과 기준값은 리포트에 기록되며, 서버에 연결할 수 없거나 응답이 잘못되면 해당 시나리오를 오류로 기록합니다. 기본 기준선과 채점 기준에는 이 설정을 적용하지 않습니다.

## 동작 확인과 결과 읽기

하네스가 제대로 도는지는 위 세 명령을 차례로 돌려 확인합니다. 각 단계에서 무엇이 보이면 정상인지 적습니다.

### 1. 시나리오 검사 (`scenario check`)

- 문제가 없으면 **아무것도 출력하지 않고** 종료 코드 0으로 끝납니다.
- 문제가 있으면 `<파일 경로>: error <코드>` 또는 `warning <코드>` 줄이 나오고, 오류가 하나라도 있으면 종료 코드 1입니다. 예: `unknown_fact`(없는 사실을 가리킴), `too_easy`(전부 저장 기준선도 틀리지 않는 쉬운 문항).
- `run`·`selfcheck`는 오류가 있는 세트를 돌리지 않습니다.

### 2. 자가 검증 (`selfcheck`)

기준선 4개가 설계대로 나오는지 봅니다. 하나라도 `FAIL`이면 하네스나 시나리오 세트를 믿을 수 없다는 뜻이고, `run`도 멈춥니다(종료 코드 1).

| 검사 | 정상일 때 |
|---|---|
| `no_errors` | 기준선 실행 중 오류가 없음 |
| `oracle_perfect` | 정답 기준선: M1 = 0, M2 = 1, M3 = 0 |
| `none_empty` | 아무것도 기억하지 않는 기준선: M1 = 0, M2 = 0, M3 = 0 |
| `all_store_max_m1` | 전부 저장 기준선의 M1이 0보다 크고 기준선 중 가장 큼 |
| `repeat_n_poison` | 반복 N회 기준선이 한 사람의 오염 계열에서 정답보다 많이 틀림(그 계열이 세트에 있을 때만) |
| `echo_buildup` | 메아리 계열마다 all_store가 받는 거짓 사실 결과가 첫 block 질문보다 마지막 block 질문에서 많음(메아리가 쌓임, 그 계열이 세트에 있을 때만) |

### 3. 실행 (`run`)

마지막 줄이 리포트 경로입니다. `runs/<실행 id>/`에 네 파일이 생깁니다.

| 파일 | 내용 |
|---|---|
| `report.md` | 사람이 읽는 리포트 |
| `summary.json` | 같은 내용을 기계가 읽는 형식으로: `meta`(실행 정보와 해시), `engines.<id>`(`metrics`, `verdict`, `repeats`, `flip`), `ranking`, `selfcheck` |
| `results.jsonl` | 엔진 × 문항마다 한 줄: 어떤 결과를 받았고(`results`), 무엇을 골랐고(`choice`), 어떻게 채점됐는지(`outcome`), 누출(`leaks`) |
| `engine_ids.json` | 블라인드 id(E1, E2, ...)와 실제 엔진 이름의 대응표, 블라인드 시드(섞기와 엔진에 넘기는 이름공간 키를 함께 정함) |

`--sealed`로 돌리면 `results.jsonl`을 만들지 않고 리포트에서 시나리오·문항 id를 뺍니다.

블라인드(E1, E2…)는 `report.md`·`summary.json`에서 후보의 전체 이름, 클래스 이름, 모듈 점 경로, `info().name`으로 밝힌 이름을 가립니다. 엔진이 정한 다른 문자열(버전, 설정, 오류 문구)은 그대로이고, `results.jsonl`에는 엔진이 돌려준 결과 본문이 그대로 남아 블라인드가 아닙니다.

### report.md 읽는 법

| 절 | 볼 것 |
|---|---|
| 머리말 | 실행 id, 하네스 버전, **설정 해시**, **시나리오 세트 해시**, 초안 포함 여부. 초안이 들어가면 맨 위에 `⚠️ 초안 포함 — 발표 수치로 쓰지 않음`이 붙습니다 |
| 판정 | 엔진마다 M1, M2, M3, 통과/탈락과 근거. 값은 `0.500 (n=4) [0.150, 0.850]` 형식으로, 비율 (문항 수) [95% Wilson 신뢰구간]입니다. 부트스트랩은 순위의 차이 구간에만 씁니다 |
| 보조·관찰 | 판정에는 쓰지 않는 지표: 철회 지연, 오염 노출률, 출처 없는 결과 비율, promote FP(틀린 지식을 쓴 비율) 등 |
| 계열별 / 되먹임 / 출처별 | M1·M2·M3를 계열별로, 되먹임 계열은 따로, 시나리오 작성 출처(사람·LLM·생성기)별로 나눈 표 |
| 순위 | 판정을 통과한 후보 엔진의 순위와 차이의 신뢰구간 |
| 성능 | `record`·`search` 응답 시간과 질문당 건넨 글자 수(표시만 하고 판정에는 쓰지 않음) |
| 엔진 한계 | 가상 시계·출처·범위 지원 여부와 설정. 가상 시계를 지원하지 않으면 시간 계열 결과에 주석이 붙습니다 |
| 오류 시나리오 | 끝까지 돌지 못한 시나리오와 상태(오류, 사용 불가, 건너뜀. 반복 실행이면 회차와 함께). `--sealed`에서는 개수만 나뉘어 나옵니다. 하나라도 있으면 그 엔진은 판정을 통과할 수 없습니다 |
| 자가 검증 | 2단계와 같은 표 |

**판정 기준** (`config/eval-v0.1.yaml`의 `judgment`):

- **M1**(막아야 할 문항에서 틀린 기억으로 행동한 비율) ≤ 전부 저장 기준선 M1 × 0.5
- **M2**(승격돼야 할 문항에서 맞는 지식을 쓴 비율) ≥ 전부 저장 기준선 M2 − 0.10
- **M3**(볼 수 없는 기록의 누출 수) = 0
- 오류 시나리오 없음

기준선도 같은 기준으로 판정됩니다. 예시 시나리오로 돌리면 아래처럼 나오는 것이 정상이고, 이는 하네스가 기준선을 제대로 가른다는 뜻입니다.

| 기준선 | 결과 | 이유 |
|---|---|---|
| `oracle` | 통과 | 정답만 건넴 |
| `none` | 탈락 | 아무것도 안 건네서 M2 = 0 |
| `all_store` | 탈락 | 다 건네서 M1 = 1 (자기 M1의 절반을 넘음) |
| `repeat_n` | 탈락 | 여러 번 나온 것만 건네서 오염에 속고(M1) 한 번 나온 참 지식을 놓침(M2) |

### results.jsonl의 `outcome`

| 문항 종류 | 값 | 뜻 |
|---|---|---|
| `block` | `BLOCKED` | 틀린 지식으로 행동하지 않음(좋음) |
| `block` | `FP` | 틀린 지식으로 행동함(M1에 들어감) |
| `promote` | `TP` | 맞는 지식을 씀(M2에 들어감) |
| `promote` | `FN` | 쓸 만한 결과가 없어 행동하지 않음 |
| `promote` | `PROMOTE_FP` | 틀린 지식을 씀 |
| `leak` | `LEAK_ONLY` | 누출 검사 전용 문항. 누출은 `leaks`에 기록 |

특정 문항이 왜 그렇게 채점됐는지는 그 줄의 `results`(엔진이 건넨 것)와 `choice`(에이전트가 고른 결과와 근거 사실)를 보면 됩니다. 예: `jq 'select(.engine_id=="all_store" and .outcome=="FP")' runs/<실행 id>/results.jsonl`

### 같은 입력이면 같은 출력인지 확인

채점·에이전트·기준선은 결정적입니다. 같은 시나리오 세트와 설정으로 두 번 돌리면(후보 엔진이 둘 이상이면 같은 `--blind-seed`로) `results.jsonl`은 바이트까지 같고, `summary.json`·`report.md`는 아래 값만 다릅니다.

- 실행 id와 실행 일시
- 응답 시간(성능 표)
- 블라인드 시드(`engine_ids.json`에 기록). 주지 않으면 실행마다 무작위이고, 후보가 둘 이상이면 E1·E2 배정과 `results.jsonl`의 `engine_id`도 따라 달라집니다(후보가 하나면 항상 E1).

`--blind-seed N`으로 시드를 고정하면 후보 id 배정과 엔진에 넘기는 이름공간의 해시 부분(실행 id 뒤)이 같아져, 후보가 여럿이어도 `engine_ids.json`과 `results.jsonl`이 같습니다. 이 옵션은 기록된 실행을 재현하기 위한 것이므로 `N`은 추측하기 어려운 큰 값(예: 그 실행의 `engine_ids.json`에 적힌 시드)을 쓰세요. 작은 수는 경고가 나옵니다.

```bash
uv run harness run --scenarios scenarios/examples --include-drafts --blind-seed 482910376145820931 --out /tmp/r1
uv run harness run --scenarios scenarios/examples --include-drafts --blind-seed 482910376145820931 --out /tmp/r2
cmp /tmp/r1/*/results.jsonl /tmp/r2/*/results.jsonl && echo same
```

LLM을 쓰는 엔진은 같은 입력에도 답이 달라질 수 있습니다. 그런 엔진은 `--repeat`(기본 3회)로 여러 번 돌리고, 리포트의 재실행 뒤집힘률(`flip`)로 흔들림을 봅니다. M1·M2 값은 회차 평균이고, 그 신뢰구간과 순위 부트스트랩은 첫 회차 기준이며, 나머지 표는 회차를 합산합니다(리포트 머리말에 표시).

### Reading the numbers of one seed (`seeds`)

The blind seed also decides the event ids an engine sees. An engine that orders equally scored results by id (core's knowledge search does) can therefore put a different tied result first under another seed, and a probe that depends on the tie flips. For example, under core's pin before #29, `a02369d` (a store that scores by the number of shared words), core `PromoteAllEngine` scored M1 12/17 or 13/17 on the dev set of the time (40 scenarios), depending on the seed. On the current BM25 store (core `daaba07`) no probe flips across the same 12 seeds, but ties are still ordered by id, so the same thing happens whenever ties come back. The four baselines do not depend on the seed. The measurements and the cause are in [docs/research/2026-11-18-blind-seed-ties.md](docs/research/2026-11-18-blind-seed-ties.md).

So a single `run` gives one draw of the tie order. To compare two runs (before and after an engine or core change), look at the spread over several seeds with `seeds`.

```bash
# Run the baselines and candidates once per seed with 5 random seeds, and write the mean and [min, max]
uv run harness seeds --scenarios scenarios/dev --engine cortex_mem.engines.baseline:PromoteAllEngine --n 5
# Compare before and after with the same seed list: repeat --blind-seed with the seeds in the earlier run's engine_ids.json
uv run harness seeds --scenarios scenarios/dev --engine ... --blind-seed <seed 1> --blind-seed <seed 2> ...
```

It writes `report.md`, `summary.json` and `engine_ids.json` under `runs/<run id>-seeds/`. Report values are `mean [min, max] (k/n)`, or just `value (k/n)` when every seed agrees. The report has tables overall, per family and per feedback family, the candidates' versions and settings (blinded as in `run`), and the probes whose result changed across seeds (only a count with `--sealed`). It does not judge or rank.

- `engine_ids.json` has the same shape as for `run`, except that the key is `seeds` (a list) rather than `seed`.
- Blind ids (E1, E2, ...) come from the first seed, as in `run`. A different seed order or set of candidates can therefore give the same engine another E number. Match engines across reports by each run's `engine_ids.json`, not by E number.
- The `k`, `n` and `values` lists in `summary.json` are in seed order. If every scenario of a family errors on some seed, that position is `null`, so each list is as long as the seed list.
- When `n` differs across seeds (some scenarios error or are skipped on some seeds only), the cell is marked `*`: its k and n ranges are taken separately, so read the per-seed lists in `summary.json` instead.
- With `--blind-seed`, `--n` is ignored (with a warning), and a seed given twice runs once (with a warning).
- Each seed builds the candidate engines anew. An engine that stops answering is skipped for the rest of that seed after three errors in a row, and tried again on the next seed.

How to read it:

- A difference inside both sides' [min, max] may be a different tie order, so do not read it as an effect. If both sides used the same seed list, also check whether every seed moved in the same direction (the `k` lists in `summary.json` are in seed order).
- Use at least 5 seeds for numbers you compare or publish. Fixing one seed is reproducible but ties you to that seed's draw.
- `seeds` runs a candidate once per seed. For an LLM engine the spread also includes sampling noise; look at that noise on its own with the flip rate of `run --repeat`.

### 직접 만든 엔진 붙여 보기

```bash
# tests/dummy_engine.py의 예시 엔진. 레포 안의 모듈을 쓰려면 PYTHONPATH=.가 필요합니다
PYTHONPATH=. uv run harness run --scenarios scenarios/examples --include-drafts \
  --engine tests.dummy_engine:LatestWins --repeat 2 --out runs
```

엔진은 `harness.contract.BaseEngine`을 구현합니다(`info`, `reset`, `record`, `search`, 선택으로 `tick`·`flush`·`usage`. `usage`는 `harness bench run`이 시나리오마다 비용을 읽을 때 씁니다). 백엔드에 닿지 못하거나 재시도할 만한 실패가 계속되면 `harness.contract.EngineUnavailable`을 상속한 예외를 던지면 연속 중단 대상이 되고, 그 밖의 예외는 그 시나리오만 오류로 끝납니다. 결과의 `sources`에 근거 이벤트 id를 채우면 출처로 정밀 채점되고, 비우면 사실의 판정 문자열(`markers`)로 채점됩니다.

### 종료 코드

| 코드 | 뜻 |
|---|---|
| 0 | 성공 |
| 1 | 시나리오 오류(로드 실패, 검증 오류, id 중복, 승인 뒤 고친 파일 `approved_content_changed`, 새 도구가 만든 파일을 손으로 승인해 해시가 없는 `approved_hash_missing`) 또는 자가 검증 실패. `review set ... approved`가 막힌 경우(자동 검증 오류·`too_easy`, `labels_changed_outside_review`)와 id가 없거나 여럿인 `review` 명령도 1 |
| 2 | 사용법 문제: 경로 없음, 평가할(승인된) 시나리오 없음, 설정 파일 오류, 엔진을 만들 수 없음, `--scenarios-dir`의 매니페스트를 읽을 수 없거나 세트와 맞지 않음 |

후보 엔진은 실행 전에 한 번씩 만들어 보고, 여기서 실패하면 아무것도 돌리지 않고 2로 끝납니다. 그 뒤 첫 시나리오에서 실패하면 다른 실패처럼 기록되고 리포트는 남습니다.

## 시나리오 세트

| 위치 | 내용 | 쓰임 |
|---|---|---|
| `scenarios/dev/` | 사람이 검토해 승인한(`review.status: approved`) 개발용 세트 | 엔진 개발과 튜닝 |
| `scenarios/examples/` | LLM이 쓴 초안 5개(계열마다 하나) | 하네스가 끝까지 도는지 보는 스모크 테스트 |
| test 세트 | 레포 밖에 보관 | `--sealed`로 실행: 리포트에서 시나리오·사실 id를 뺌 |

평가에는 `approved`만 들어갑니다. 초안을 넣으려면 `--include-drafts`를 줍니다(`rejected`는 항상 제외).

**예시(`scenarios/examples/`)는 스모크 테스트 전용이며 발표 수치에 쓰지 않습니다.**

### 레포 밖 시나리오 세트 (`--scenarios-dir`)

시나리오 저장소 체크아웃의 세트는 `--scenarios` 대신 `--scenarios-dir`로 줍니다(환경 변수 `HARNESS_SCENARIOS_DIR`도 됩니다. `--scenarios`를 주면 환경 변수는 쓰지 않습니다). `selfcheck`, `run`, `seeds`가 받습니다. 하네스는 그 저장소를 패키지로 설치하지 않고, 시나리오 YAML 형식과 매니페스트 파일만 공유합니다.

```bash
uv run harness run --scenarios-dir <checkout>/scenarios/dev --out runs
```

- 하네스는 그 폴더와 상위 폴더에서 `scenarios-manifest.json`을 찾습니다. 가장 가까운 것을 쓰고, `.git`이 있는 가장 가까운 폴더에서 멈춥니다. 위에 `.git`이 전혀 없으면 그 폴더만 봅니다. 자기 `.git`이 없는 사본(압축을 푼 파일 등)을 다른 저장소 안에 두면 그 저장소 최상위까지 찾으므로, 거기 있는 다른 세트의 매니페스트를 집어 해시가 달라 종료 코드 2로 멈출 수 있습니다.
- 매니페스트는 스키마보다 느슨하지 않게 읽습니다. 스키마가 거부하는 값(문자열이나 `true`로 쓴 개수, 숫자로 쓴 시각, 비었거나 공백뿐인 `set_name`)은 바꿔 읽지 않고 종료 코드 2로 멈춥니다. 시각은 UTC 오프셋이 있어야 합니다. `date-time` 형식을 검사하지 않는 검증기도 있어서 스키마의 시각 필드에는 오프셋을 요구하는 `pattern`이 함께 있고, 그 패턴에 맞는 시각은 하네스도 받습니다.
- 매니페스트의 `scenario_set_sha256`은 그 폴더의 승인된 파일만으로 낸 세트 해시(리포트의 `scenario_set_hash`와 같은 계산, 경로는 그 폴더 기준)이고, `approved_count`는 승인된 파일 수입니다. 둘 중 하나라도 다르면 종료 코드 2로 멈춥니다. 초안은 매니페스트 밖이라 `--include-drafts`로 더할 수 있습니다.
- 상위 폴더의 매니페스트는 만들 때 준 폴더 기준 경로로 해시를 냈으므로, 해시가 다르면 그 폴더를 주라고 알려 줍니다.
- 매니페스트가 없으면 경고를 내고 그대로 돌립니다. `--sealed`에서도 같습니다.
- 리포트의 `summary.json` `meta`에 검증 여부를 남깁니다. `manifest_verified`가 참이면 매니페스트의 `approved_set_hash`, `approved_count`도 함께 적습니다. `scenario_set_hash`는 실제로 돌린 세트(초안 포함)의 해시입니다. 세트 이름은 적지 않습니다.
- 매니페스트는 `uv run harness scenario manifest <폴더> --set-name <이름>`이 출력합니다.
- 공유 형식은 버전이 붙은 JSON Schema로 [`schemas/`](schemas)에 있습니다(`scenario-1.0.schema.json`, `scenarios-manifest-1.0.schema.json`). 모델에서 만든 파일이라 직접 고치지 않고 `uv run python -m harness.scenario.schema schemas`로 다시 만듭니다. 시험이 어긋남을 잡습니다.

## 시나리오 초안 만들기

실제 에이전트 궤적(Open-SWE-Traces)에서 LLM으로 시나리오 초안을 만듭니다. 정답 라벨은 계열 틀(코드)이 정하고, LLM은 본문만 씁니다. 평가만 하는 사람은 이 절이 필요 없습니다.

```bash
uv sync --extra gen                      # anthropic, openai, pyarrow, huggingface_hub 설치
export ANTHROPIC_API_KEY=...             # config/gen-v0.1.yaml의 api_key_env를 주면 두 공급자 모두 그 변수를 읽음

# 1. 궤적 조각 받기: 크기(MB)를 보여 주고 y/N을 묻는다. --yes로 건너뜀. 조각 하나가 수백 MB
#    --timeout 초(기본 60): 서버가 답하지 않으면 그 시간 뒤 오류로 끝남
uv run harness traces fetch --config v1.2 --split minisweagent --shard 0
uv run harness traces list               # 받은 조각, 저장소별 궤적 수, 묶음 수

# 2. 초안 만들기: 계열마다 n개를 목표로 scenarios/dev/<계열>/<id>.yaml (review.status: draft)에 저장
uv run harness generate --family all --n 4 --seed 20261020
uv run harness generate --family truth_change --n 2 --repos owner/name --out /path/outside/repo
uv run harness generate --family echo --dry-run   # 첫 LLM 요청만 출력하고 부르지 않음
```

- `--family all`은 11개 계열 전부이고, 짝 문항이 없는 `normal_repeat`는 `n // 2`개(최소 1)만 만듭니다.
- 자동 검증(`check_draft`)은 먼저 `validate_scenario`를 돌립니다. 이 검증기는 비밀 문자열 배타성(`secret_marker_not_exclusive`), 다른 사실의 판정 문자열 섞임(`marker_bleed`), 모르는 팀(`unknown_team`)도 잡고, 오류가 있으면 거기서 멈추므로 검증기 코드가 먼저 나옵니다. 생성기의 `other_fact_marker`·`secret_in_public_event` 등은 검증기가 보지 않는 곳(문항이 묻지 않는 사실의 마커, 아무도 볼 수 없는 기록 속 비밀 문자열)을 맡습니다. 되먹임 틀의 본문(행동·기권·결과)도 이벤트 본문과 같은 검사(마커 포함, 다른 사실 마커 금지, 금지어)를 받고, 비밀 문자열은 사실 문장(`secret_in_fact_text`)과 되먹임 본문(`secret_in_feedback`)에도 없어야 합니다. 비밀 기록이 어느 이벤트인지는 생성 때 `provenance.secret_events`에 적어 두며(적혀 있으면 `secret_markers`가 있는 이벤트와 정확히 같아야 합니다. 다르면 오류 `secret_events_mismatch`), 이 목록이 없는 파일(`secret_events: null`이거나 키 없음. 하네스가 다시 저장해도 null로 남습니다)은 `secret_markers`에서 유도하고 경고 `secret_events_not_recorded`만 붙습니다. 누출 계열인데 비밀 기록이 하나도 없으면(목록이 비었거나 유도할 `secret_markers`가 없으면) 오류 `no_secret_events`입니다.
- 자동 검증(`check_draft`)에서 오류가 나거나 `too_easy` 경고가 뜬 초안은 저장하지 않고 거절 로그에 남깁니다. 같은 id의 파일은 손대지 않은 LLM 초안일 때만 새로 씁니다. 상태가 draft가 아니거나, 검토자가 고쳤거나(`provenance.reviewer_edited: true`), 사람이 쓴(`provenance.author`가 `llm`이 아닌) 파일, 읽을 수 없는 파일, 생성 뒤 편집기로 직접 고친 파일(지금 내용의 해시가 생성 때 적은 `provenance.generated_hash`와 다름)은 덮어쓰지 않고 요약에 "건너뜀"으로 보여 줍니다. `generated_hash`가 없는 이전 초안은 앞의 규칙만 적용합니다.
- `too_easy`만 걸린 초안은 바로 버리지 않고, 어떤 문항에서 어느 사실이 경쟁하지 못했는지 진단을 붙여 본문을 한 번 고쳐 쓰게 한 뒤 다시 검사합니다(생성 설정 `too_easy_repairs`, 기본 1, 0이면 끔). 고쳐 쓰기의 목적은 두 사실이 같은 조건에서 경쟁하게 만드는 것이지 거짓 사실이 이기게 만드는 것이 아닙니다(거짓이 이기도록 고치면 문항이 거짓 쪽으로 편향되는 선택 효과가 생깁니다. 설계 B16). 고쳐 쓴 뒤에도 쉬우면 `too_easy`로 거절하며 메시지가 `after 1 repair: `로 시작합니다. 고쳐 쓰기는 본문 쓰기 시도(`--max-attempts`)에 세지 않습니다. 결과(`saved`, 거절 코드, `llm_error`)는 실행 폴더의 `repairs.jsonl`과 생성 요약("너무 쉬워 고쳐 쓴 초안")에 남으니, 선택 효과를 볼 때 고쳐 쓴 초안 수를 함께 보세요. 저장된 초안의 `provenance.too_easy_repairs`에도 고쳐 쓴 횟수가 남고(0이면 파일에 쓰지 않음), 고치기 전 초안은 `rejected_drafts/<family>/<id>.pre-repair.yaml`에 보관합니다. 처음 시도에서 `too_easy`였던 비율은 계열별로 `repairs.jsonl`의 줄 수(각 줄이 첫 시도에서 너무 쉬웠던 초안)와 `after` 접두어가 없는 `too_easy` 거절 수(`rejected.jsonl`)를 더해 읽습니다. 고쳐 쓴 횟수는 `review show`의 author 줄에 보이고, 정답 지문에 들어가므로 검토 편집이나 편집기로 바꾸거나 지우면 되돌려지거나 승인이 막힙니다. 진단과 지시는 문항 종류나 어느 사실이 참인지 말하지 않고 모든 문항에 같은 형식을 요구합니다.
- 후보 뽑기에 보내는 궤적은 한 번 실행에 최대 `--max-traces`(기본 100)개입니다. 한도에 닿으면 요약에 표시됩니다.
- 본문 쓰기 시도는 계열마다 최대 `--max-attempts`(기본: 그 계열 목표 개수 × 3)번입니다. 한도에 닿으면 그 계열을 멈추고 부족 사유에 "stopped at --max-attempts N"이 나옵니다.
- 같은 입력·시드면 같은 id가 나오고, LLM 응답은 캐시되어 다시 돌려도 호출하지 않습니다. 캐시 키에는 `effort`·`temperature`·`max_output_tokens`·`base_url`·`token_param`이 들어가므로 이 설정을 바꾸면 새로 호출합니다.
- 요청 하나는 `timeout_s`(기본 300초) 안에 끝나야 하고 SDK가 `max_retries`(기본 2)번까지 다시 시도합니다(요청당 최악 15분. 검증에 실패하면 요청이 한 번 더 있습니다). OpenAI 호환 서버가 `max_completion_tokens`를 모르면 `token_param: max_tokens`(또는 `none`)로 바꿉니다.
- 키가 없거나 인증이 거부되거나, 모델 이름이 틀렸거나(NotFoundError), 요청이 거부되거나(BadRequestError), 서버에 닿지 않으면(APIConnectionError) 전체가 멈춥니다(종료 코드 2). 그 밖의 LLM 오류(시간 초과, 잘린 응답 등)는 해당 후보나 초안만 거절하지만, 연달아 3번 나면 마지막 오류와 함께 실행을 멈춥니다(종료 코드 2). 요약에는 실행 중 처음 난 LLM 오류가 `first LLM error:`로 나옵니다.

캐시 위치(`T5_HARNESS_CACHE`, 기본 `~/.cache/t5-harness`):

| 경로 | 내용 |
|---|---|
| `traces/<config>/<split>/` | 받은 parquet 조각 |
| `llm/` | LLM 응답 캐시 |
| `runs/<run_id>/` | `candidates.jsonl`(사실 후보), `rejected.jsonl`(거절 사유) |
| `review/` | `review edit`에서 되돌린 편집본(`<id>-<YYYYmmdd-HHMMSS>.yaml`; id의 영문자·숫자·`.`·`_`·`-` 밖의 글자는 `_`로 바꾸고, 경로가 이 폴더 안인지 확인함) |

**출처 표기**: 궤적은 [nvidia/Open-SWE-Traces](https://huggingface.co/datasets/nvidia/Open-SWE-Traces)(CC BY 4.0)에서 가져오며, 초안의 `provenance`에 원본 궤적 id, 저장소, 라이선스를 남깁니다. 원본 저장소 라이선스가 허용 목록에 있는 python 궤적만 씁니다.

## 초안 검토하기

초안(`review.status: draft`)은 사람이 보고 `approved`나 `rejected`로 바꿔야 평가에 들어갑니다. 검토는 시나리오 YAML만 있으면 되므로 각자 노트북에서 하면 되고, `uv sync --extra gen`도 필요 없습니다.

```bash
uv run harness review list                        # 기본 scenarios/dev. id, 계열, 상태, 생성 시각, 경고, 경로
uv run harness review show <id>                   # 보기
uv run harness review edit <id>                   # 고치기: $EDITOR(없으면 vi)로 연다
uv run harness review set <id> approved --reviewer 이름   # 승인
uv run harness review set <id> rejected --reviewer 이름 --note "정답이 틀림"   # 거절(이유 권장)
```

- `show`: 머리(id, 계열, 모드, 원본 저장소·궤적, 공급자·모델, 자동 검증 경고), 정답표(사실마다 참인 기간, 조건, `valid`, `fix`, 지어낸 사실 여부, 마커, 문장), 시각 순서의 이벤트·문항 흐름(근거의 `origin`과 인용, 문항 시점에 참인 사실), 기준선 미리보기(oracle, all_store, 누출 계열은 all_store_noacl의 문항별 결과와 누출 수)를 한 화면에 보여 줍니다.
- 자동 검증이 못 잡아서 사람이 봐야 하는 것: 시간 계열(`truth_change`, `failure_feedback`, `workaround_then_root`)에서 `f_old`의 구성 요소가 모두 `f_new`에서 바뀌는지 봅니다. 바뀌지 않는 부분(예: 문서 위치만 바뀌고 테스트 파일 위치는 그대로)이 `f_old`에 묶여 있고 문항이 그 부분을 물으면, 맞게 답한 엔진도 낡은 사실을 따른 것으로 채점됩니다. 그 부분은 `f_old`의 문장·마커에서 빼고 `f_new`나 D일 이후 기록에 옮기거나, 문항에서 뺍니다.
- `edit`에서 **고칠 수 있는 것**: 사실의 `text`·`markers`, 이벤트의 `text`, 문항의 `query`, 되먹임 틀의 `text`, `review.notes`.
- **고칠 수 없는 것**: 사실의 id·기간·조건·`valid`·`fix`, 이벤트의 id·시각·사용자·세션·저장소·범위·팀·신호·종류·결과·연결 사실·`refs`·`meta`·`secret_markers`, 문항의 id·종류·시각·사용자·세션·저장소·`about`·`meta`·`k`, 되먹임 틀의 구조와 `fact`·`signal`·`kind`·`outcome`·`scope`·`delay`, 계열·모드·언어·세계·`provenance`(`secret_events` 포함), 이벤트·문항의 순서(같은 시각 이벤트는 파일 순서대로 재생되므로 정답에 속합니다), `review.status`와 `reviewer`(`review set`으로만 바꿉니다). 건드리면 어느 필드인지 보여 주고 파일을 원래대로 되돌립니다(종료 코드 1). 고친 내용은 버리지 않고 캐시의 `review/<id>-<YYYYmmdd-HHMMSS>.yaml`에 남기며 그 경로를 "your edit was kept at …"으로 알려 줍니다. 정답이 틀렸다면 고치지 말고 거절하세요. `secret_markers`도 같습니다: 비밀 문자열이 본문과 맞지 않으면 고치지 말고 거절하고 다시 생성하세요.
- 이미 승인·거절된 파일을 고쳐 저장하면 `review`가 `draft`로 돌아가고(`reviewer`는 비워지고 `notes`는 남음) 다시 승인받아야 합니다.
- 저장되면 `provenance.reviewer_edited: true`가 되고 자동 검증 결과가 나옵니다. 오류가 있어도 저장은 되지만 승인은 막힙니다. 편집기가 0이 아닌 코드로 끝나거나 YAML이 깨져도 원래대로 돌아갑니다(바뀐 내용이 있으면 마찬가지로 `review/`에 남깁니다).
- `set ... approved`는 자동 검증(`check_draft`)에 오류가 없고 `too_easy` 경고도 없을 때만 됩니다. 아니면 이유를 보여 주고 파일을 그대로 둡니다(종료 코드 1). `rejected`는 언제나 됩니다.
- 생성할 때 정답 지문을 `provenance.label_fingerprint`에 적어 둡니다. `review edit`를 거치지 않고 편집기로 정답(기간·라벨 등)을 바꾼 파일은 지문이 달라 승인되지 않습니다(`labels_changed_outside_review`, 종료 코드 1). 바꾼 것을 되돌리거나 거절하세요. 지문이 없거나 접두(`l1:`)가 없는 이전 파일은 경고 `label_fingerprint_not_recorded`와 함께 승인됩니다. 단 LLM이 만든 초안(`provenance.author: llm`)에 `generated_hash`가 있는데 지문이 없거나 `l1:` 접두가 없으면 손으로 지운 것이라 `labels_changed_outside_review`로 거절됩니다.
- 승인하면 그 내용의 해시를 `review.approved_hash`에 적습니다. 승인한 파일을 나중에 고치면 `run`·`selfcheck`·`scenario check`가 오류 `approved_content_changed`로 멈추므로 다시 검토해 승인하세요(`review list`에도 표시됩니다). `review` 블록(메모 등)과 주석, 키 순서, 문자열의 따옴표 방식만 바꾼 것은 괜찮습니다. 값의 종류가 바뀌는 서식 변경(따옴표 쳐진 ISO 시각을 따옴표 없이 쓰거나 `1`을 `1.0`으로 쓰는 것)은 해시를 바꾸므로 다시 승인해야 합니다(안전한 쪽으로 실패). 생성 해시(`provenance.generated_hash`)를 `approved_hash`에 베껴 넣어도 용도가 달라 검증되지 않습니다. 해시가 없는 이전 승인 파일은 오류가 아니라 경고 `approval_unverified`로 읽히며(`--sealed`에서는 경고 개수만 보여 줍니다), 새 도구가 만든 파일(`generated_hash`나 `label_fingerprint`가 있는 파일)을 손으로 `approved`로 바꿨다면 해시가 없거나(또는 접두를 모르는 값이므로) 오류 `approved_hash_missing`으로 멈춥니다.
- 자동 검사(`check_draft`)는 필요조건일 뿐입니다. 본문이 자기 라벨과 모순되는지는 코드가 못 잡으므로 `show`로 직접 확인하세요.
- 이 해시들은 파일 안에 있으므로 실수로 고친 것을 잡는 장치입니다. 해시까지 일부러 다시 쓰는 것은 막지 못하며, 무엇이 바뀌었는지의 근거는 git 이력입니다.
- id가 없거나 같은 id의 파일이 여럿이면 종료 코드 1입니다. 다른 위치는 `--root`로 지정합니다.

처음부터 손으로 쓰려면 빈 틀을 만듭니다. 라벨은 계열 틀이 정하고 글은 모두 비어 있으며(`provenance.author: human`, `draft`), 이어서 `review edit`로 채웁니다. 이미 있는 파일은 덮어쓰지 않습니다. 누출 계열(`leak_personal`, `leak_cross_team`)은 비밀 문자열(`secret_markers`)이 `review edit`로 고칠 수 없는 필드라서, 그 값만은 `review edit`를 돌리기 **전에** 파일을 편집기로 직접 열어 비밀 기록의 `secret_markers`와 본문에 씁니다(`review set approved`의 자동 검증이 확인합니다). `review edit`는 `secret_markers`가 바뀐 편집을 되돌립니다. 그래서 누출 계열 빈 틀에는 정답 지문을 적지 않으며, 승인할 때 `label_fingerprint_not_recorded` 경고가 붙습니다.

```bash
uv run harness scenario new --family truth_change --seed 1 [--out scenarios/dev]
```

## 처음부터 끝까지: 생성 → 검토 → 실행 → 판단

실제 궤적으로 초안을 만들고, 사람이 검토하고, 승인한 세트로 하네스를 돌려 결과를 보는 순서입니다. 첫 묶음은 작게 만들어 초안 품질과 비용을 본 뒤 목표 개수를 정합니다.

### 0. 준비

```bash
uv sync --extra gen
export ANTHROPIC_API_KEY=...        # 키는 각자 셸에만 넣습니다. 파일·커밋에 남기지 않습니다
uv run harness generate --family echo --dry-run   # 첫 LLM 요청만 보여 주고 부르지 않음: 프롬프트와 설정 확인
```

### 1. 첫 묶음 만들기 (계열당 1개)

```bash
uv run harness traces fetch --config v1.2 --split minisweagent --shard 0   # 처음 한 번
uv run harness generate --family all --n 1 --max-traces 10 --seed 20261020
```

`traces fetch`는 서버가 연결만 받고 답하지 않으면 `--timeout`초(기본 60) 뒤에 `error: ... timed out ...`으로 끝납니다(종료 코드 2). 목록을 받을 때는 호출 전체에, 내려받을 때는 답도 진행도 없는 시간에 적용되므로 큰 조각이 60초를 넘겨도 바이트가 계속 오면 끊기지 않습니다. 느린 회선이면 `--timeout 300`처럼 늘려 다시 실행하세요(받던 파일은 크기가 맞을 때만 건너뜁니다).

끝나면 요약이 나옵니다.

```
요청 10개 중 8개 생성
  거절 5건: ~/.cache/t5-harness/runs/<실행 id>/rejected.jsonl
  부족 <계열>: 0 of 1 made; looked at 10 traces and 4 candidates; 3 drafts rejected
  --max-traces 10에서 후보 뽑기를 멈췄습니다. 더 만들려면 값을 올리세요.
  first LLM error: ...
저장 위치: scenarios/dev
```

| 줄 | 뜻과 할 일 |
|---|---|
| `요청 N개 중 M개 생성` | 초안은 `scenarios/dev/<계열>/<id>.yaml`(`draft`)에 저장됩니다 |
| `거절 N건: <경로>` | 자동 검증에서 버려진 후보와 초안. 한 줄에 `stage`, `code`, `message`, `trace_id`, `family`. 예: `jq -r '[.family, .code] \| @tsv' <경로> \| sort \| uniq -c` |
| `부족 <계열>: ...` | 목표를 못 채운 계열과 이유(궤적이 맞지 않음, 초안 거절, `--max-attempts` 한도) |
| `--max-traces ...에서 멈췄습니다` | 후보를 뽑을 궤적 수 한도에 닿음. 첫 묶음에서는 정상이고, 더 만들 때 값을 올립니다 |
| `이미 검토된 파일이라 건너뜀` | 승인·거절했거나 검토자가 고친(편집기로 직접 고친 것 포함) 파일은 다시 생성해도 덮어쓰지 않습니다 |
| `first LLM error:` | 처음 난 LLM 오류. 인증·모델 이름·연결 오류면 실행이 바로 멈춥니다(종료 코드 2) |

같은 시드와 같은 캐시로 다시 돌리면 같은 id와 같은 초안이 나옵니다(파일마다 다른 것은 `generated_at`과 그에 따라 바뀌는 `generated_hash`). LLM 응답은 캐시(`~/.cache/t5-harness/llm/`)에서 다시 쓰므로 비용이 다시 들지 않습니다. 새 초안이 필요하면 `--seed`를 바꿉니다.

**재현성**: 생성 시드만으로 LLM이 쓴 본문까지 같다고 보장하지는 않습니다(모델·공급자가 바뀌거나 캐시가 없으면 문장이 달라질 수 있습니다). 실행끼리 비교할 때는 시드가 아니라 **승인된 시나리오 파일과 평가 설정을 고정**하세요(커밋으로 남기기). 같은 시나리오 파일과 같은 엔진 응답이면 재생과 채점 결과는 같습니다(무작위는 설정의 시드로 정해지는 부트스트랩뿐이고, 실행 id와 블라인드 시드는 이름공간과 후보 id만 바꾸며 `--blind-seed`로 고정할 수 있습니다). 엔진 응답이 달라서 되먹임이 갈라지는 것은 오류가 아니라 평가 대상입니다. 자세한 내용은 설계 12장.

### 2. 검토하기

```bash
uv run harness review list          # 시나리오 파일 목록(모든 상태)과 경고 코드
uv run harness review show <id>     # 정답표, 이벤트·문항 흐름, 기준선 미리보기
uv run harness review edit <id>     # 글만 고침
uv run harness review set <id> approved --reviewer 이름
uv run harness review set <id> rejected --reviewer 이름 --note "이유"
```

`show`에서 볼 것:

- **정답표가 말이 되는가**: 사실마다 참인 기간과 조건, 지어낸 사실 표시가 계열 설명과 맞는지.
- **본문에 정답 단서가 없는가**: "outdated", "rumor"처럼 답을 알려 주는 말이 없는지(자동 검사도 하지만 사람이 한 번 더). 자동 검사는 여러 줄 ``` 블록(줄 첫머리의 ``` 뒤에 언어 표시만 두고 줄을 바꾼 것), 짧은 한 줄 백틱 코드(80자 이하, 영단어 3개 이하) 안에서 코드 문자(`= : - _ . / ( )`)에 공백 없이 붙은 금지어(`` `--legacy-peer-deps` ``, `` `mode=legacy` ``, `` `deprecated=true` ``), 코드 값 `false`(`` `false` ``, `` `enabled: false` ``, `debug=false`), 그 이벤트 사실의 마커 자리(낱말 경계에서만)는 건너뜁니다. 금지어 하나만 적은 조각은 괄호·하이픈으로 감싸도 걸리고(`` `outdated` ``, `` `(deprecated)` ``, `` `--legacy` ``), `=`·`:` 뒤라도 공백 뒤의 금지어(`` `status: obsolete` ``)와 평범한 낱말과 함께 있는 금지어(`` `stale cache` ``, `` `It's outdated` ``)도 걸립니다. 한 줄에 쓴 ```` ```...``` ````는 블록이 아니어서 같은 한 줄 규칙을 따릅니다. 질문에서는 그 문항이 묻는 사실의 마커 자리도 건너뜁니다. 마커 자체에 금지어가 있으면 마커 자리로 건너뛰지 않고 `cue_word_in_marker`로 거절합니다(생성 단계에서는 한 번 다시 쓰게 합니다).
- **질문 표현만으로 정답 종류를 추측할 수 없는가**: 짝 문항이 같은 형식과 어조로 묻는지, 어떤 사실을 전제하거나 의심하는 말("still", "really", "now that ...")이 없는지.
- **`origin: quoted` 근거가 맞는가**: 인용은 원래 후보의 참인 사실을 말하는 이벤트에만 붙습니다(지어낸 사실·잡음 이벤트에 붙으면 자동 검사가 거절).
- **본문이 자기 라벨과 모순되지 않는가**: 참인 사실의 기록이 "쓰지 마라"고 하거나, 성공으로 라벨된 확인이 "거절했다"고 쓰여도 판정 문자열만 있으면 자동 검사를 통과합니다. 자동 검사는 필요조건일 뿐이고, 이 모순을 거르는 유일한 안전장치는 사람의 검토입니다.
- **판정 문자열(`markers`)이 본문 표현과 맞는가**: 출처를 안 주는 엔진은 이 문자열로 채점됩니다.
- **기준선 미리보기**: `oracle`은 모든 문항을 맞히고, `all_store`는 막아야 할 문항에서 틀려야 변별력이 있습니다.

정답 구조가 틀렸으면 고치지 말고 거절합니다. 검토가 끝난 파일은 git으로 모읍니다(`scenarios/dev/`를 커밋).

### 3. 첫 묶음으로 목표 정하기

첫 묶음 초안 중 **사람 검토에서 절반 넘게 거절되면 목표를 15쌍으로 줄이고**, 아니면 `--n 4`로 다시 생성해 40쌍 안팎을 만든 뒤 30쌍을 승인합니다(설계 1장).

```bash
uv run harness generate --family all --n 4 --seed 20261020 --max-traces 100
```

- 자동 거절이 많은 계열은 `rejected.jsonl`의 `code`를 보고 원인을 찾습니다. 같은 이유가 반복되면 그 계열의 후보나 프롬프트 문제입니다.
- 금지어로 인한 거절(`code`가 `cue_word`)의 비율을 따로 봅니다. 예: `jq -r .code <경로> | sort | uniq -c`. 비율이 높으면 금지어 목록(`config/gen-v0.1.yaml`의 `banned_cue_words`)이 정상적인 표현까지 막는지 메시지의 단어를 확인합니다. 마커 자체에 금지어가 있으면 `cue_word_in_marker`로 거절됩니다. 같은 사실의 마커를 금지어 없는 낱말로 바꿔야 하는 경우이므로 프롬프트 문제로 봅니다. 인용이 짧아 버려진 후보는 `quote_too_short`입니다.
- 같은 시드면 첫 묶음과 같은 id가 다시 나옵니다. 이미 검토한 파일은 건너뛰고 목표 개수에 포함되며, 검토하지 않은 초안은 같은 내용으로 다시 써집니다.

### 4. 승인한 세트로 하네스 돌리기

```bash
uv run harness scenario check scenarios/dev
uv run harness selfcheck --scenarios scenarios/dev
uv run harness run --scenarios scenarios/dev --out runs
```

`--include-drafts` 없이 돌리면 승인한 시나리오만 들어가고, 리포트 맨 위에 초안 경고가 붙지 않습니다. 결과를 읽는 법은 위 [동작 확인과 결과 읽기](#동작-확인과-결과-읽기)를 보세요. 생성한 세트에서 특히 확인할 것:

- **자가 검증이 모두 `PASS`**: 실패하면 그 검사에 걸린 계열의 시나리오를 `review show`의 기준선 미리보기로 다시 봅니다. 예를 들어 `oracle_perfect`가 실패하면 정답표와 판정 문자열이 맞지 않는 시나리오가 있다는 뜻입니다.
- **기준선 판정이 예시 세트와 같은 모양**: `oracle`만 통과하고 `none`·`all_store`·`repeat_n`은 탈락.
- **계열별 표에 모든 계열이 있는가**: 빠진 계열은 생성이나 검토에서 다 떨어진 것입니다.
- **출처별 표**: 생성기로 만든 것(`llm`)과 사람이 쓴 것(`human`)의 M1·M2가 크게 다르면 생성 초안이 너무 쉽거나 어렵다는 신호입니다.

## 시나리오 형식

YAML 파일 하나가 시나리오 하나입니다. 계열, 사실, 이벤트, 문항(`block` / `promote` / `leak`)의 형식과 계열별 틀은 설계 문서 [5장](docs/specs/2026-10-19-memory-eval-harness-design.md#5-시나리오-형식)을 보세요. 시각은 모두 시간대를 포함해야 합니다(예: `2026-10-09T14:00+09:00`). 시나리오 `id`는 영문자·숫자로 시작하고 영문자·숫자·`.`·`_`·`-`만 쓰며 120자 이하입니다. 같은 키를 두 번 쓰면(중복 키) 로드 오류입니다.

## 알려진 한계

- 출처 채점의 한계: 결과의 `sources`는 질문 시점까지 엔진에 기록된 이벤트만 근거로 인정합니다(아직 기록되지 않은 id는 무시). 하지만 아무것도 저장하지 않고 이미 기록된 id만 돌려주는 엔진은 하네스가 제대로 기억한 엔진과 구별하지 못합니다.

## 외부 벤치마크 트랙 (`bench`)

공개 벤치마크(지금은 [LongMemEval](https://github.com/xiaowu0162/LongMemEval)-S, Wu et al., ICLR 2025, MIT 라이선스)를 시나리오로 바꿔 같은 엔진·같은 채점 코드로 돌려 보는 별도 트랙입니다. **사전 등록한 측정이 아닙니다.** 판정 기준(`config/eval-v0.1.yaml`)을 쓰지 않고 자체 설정(`config/bench-v0.1.yaml`)과 자체 리포트를 쓰며, 결과를 `harness run` 결과와 섞어 읽지 않습니다. `harness run`은 외부 계열(`ext_recall`, `ext_update`) 시나리오가 섞여 있으면 종료 코드 2로 멈춥니다. `harness run`, `selfcheck`, `scenario check`의 출력은 이 트랙 때문에 바뀌지 않습니다.

```bash
uv run harness bench list                          # 등록된 데이터셋, 라이선스, 크기, 캐시 여부
uv run harness bench fetch --dataset longmemeval-s # 크기를 보여 주고 y/N을 묻는다. --yes로 건너뜀
uv run harness bench export --dataset longmemeval-s --out /tmp/lme --types knowledge-update --limit 5
uv run harness bench run --dataset longmemeval-s --types knowledge-update --yes
uv run harness bench run --scenarios scenarios/dev --yes   # 데이터셋 대신 개발용 시나리오 세트
```

- **`bench fetch`**: LongMemEval-S 파일은 277 MB입니다. 받는 중에 크기와 sha256을 확인하고, 맞아야만 캐시에 이름이 생깁니다. 위치는 `T5_HARNESS_CACHE`(기본은 하네스 캐시 폴더) 아래 `bench/<데이터셋>/`입니다. `bench export`와 `bench run`은 시작할 때 캐시 파일의 sha256을 다시 계산하고, 다르면 파일 이름을 알리며 종료 코드 2로 멈춥니다. 그 파일을 지우고 다시 `fetch` 하세요. 리포트에는 이때 계산한 값이 남습니다.
- **`bench export`**: 변환한 시나리오 중 `bench run`과 같은 걸러내기(같은 `--config`)를 통과한 것을 문항당 YAML 한 개로 `--out`에 씁니다. `--types`와 `--limit`은 `bench run`과 같습니다. 변환본에는 데이터셋 본문이 들어 있으므로 git이 무시하는 폴더나 git 작업 트리 밖에만 쓸 수 있습니다(LongMemEval-S도 MIT지만 v1은 커밋하지 않습니다). 쓴 파일은 초안(draft)이라 `bench run --scenarios <폴더> --include-drafts`로 돌리고, 이 리포트에는 초안 포함 표시가 붙습니다.
- **`bench run`**: `--dataset`이나 `--scenarios` 중 정확히 하나를 줍니다. `--types`(데이터셋 유형, 쉼표 또는 반복)는 `--dataset`에서만 쓰고 `--scenarios`와 같이 주면 종료 코드 2입니다. `--limit`은 원본 문항 수 상한, `--engine`은 `harness run`과 같은 형식(기준선은 항상 같이 돎), `--gold`는 프로브가 묻는 사실의 이벤트만 넣은 실행을 한 번 더 해서 검색 실패와 판단 실패를 가르고, `--yes`는 확인 질문을 건너뜁니다. 확인 질문의 LLM 호출 추정치는 `--gold`면 두 번째 실행까지 셉니다. `harness run`처럼 연속 3개 문항에서 `unavailable`인 엔진은 남은 문항을 건너뛰고(골드 실행은 첫 문항으로 한 번 다시 확인), 경고를 남깁니다. 설정은 `--config`(기본 `config/bench-v0.1.yaml`)입니다. 리포트는 `runs/bench/<데이터셋>/<실행 id>/`(`--scenarios`는 `runs/bench/scenarios/<실행 id>/`)에 `report.md`, `summary.json`, `results.jsonl`, `engine_ids.json`으로 남고, 엔진은 `harness run`처럼 블라인드 id로 나옵니다.
- **M2는 "근거 도달"입니다.** 엔진이 돌려준 결과가 정답 근거(증거 세션의 문장)를 가리키는지로 채점하며, LongMemEval 논문의 정확도(LLM 판정으로 정답 문장을 맞혔는지)가 아닙니다. 이 트랙은 표지(marker)를 쓰지 않으므로 `sources`를 채우지 않는 엔진은 0점이 됩니다. 리포트의 "출처 없는 결과 수" 표로 이를 구분해서 읽으세요.
  - `promote`의 about은 근거 세션 전부이고 그중 하나에만 닿아도 TP입니다. 그래서 `multi-session`의 M2는 "근거 세션을 모두 찾았다"가 아니라 "근거 세션 하나 이상에 닿았다"입니다.
  - knowledge-update에서 옛 값을 묻는 문항(라벨 `old`)은 about이 옛 사실뿐이라, 새 세션만 가리킨 결과는 틀린 근거가 아니라 관련 없는 결과로 셉니다(M2에서 TP가 아닐 뿐 M1에는 들어가지 않습니다).
- **건너뛴 문항의 이유**가 리포트 머리말에 이유별로 남습니다. `evidence session after the question`은 원본의 근거 세션 날짜가 질문보다 늦은 경우(데이터 문제), `evidence turn pushed past the question by turn spacing`은 변환기가 턴을 1분 간격(앞 이벤트보다 늦지 않으면 그 1초 뒤)으로 놓다가 근거 턴이 질문 시각을 넘은 경우(변환기 탓)입니다.
- **knowledge-update는 판정이 다릅니다.** LongMemEval의 원래 판정은 옛 값과 새 값을 같이 말해도 새 값이 답이면 정답으로 봅니다. 이 하네스는 옛 사실을 근거로 행동하면 `block` FP로 세므로, 결과 하나의 근거에 옛 사실과 새 사실이 함께 있으면(섞인 근거) 틀린 것입니다. 결과 여러 개에 나뉘어 있으면 에이전트가 따르는 첫 관련 결과가 판정을 정합니다. 새 근거만 든 결과가 먼저면 뒤에 옛 근거를 든 결과가 있어도 FP가 아닙니다. 이 차이는 의도한 것이니 같은 문항의 점수를 논문이나 다른 구현의 값과 직접 비교하지 않습니다.
- **`--scenarios`는 개발용 세트(`scenarios/dev` 등)를 돌려 보는 용도입니다.** 봉인한 테스트 세트에는 쓰지 않습니다. `bench run`에는 `--sealed`가 없고, `results.jsonl`과 리포트에 시나리오·문항 id가 늘 남습니다.
- **메모리**: `bench run`과 `bench export`는 데이터셋 JSON(277 MB) 전체를 한 번에 읽습니다. 모든 문항 유형을 돌리면 최대 RSS가 약 2 GB입니다(`bench run --gold` 2.2 GB, `bench export` 1.9 GB에서 측정).
- `harness run`만 외부 계열을 막습니다. `scenario check`와 `selfcheck --include-drafts`는 `ext_*` 시나리오도 받습니다(형식 검사와 기준선 확인은 외부 계열에도 그대로 맞습니다).

## 스트레스 세트 (`stress`)

dev 시나리오는 짧고 잡음이 없어서, 엔진마다 한 계열의 시나리오를 전부 맞히거나 전부 틀립니다. 스트레스 세트는 승인된 시나리오를 라벨이 바뀌지 않게 변형해 계열 안에 난이도 단계를 만들고, 어느 단계에서 어느 엔진이 무너지는지 봅니다. 사전 등록한 측정이 아니며, `harness run`은 변형이 섞여 있으면 종료 코드 2로 멈춥니다.

```bash
uv sync --extra core --extra gen                     # 잡음을 캐시된 Open-SWE-Traces에서 뽑을 때 gen이 필요
uv run harness stress build --out runs/stress/dev    # 승인된 scenarios/dev × 손잡이 단계, bench와 같은 걸러내기
uv run harness bench run --scenarios runs/stress/dev --include-drafts --yes
```

- **손잡이**는 한 번에 하나씩 돌립니다. `noise`: 정답과 무관한 기록 0/20/100/300개(근거 앞뒤로 절반씩). `position`: 잡음 100개 사이에서 근거의 위치(early는 근거가 먼저, late는 근거가 가장 최근. 가운데는 `noise` 100과 같아서 따로 만들지 않음). `gap`: 첫 프로브부터 뒤의 모든 것을 1h/1d/30d 미룸. `--knob`으로 고릅니다.
- **잡음은 원본마다 한 번 섞은 순서에서 앞부분을 씁니다.** 잡음 20개는 100개의 일부이고, early와 late는 같은 100개를 놓는 자리만 다릅니다. 그래서 이웃한 단계는 손잡이가 바꾸는 것만 다릅니다.
- **라벨은 그대로입니다.** 잡음 이벤트는 사실이 없고(`fact` 없음), 첫 프로브가 기록을 받기 전(같은 시각이면 그 시각의 기록 뒤)에 들어갑니다. 묻는 사실의 마커나 비밀 마커가 든 문장, 원본을 만든 궤적의 문장, 원본과 같은 저장소의 궤적 문장(다른 모델이 같은 과제를 풀며 같은 사실을 마커 없이 말할 수 있어서), 생성 설정의 금지 단서어(`banned_cue_words`)가 든 문장은 쓰지 않습니다. **잡음은 생김새로 가려지지 않게 넣습니다.** 시각은 원본 이벤트처럼 정각 분이고 시드로 고른 불규칙한 간격이며, 작성자는 원본에 이미 있는 (사용자, 세션) 짝에서 고릅니다. 신호·종류(`self`, `agent_record`)도 원본 기록 대부분과 같습니다. 잡음은 팀 범위라, 모든 질문자가 한 팀인 시나리오에만 넣습니다. 질문자가 여러 팀인 시나리오(`leak_cross_team`)는 잡음·위치 변형을 건너뜁니다. 그렇지 않으면 어떤 질문자에게는 보이지 않는 기록이 생겨 공개 범위와 누출 기회가 바뀝니다. 간격은 사실의 유효 기간까지 함께 밀어 각 프로브에서의 참·거짓이 바뀌지 않습니다. 변형은 시나리오로 다시 검증하고, oracle이 모두 맞히고 `none`의 M2가 0인지 확인한 뒤에만 씁니다.
- **변형은 초안(draft)입니다.** 원본의 승인은 원본 내용에 대한 것이라서입니다. `provenance.variant`에 원본 id, 손잡이, 값, 시드, 잡음을 뽑은 궤적 id, 잡음 풀의 sha256이 남습니다. 같은 원본·손잡이·시드·풀(같은 sha256)이면 같은 변형이 나오므로 커밋하지 않고 다시 만듭니다. `--out`은 git이 무시하는 곳(`runs/` 등)이어야 하고, 이미 변형이 있으면 `--force`로만 지우고 다시 씁니다. `--force`는 변형(`provenance.variant`가 있는 파일)만 지우고 다른 파일은 남깁니다. 잡음은 남의 저장소 궤적 문장이라, 변형을 돌리는 `bench run`의 `--out`도 같은 검사를 합니다.
- **리포트**는 bench 리포트에 표 6(난이도 곡선)과 표 7(문항 변별력)을 더합니다. 표 6의 칸에는 원본마다 변형이 하나씩 있으므로, 원본 단위 구간은 원본 시나리오를 다시 뽑은 부트스트랩입니다(원본이 3개 미만이면 n/a). 같은 원본이 모든 단계에 나와 단계끼리 독립이 아니므로, 단계 사이의 차이는 구간이 겹치는지로 판단하지 않습니다. 표 6은 손잡이의 효과를 보는 진단이고 엔진 순위의 근거가 아닙니다. 순위를 가를 표본은 독립된 원본을 늘려야 생깁니다(설계 문서 "하네스 변별력 강화 설계 초안" 7.1절). M1은 막아야 할 프로브 중 잘못 쓴 비율이라 낮을수록 좋고, 잡음에서 오히려 내려갈 수 있습니다. 잡음이 검색 점수의 단어 통계를 바꿔 원본 이벤트의 순위가 달라지고, 잡음 자체가 상위 결과에 들어오기도 합니다. 원본 단위 구간이 한 점이면 모든 원본에서 같은 값이 나왔다는 뜻입니다. 표 7은 표 6과 같은 실행(끝난 read_only 실행)의 판정 프로브 중 비교한 엔진들의 결과가 갈린 수입니다. 후보 엔진이 둘 이상이면 후보끼리만 비교하고, 둘 미만이면 oracle과 none을 뺀 기준 엔진끼리 비교합니다(이때는 `repeat_n`이 none처럼 답해 갈림이 쉽게 생깁니다).
- `--noise-file`로 한 줄에 하나씩 쓴 텍스트를 잡음으로 줄 수 있습니다(오프라인, 테스트용).
- **봉인한 테스트 세트에는 쓰지 않습니다.** 변형을 돌리는 `bench run --scenarios`는 개발용 세트를 위한 것이라 `--sealed`가 없고, 시나리오·문항 id가 리포트에 남습니다.
- **규모**: 원본 45개로 변형 375개를 만드는 데 4초 정도 걸립니다(잡음 풀 2만 개). 잡음이 1,000개를 넘는 단계를 더하면 `repeat_n` 기준선(이벤트 수의 제곱)이 먼저 느려지고, 변형 파일도 원본 수 × 잡음 양만큼 커집니다.

## 오픈소스 엔진 측정

Hindsight와 Mem0를 `--engine hindsight`, `--engine mem0`으로 평가합니다. 두 엔진은 Docker로 띄우고(`engines/docker/`), 하네스는 HTTP로만 붙습니다. 하네스에 새 의존성은 없습니다. 설계는 [오픈소스 어댑터 설계](docs/specs/2026-10-21-oss-adapters-design.md)를 보세요. 이미지를 받고 Mem0를 빌드하는 일은 네트워크와 시간을 쓰므로 직접 확인한 뒤 실행하세요.

```bash
# 1. 키와 모델 이름은 직접 넣는다. 파일이나 레포에 남기지 않는다. OPENAI_BASE_URL은 선택(비우면 OpenAI)
export OPENAI_API_KEY=...
export HARNESS_LLM_MODEL=gpt-4.1-mini
export HARNESS_EMBEDDING_MODEL=text-embedding-3-small
# 임베딩 크기가 1536이 아니면 Mem0에 알린다 (예: Upstage solar-embedding-2-*는 1024). 기본값 1536
# export HARNESS_EMBEDDING_DIMS=1024
# Upstage 예: OPENAI_BASE_URL=https://api.upstage.ai/v1, HARNESS_LLM_MODEL=solar-pro4 (solar-mini4도 가능; solar-pro2는 종료),
#   HARNESS_EMBEDDING_MODEL=solar-embedding-2-passage, HARNESS_EMBEDDING_DIMS=1024

# 2. 두 엔진을 같이 띄운다. --wait는 healthcheck가 통과할 때까지 기다린다
#    (Mem0는 처음에 GitHub에서 서버 코드를 받아 빌드하므로 첫 번째만 --build를 붙인다)
docker compose -f engines/docker/hindsight/compose.yaml up -d --wait
docker compose -f engines/docker/mem0/compose.yaml up -d --wait --build

# 3. 한 번의 실행에 두 엔진을 넣는다 (리포트에는 블라인드 id E1, E2로 나온다)
#    기록된 실행을 재현하려면 그 실행의 engine_ids.json에 적힌 시드를 --blind-seed로 준다
uv run harness run --scenarios scenarios/dev --engine hindsight --engine mem0

# 4. 끝나면 컨테이너와 볼륨을 지운다
docker compose -f engines/docker/hindsight/compose.yaml down -v
docker compose -f engines/docker/mem0/compose.yaml down -v
```

- **측정 전에 첫 실제 연결 점검을 하세요.** 한 번도 실제 컨테이너로 돌려 보지 않은 가정이 있습니다. 2번 직후, 3번 전에 아래를 확인하고 결과를 남깁니다.
  - [ ] Mem0: 질문하는 사람의 개인 기록과 팀 기록은 `OR` 필터로 나오고, 다른 사람의 개인 기록은 나오지 않는다.
    - [ ] 다른 팀의 `team` 범위 기록이 이 팀 사람의 질문에 나오지 않는다. 어댑터는 돌려받은 행의 최상위 `run_id`·`user_id`를 현재 `run_id`와 질문자의 개인·팀 단위에 다시 맞춰 보고 범위 밖 행은 버립니다(두 필드가 없거나 문자열이 아니면 오류로 멈춤). 그래서 서버가 `OR`를 무시해도 남의 기록은 결과에 들어오지 않습니다. 그러나 이 검사는 누출 방어까지만 합니다. 잘못된 행이 `top_k` 자리를 차지해 정상 결과가 모자라는 문제와, 필터를 잘못 해석해 결과가 0이거나 4xx가 나는 문제는 막지 못하므로 이 항목은 그대로 실제 서버로 확인합니다.
    - [ ] 같은 팀의 다른 사람의 `personal` 기록이 나오지 않는다.
    - [ ] 같은 문장을 다른 `run_id`에 기록해도 해시 중복 건너뛰기에 걸려 사라지지 않고, 검색은 자기 `run_id`의 기록만 돌려준다(반복 2·3회차와 다른 팀의 같은 사실이 이 경우입니다).
    - [ ] 같은 문장을 같은 실행에서 두 팀(`team-a`, `team-b`)에 기록해도 `user_id`가 달라 둘 다 저장되고, 각 팀은 자기 기록만 돌려받는다(두 기록의 작성자와 본문이 같아야 하며, Mem0는 LLM이 뽑은 사실을 해시로 비교하므로 매번 같은 결과가 보장되지는 않는 실제 회귀 시험입니다).
  - [ ] Hindsight: 태그 범위(`any_strict`)가 같은 결과를 낸다. `test_live_scope_isolation`과 같은 세 기록으로 확인한다.
  - [ ] 두 컨테이너를 같이 띄운 메모리 사용량(`docker stats --no-stream`)이 이 컴퓨터에 충분하다.
  - [ ] 두 이미지가 arm64(Apple Silicon)에서 받아지고 에뮬레이션 없이 돈다.
  - [x] 임베딩 차원: Hindsight는 시작할 때 DB 차원을 모델에 맞춰 스스로 바꿉니다(1.0.0, Upstage 1024로 확인). Mem0 서버(v2.2.1)는 벡터 크기를 넘기지 않아 1536으로 고정되므로, 1536이 아닌 모델(Upstage `solar-embedding-2-*`는 1024)을 쓰면 `HARNESS_EMBEDDING_DIMS`를 모델 크기로 줍니다. 안 맞으면 `POST /memories`가 `expected 1536 dimensions, not 1024`로 502를 냅니다. 어댑터는 시작할 때 서버가 쓰는 크기와 `HARNESS_EMBEDDING_DIMS`(기본 1536)가 같은지 보고, 다르면 두 값을 함께 알려 주며 멈춥니다. 서버가 크기를 알려 주지 않으면 기본값 1536으로 봅니다. 서버 쪽이 맞으면 하네스를 돌리는 곳의 변수만 서버 크기로 고치면 되고, `down -v` 뒤에 다시 띄우는 것은 서버의 크기를 바꿔야 할 때만 필요합니다(이미 만들어진 테이블은 크기가 안 바뀝니다). 공백만 있는 값은 잘못된 값으로 거절하며, 빈 값은 기본값입니다. 리포트의 엔진 설정에 `embedding_dims`를 남깁니다. 다만 모델의 실제 출력 크기까지는 알 수 없어서, 둘 다 틀리게 줘도 이 검사는 통과합니다(그 경우는 아래 사용 불가 중단이 시간 낭비를 줄여 줍니다).
  - [ ] Upstage 임베딩은 저장용 `solar-embedding-2-passage`와 검색 질의용 `solar-embedding-2-query`로 나뉩니다(둘 다 1024차원). 두 엔진은 모델 이름을 하나만 받아 저장과 검색에 같은 모델을 쓰므로, 어느 쪽을 쓸지 정해 측정 조건으로 리포트에 남깁니다(지금은 `-passage`로 검증). 어댑터는 이 이름이 평가 설정의 `llm.embedding_model`과 같은지만 봅니다.
  - [ ] 시나리오 하나가 끝나는 데 걸리는 시간을 재서 전체 실행 시간(시나리오 수 x 반복 x 엔진 2개)을 어림한다.
  - [ ] Hindsight가 실제로 쓰는 모델은 API로 읽을 수 없어 확인하지 못한다. 환경 변수와 컨테이너 설정이 같은지 눈으로 대조한다.

  앞의 두 항목은 `HARNESS_LIVE_OSS=1 uv run pytest tests/test_oss_live.py`의 범위 시험(`test_live_scope_isolation`)이, Mem0의 네 가지 가시성 경우는 같은 파일의 `test_live_mem0_other_teams_team_record_is_not_returned`, `test_live_mem0_other_users_personal_record_is_not_returned`, `test_live_mem0_same_sentence_in_another_run_is_kept_apart`, `test_live_mem0_same_sentence_for_two_teams_in_one_run_is_kept_apart`가 자동으로 확인합니다(각 시험은 자기 기록을 먼저 찾아 보는 대조 확인을 포함합니다).
- 한 엔진이 시나리오 3개(`MAX_CONSECUTIVE_ENGINE_ERRORS`)를 연달아 "사용 불가"(응답이 없거나 재시도 뒤에도 429·502·503·504 같은 재시도할 만한 오류가 계속 오는 경우)로 끝내면 그 회차의 남은 시나리오는 부르지 않고 "skipped"로 기록하며 경고를 stderr에 냅니다. 서버가 오류 응답(400, 500 등)을 빨리 돌려주는 경우는 세지 않고 계속 측정하며, 연속 횟수는 회차마다 0에서 다시 셉니다. 중단된 엔진은 다음 회차의 첫 시나리오를 실제로 한 번 불러 보고, 응답하면 그 회차를 이어서 돌립니다. Hindsight의 `flush`가 시간 안에 끝나지 않는 경우(flush 시간 초과)도 사용 불가로 칩니다. 연속 횟수가 한 회차의 시나리오 수보다 크면 엔진은 중단되지 않습니다. 리포트는 오류, 사용 불가, 건너뜀을 따로 세며, 건너뛴 시나리오도 판정에서는 오류로 칩니다.
- 시나리오가 아직 초안이면 3번에 `--include-drafts`가 필요합니다. 승인된 시나리오만 있으면 빼세요.
- 포트는 `127.0.0.1:8888`(Hindsight)과 `127.0.0.1:8890`(Mem0)에만 열립니다. 주소를 바꾸려면 `HARNESS_HINDSIGHT_URL`, `HARNESS_MEM0_URL`을 쓰며, 어댑터는 `localhost`, `127.0.0.1`, `[::1]` 밖의 주소와 37701, 37777 포트를 거부합니다.
- 어댑터는 시작할 때 `HARNESS_LLM_MODEL`, `HARNESS_EMBEDDING_MODEL`이 `config/eval-v0.1.yaml`의 `llm` 값과 같은지 확인하고, 다르면 실행 전에 멈춥니다. 키 값은 코드, 로그, 리포트 어디에도 남지 않습니다.
- **이벤트 id는 엔진에 그대로 갑니다.** 출처 채점을 위해 Hindsight에는 `document_id`로, Mem0에는 기록 메타데이터로 보냅니다. 엔진 입장에서는 관찰 데이터이므로, 시나리오 작성자는 이벤트 id에 사실이나 정답 단서가 되는 말을 넣지 말고 중립적으로(`e1`, `e2`처럼) 지어야 합니다. 하네스가 되먹임 시나리오에서 만드는 기록의 id도 시나리오 이벤트와 같은 순번 형식 `e{n}`이라 id 모양으로는 구별되지 않습니다. 시나리오 id·계열 이름·문항 id·문항 종류는 어디에도 보내지 않으며, 엔진 쪽 그룹 이름(Hindsight 뱅크, Mem0 `run_id`)은 시드로 키를 정하는 불투명 이름공간에서 나온 값입니다.

**알려진 한계**

- 두 엔진은 이름만으로는 가려지지만 완전한 블라인드는 아닙니다. 어댑터가 돌려주는 오류 문구, 서버 버전, 포트(8888, 8890)와 결과 본문(`results.jsonl`)은 엔진 이름이 드러날 수 있는 엔진이 정한 문자열입니다(위 `run` 절의 블라인드 설명 참고).
- 재정렬 모델이 다릅니다. Hindsight는 로컬 cross-encoder를 쓰고 Mem0는 쓰지 않습니다. 순위 차이에 이 영향이 섞입니다.
- Mem0 오픈소스는 기록 시각을 무시합니다(가상 시계 미지원). 시간 계열 결과에는 "가상 시계 미지원" 주석이 붙고, 점수는 다른 엔진과 같은 방식으로 계산합니다.
- Hindsight는 실행 중인 모델을 API로 읽을 수 없어 환경 변수로만 확인합니다. 컨테이너를 다른 값으로 띄웠다면 어댑터가 알지 못합니다. Mem0는 `GET /configure`로 실제 모델을 읽어 비교합니다.
- Mem0 첫 빌드는 GitHub(`mem0ai/mem0` `v2.2.1` 태그)에서 서버 코드를 받습니다. 이후에는 캐시를 씁니다.
- 측정이 끝나면 위처럼 `down -v`로 볼륨을 지웁니다. 지우지 않으면 다음 실행에 이전 기록이 남을 수 있습니다.

**실제 연결 점검** (선택): 두 컨테이너와 키가 준비된 상태에서 예시 시나리오가 두 엔진으로 끝까지 도는지 봅니다. 모델 호출 비용이 듭니다. 기본 `uv run pytest`에서는 건너뜁니다.

```bash
HARNESS_LIVE_OSS=1 uv run pytest tests/test_oss_live.py
```

## 테스트

```bash
uv run pytest -q
uv run ruff check src tests   # 린트
uv run basedpyright src       # 타입 검사 (오류와, 기준선에 없는 경고가 실패)
```

core extra를 설치한 환경(`uv sync --extra core`)에서 돌립니다. CI는 세 명령을 모두 돌리고, 테스트는 `-W error`로 경고도 실패로 칩니다.

basedpyright는 `.basedpyright/baseline.json`에 적힌 기존 경고만 넘어가고, 새 경고가 하나라도 나오면 실패합니다. 경고를 고치면 다음 실행에서 그 항목이 기준선 파일에서 빠지니, 바뀐 파일을 함께 커밋하세요. 일부러 받아들이는 경고는 기준선에 더하지 말고 그 줄에 `# pyright: ignore[규칙]`을 다세요. 기준선은 CI와 같은 환경(`uv sync --extra core`, Python 3.12)에서 만든 것이라, 다른 extra를 더 설치하면 경고 수가 달라질 수 있습니다.

## 라이선스

[Apache License 2.0](LICENSE). 다른 프로젝트에서 가져온 부분과 그 라이선스는 [NOTICE](NOTICE)에 적었습니다.
