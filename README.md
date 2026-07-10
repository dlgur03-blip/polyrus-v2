# Polyrus

**Claude Code용 검증된 비-패스(No-Pass) 하니스.** 최고급 모델 파워유저를 위한 신뢰성 레이어.

> 기존 에이전트 루프는 *모델이 "끝"이라고 선언하면* 종료된다.
> Polyrus는 **검증기가 "통과"라고 판정할 때만** 종료한다.

이 한 줄이 전부다. Polyrus는 별도 에이전트가 아니라 **Claude Code를 감싼다**(wrap-first).
PyPI 배포 이름은 `polyrus-agent`(import는 `polyrus`).

---

## 왜 만들었나 — 아부(영합) 제거

LLM은 사용자의 말투·확신에 맞춰주려는 경향이 있다. 그 결과가 두 가지 실패로 나타난다:

1. **완료 거짓말** — 실제로는 미완성인데 "다 됐습니다"라고 선언(조기종료·환각·변명·"하겠습니다"만 하고 안 함).
2. **틀린 질문에 답하기** — 요청을 오해한 채 자신 있게 엉뚱한 걸 구현.

Polyrus는 이 둘을 *프롬프트 부탁*이 아니라 **훅으로 집행**한다. Claude Code에 두 훅을 건다:

| 훅 | 언제 | 무엇을 |
| --- | --- | --- |
| **Stop** (완료검증) | 모델이 "끝" 선언 시 | 검증기 뱅크로 판정 — 미통과면 `block` + "빠진 것" 재주입 → 이어서 고침 |
| **UserPromptSubmit** (이해검증) | 사용자가 요청할 때 | 해석이 갈리면 진행 전 "이렇게 이해했다 — 아니면 고쳐줘"로 가정 표면화(비차단) |

### 정직한 한계
- **결정적으로 잡는 것**: 코드의 조기종료·환각 API·변명/회피·"말만 하고 안 함".
- **간접적으로 줄이는 것**: 요청 오해(이해검증으로 앞단에서).
- **잡지 못하는 것**: 순수 대화형 아부(사용자 의견에 그냥 동의) — 코드 오라클의 영역 밖이다. 과장하지 않는다.

---

## 빠른 시작 — 두 줄

```bash
pip install git+https://github.com/dlgur03-blip/polyrus-v2.git
polyrus connect          # Claude Code에 두 훅(완료검증 + 이해검증) 등록
```

끝. 이제 Claude Code로 코드 작업을 하면 Polyrus가 '끝' 선언을 자동 검증하고,
모호한 요청은 진행 전 가정을 표면화한다.

- **API 키 불요.** 네 `claude` 계정 로그인 그대로 사용(`claude -p`).
- 미리보기 `polyrus connect --dry-run` · 해제 `polyrus unwrap claude` · 상태 `polyrus status`.
- 이해검증만 빼려면 `polyrus connect --no-understand`.

### 🤖 Claude Code에게 시키면 자동 설치
> "이 깃헙 레포 설치하고 연결해줘: `https://github.com/dlgur03-blip/polyrus-v2`"

→ `pip install git+…` → `polyrus connect` 까지 알아서 함(이 README가 곧 설치 스펙).

---


## Codex CLI 지원

Codex에는 Claude Code의 Stop 훅 같은 강제 장치가 없어, **규약(AGENTS.md) 방식**으로 겁니다:

```bash
polyrus wrap codex     # ~/.codex/AGENTS.md 에 Polyrus 규약 병합 (--project 는 ./AGENTS.md)
polyrus unwrap codex   # 제거
```

규약: ①완료 선언 전 실제 실행 증거 첨부(실패 시 "완료" 금지) ②모호한 요청은 해석 가정 표면화 ③아부 금지.
`polyrus connect` 실행 시 Codex CLI가 감지되면 자동으로 함께 등록됩니다.
강제 집행이 필요하면 Claude Code + `polyrus connect` 조합을 권장합니다.

## 허용 권한 자동 등록

`polyrus connect`는 훅과 함께 **안전한 허용 권한 셋 19개**(읽기·클론·설치·빌드·테스트)를
`settings.json`의 `permissions.allow`에 병합합니다 — 초보자가 권한 확인 프롬프트에 갇히지 않도록.
파괴적 명령(rm, 강제 push, 시스템 변경)은 절대 포함하지 않습니다. 제외: `--no-permissions`.

## 30초 데모 — 환각 API를 실행 없이 잡는다

```bash
python examples/hallucinated_api_caught.py
```

```
❌ 모델이 낸 '완료' 코드: FAIL — 환각/미존재 심볼: 'math.quick_sqrt' 없음 (환각 API)
   → Stop-hook이라면 여기서 block + '그 API 없다, 계속 고쳐라' 재주입.
✅ 수정 후 코드: PASS — 참조 심볼 전부 존재 확인
   → 검증 통과 → 그제서야 완료 허용.
```

T3 검증기는 코드를 *돌리지 않고* importlib로 심볼 존재를 대조한다 — 모델 기억이 아니라 설치된 패키지에.

전체 No-Pass 루프(검증 거부 → 막힘 감지 → 에스컬레이션)는 `python examples/verified_code_task.py`.

---

## 작동 (Stop-hook)

```
Claude "끝" → [polyrus-stop-hook] 검증기 뱅크 대조
   통과   → {} 종료 허용
   미통과 → block + "빠진 항목 X" 재주입 → Claude가 이어서 수정
   예산소진 → 종료 허용 + 📱 텔레그램 핑(사람 결정, 선택)
```

무설정 자동 검증: 요청에서 합격 기준을 자동 생성해 검증한다(task.json 불요). 일반 대화·검증 불가·통과는 조용히 넘어간다(잔소리 금지). `.polyrus/task.json`으로 동결 수용 테스트를 명시할 수도 있다(`polyrus init`).

## 검증 티어
- **T1 실행 진실(강)** — ruff + pytest, 결정적 무-LLM 오라클.
- **T3 출처대조(중)** — AST + importlib로 환각 API 차단.
- **완료 게이트** — 변명/회피(`completion_excuse`) + "말만 하고 안 함"(`promise_without_action`) 차단.
- (T2 교차검산 / T4 적대 / 뮤테이션은 `full_code_bank`에.)

## 텔레그램 알림 (선택)
```bash
export POLYRUS_TELEGRAM_TOKEN=...   export POLYRUS_TELEGRAM_CHAT_ID=...
```
자율 실행 중 예산 소진으로 막히면 폰으로 핑. 토큰은 코드/로그에 안 들어간다(로컬-우선).

## 노브
- `POLYRUS_UNDERSTAND=0` — 이해검증 훅 끄기.
- `POLYRUS_UNDERSTAND_K=<n>` — 해석 팔 수(기본 2, 크면 정확·느림).

## 문서
- `CLAUDE.md` — 아키텍처·컨벤션·시작점
- `DESIGN.md` — 검증기 뱅크·No-Pass 루프·이해검증
- `SECURITY.md` — 로컬 우선 자격증명·면책

MIT.
