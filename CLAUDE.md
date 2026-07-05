# CLAUDE.md — Polyrus (v2, 하네스 전용)

> 이 파일은 Claude Code가 자동으로 읽는 프로젝트 지침서입니다. 이어서 구현할 때 **가장 먼저** 읽으세요.

## 미션

Polyrus는 최고급 모델 파워유저를 위한 **검증된 비-패스(No-Pass) 하니스**다. 자율성·메모리가 아니라
*신뢰성*으로 경쟁한다: 사안의 진실값에 따라 반박하고, 작업을 회피·중도포기하지 않으며,
검증 없이 완료를 선언하지 않는다.

## 단 하나의 핵심 아이디어

기존 에이전트 루프(Claude Code 포함)는 **모델이 "끝"이라고 선언하면** 종료된다. 이것이
조기종료/패스 실패(=아부의 한 형태)의 근원이다. Polyrus는 종료 조건을 뒤집는다:

> 완료는 모델의 주장이 아니라 **검증기 뱅크의 판정**이다.

이 한 가지가 전체 설계를 끌고 간다. 코드를 쓸 때 항상 이 불변식을 지켜라.

## 배포 폼팩터 (Wrap-First, Claude Code 전용)

새 에이전트 루프를 짜지 마라 — **기존 Claude Code를 감싼다.** 두 훅으로 집행한다:

- **Stop 훅** (`adapters/claude_code/stop_hook.py` + `auto.py`) — 완료검증. 모델이 "끝" 선언 시
  검증기 뱅크로 판정, 미통과면 `{"decision":"block","reason":...}`로 되돌려 이어가게 한다.
- **UserPromptSubmit 훅** (`adapters/claude_code/understand_hook.py`) — 이해검증(§5.5). 요청이
  모호하면 `additionalContext`로 "이렇게 이해했다 — 아니면 고쳐줘"를 주입한다(비차단).

두 훅 모두 **fail-open**: 미설치·오류·타임아웃이면 빈 출력 = 사용자 세션을 막지 않는다.

## 루프 불변식 (No-Pass 코어, `harness.py`)

```
while not all_items_verified():
    item = ledger.next_open_item()
    best = arms.generate/select(item)                # 병렬 팔(코어)
    verdict = verifiers.run(best, item.dod)          # 검증기 뱅크 T1–T4
    if verdict.passed:      ledger.close(item, verdict)
    elif retries_left:      arms.diversify(item)     # M4 다양화 재시도
    else:                   escalation.raise_to_human(item)  # M3: 포기 대신 에스컬레이션
# 종료: 전 항목 검증완료 / 명시적 에스컬레이션 / 예산경계-에스컬레이션. '조용한 패스' 없음.
```

순수 코어는 `harness.Harness`(I/O 가정 0). Stop-hook 어댑터는 매 Stop마다 *단일 검증 패스*만 돈다
(호스트가 재시도 루프를 돔). 예산 소진은 `escalation`으로 라우팅(No-Silent-Stop).

## 아키텍처 맵

- `harness.py` — No-Pass 오케스트레이터(순수 코어). **(핵심)**
- `types.py` — 공유 타입/프로토콜(AgentAdapter·ModelClient·VerifierResult). **여기부터 읽어라.**
- `adapters/claude_code/` — Claude Code 경계:
  - `stop_hook.py` — task.json 기반 완료검증 · `auto.py` — 무설정 자동검증(변명/promise 가드 포함)
  - `understand_hook.py` — 이해검증(UserPromptSubmit) · `task_file.py` — task.json 로더
  - `quadrant.py` — **4분면 게이트**(기본 ON, `POLYRUS_QUADRANT=0`으로 폴백): 트리아지(조회성→앱 리다이렉트, 생성형≠대화형) + 작업이면 unknown 4분면(kk/ku/uk/uu)을 채우기 전 행동 금지. LLM 호출 0(결정적).
- `understanding.py` — 이해검증 코어(해석 팔 → 갈림/확신 → 회복 가능한 가정).
- `verifiers/` — 검증 뱅크(**진짜 해자**):
  - `base.py`(계약 먼저) · `registry.py`(주장→검증기 라우팅, `default_code_bank`)
  - `code/`(T1 실행·뮤테이션 / T2 차등 / T3 API존재 / T4 적대)
  - `plan/responsiveness.py`(변명/promise/응답성) · `retrieval/citation.py`(T3 출처)
- `dod.py` — DoD 생성(스펙→동결 수용 테스트) · `ledger.py` — 완료 원장(+코퍼스 emit)
- `budget.py` — 예산 봉투·막힘 감지 · `escalation.py`·`gates.py` — M3 에스컬레이션/게이트
- `sandbox.py` — 실행 샌드박스 · `models.py` — 모델 비종속 클라이언트(Anthropic/OpenAI/Ollama/CLI/폴백)
- `secrets.py` — 로컬 우선 자격증명(6.3) · `calibration.py` — 검증기 보정
- `eval.py`+`frame.py` — PRB 벤치마크(정직성 측정) · `examples/prb/` 시드
- `notify/telegram.py` — 예산소진 폰 알림 · `shadow.py` — 게이트 효과·과발화 측정 · `humanize.py` — 실패를 사람 말로
- `preflight.py` — 초보자 온보딩(도구 부재 친절 안내) · `core/` — arms/coordinator/context

## 컨벤션

- Python 3.11+. public 함수 타입힌트. 파일 상단 `from __future__ import annotations`.
- 검증기는 `Verifier` 프로토콜(`verifiers/base.py`)을 구현하고 `VerifierBank`에 등록.
- 검증기는 **생성기와 독립**. 가능하면 비-LLM 오라클(컴파일러/런타임/정적분석)을 써라.
- 외부 명령은 반드시 `Sandbox`를 통해(직접 `subprocess` 금지). 셸 인젝션/경로 탈출 주의.
- 린트 `ruff`, 테스트 `pytest`.

## No-Pass 규칙 (너 자신에게도 적용)

1. 빈 구현을 '완료'라 하지 마라(`raise NotImplementedError` + `# TODO`).
2. 테스트로 완료를 증명하라(`pytest` 빨간 채로 "됐다" 금지).
3. 막히면 회피 말고 에스컬레이션(구체적 질문을 남겨라).
4. 할루시네이트하지 마라(부르는 API 실재 확인 — T3가 잡는 바로 그 실패).

## 실행

```bash
pip install -e ".[dev]"
pytest -q
python examples/hallucinated_api_caught.py   # 필살 데모: 환각 API 차단(실행 없이)
python examples/verified_code_task.py        # No-Pass 루프 엔드투엔드
```
