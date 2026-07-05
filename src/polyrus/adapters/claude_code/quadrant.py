"""4분면(unknown) 게이트 — "지도는 영토가 아니다".

Thariq(Claude Code 팀)의 unknown 4분면을 UserPromptSubmit에서 집행한다:
작업 요청이면 착수 전에 네 칸(known knowns / known unknowns / unknown knowns /
unknown unknowns)을 **명시적으로 채우는 프로토콜**을 주입하고, 채워지기 전에는
도구 실행을 시작하지 못하게 지시한다.

트리아지가 먼저다 — Polyrus가 감싼 환경은 **생성형(작업) AI지 대화형 비서가 아니다.**
날씨·뉴스·주가 같은 실시간 조회성 질문은 4분면을 채울 대상이 아니라, 전용 앱/검색으로
리다이렉트한다. (예외를 두는 비례 게이트보다, 범위 자체를 자르는 쪽이 안정적이다.)

원칙(understand_hook과 동일):
  - 순수 함수 + 정규식 분류 — LLM 호출 0, 결정적, 빠름. 실제 4분면 해소는
    메인 루프의 Claude가 주입된 프로토콜을 따라 수행한다.
  - fail-open: 분류 불가·오류면 침묵(빈 출력)으로 사용자 세션을 막지 않는다.

env 노브:
  POLYRUS_QUADRANT=0  → 이 게이트 비활성(기존 이해검증 LLM 흐름으로 폴백).
"""
from __future__ import annotations

import re

# ── 트리아지 분류 ──────────────────────────────────────────────────────────
# 실시간/조회성 신호: 이 환경(생성형 하네스) 밖의 일 — 앱/검색으로 보낸다.
_LOOKUP = re.compile(
    r"날씨|기온|미세\s*먼지|뉴스|주가|환율|코스피|비트코인|시세|스코어|경기\s*결과|"
    r"몇\s*시|지금\s*시간|운세|로또|맛집|길\s*찾|버스|지하철|배송\s*조회|영업\s*시간|"
    r"weather|forecast|news|stock\s*price|exchange\s*rate|what\s*time",
    re.IGNORECASE,
)

# 작업(생성) 신호 — understand_hook._TASK_INTENT와 같은 계열(중복 유지: 순환 의존 방지).
_TASK = re.compile(
    r"구현|만들|짜(줘|라)|작성|고쳐|수정|버그|리팩터|설계|분석|추가|개선|정리|바꿔|배포|테스트|"
    r"implement|build|create|fix|refactor|design|analy|add|write|debug|improve|change|deploy|test",
    re.IGNORECASE,
)

TRIAGE_LOOKUP = "lookup"
TRIAGE_TASK = "task"
TRIAGE_OTHER = "other"


def triage(prompt: str) -> str:
    """조회성이 작업 신호보다 우선 — "오늘 날씨 알려주는 앱 만들어줘"처럼 둘 다 있으면
    작업으로 본다(만들다=생성). 순수 조회만 lookup."""
    if _TASK.search(prompt):
        return TRIAGE_TASK
    if _LOOKUP.search(prompt):
        return TRIAGE_LOOKUP
    return TRIAGE_OTHER


# ── 주입 컨텍스트 ──────────────────────────────────────────────────────────

def redirect_context() -> str:
    """조회성 질문 → 생성형/대화형 구분을 알리고 앱으로 보낸다. 조회 대행 금지."""
    return (
        "[Polyrus 트리아지] 이 요청은 작업(생성) 요청이 아니라 실시간 조회성 질문으로 보입니다.\n"
        "이 환경은 생성형(작업) AI입니다 — 파일을 만들고 코드를 고치는 곳이지, 실시간 정보 비서가 아닙니다.\n"
        "사용자에게 정중히 안내하세요: 실시간 정보(날씨·뉴스·주가 등)는 전용 앱이나 검색이 더 정확하고 빠릅니다.\n"
        "조회를 대행하지 말고, 대신 이 환경에서 할 수 있는 '작업' 예시를 한 줄로 제안하세요."
    )


def quadrant_context() -> str:
    """작업 요청 → 4분면을 채우기 전 행동 금지 프로토콜. 빈 칸도 '없음'으로 명시해야 채운 것."""
    return (
        "[Polyrus 4분면 게이트] 이 요청은 작업입니다. 파일 수정·명령 실행 등 어떤 행동도 시작하기 전에,\n"
        "아래 네 칸을 먼저 채워 사용자에게 보여주고 확인을 받으세요. 네 칸이 모두 명시되기 전에는 행동을 시작하지 마세요.\n"
        "해당 없음이면 반드시 '없음'이라고 적으세요 — 침묵은 채운 게 아닙니다.\n"
        "① 아는 것(known knowns): 요청에 명시된 목표·조건을 한 줄로 요약.\n"
        "② 안 정한 것(known unknowns): 결정이 필요한 항목을 찾아 **한 번에 하나씩만** 질문 —\n"
        "   답에 따라 설계가 바뀌는 질문부터. (여러 질문을 폼처럼 한꺼번에 던지지 말 것.)\n"
        "③ 당연해서 안 적은 것(unknown knowns): 사용자가 당연시했을 가정을 추려\n"
        "   'O/X로만 답해 주세요' 목록으로 제시. (예: 기존 스타일 유지? 데이터는 보존?)\n"
        "④ 고려 못 한 것(unknown unknowns): 사각지대 훑기 — 코드베이스·문서를 먼저 뒤져서\n"
        "   사용자가 놓쳤을 함정·과거 시도·엣지케이스 후보를 보고. (사용자에게 '모르는 걸 말하라' 요구 금지 —\n"
        "   후보는 네가 찾아서 제시한다.)"
    )
