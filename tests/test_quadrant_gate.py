"""4분면 게이트 — 트리아지(조회/작업/기타)·주입 내용·폴백·fail-open. LLM 호출 0."""
from __future__ import annotations

import pytest

from polyrus.adapters.claude_code.quadrant import (
    TRIAGE_LOOKUP,
    TRIAGE_OTHER,
    TRIAGE_TASK,
    quadrant_context,
    redirect_context,
    triage,
)
from polyrus.adapters.claude_code.understand_hook import (
    _RECURSION_ENV,
    UnderstandDecider,
    run_understand,
)


class NeverCalledModel:
    """4분면 게이트는 LLM을 부르면 안 된다 — 불리면 즉시 실패."""

    def complete(self, prompt: str, *, system=None, model=None, temperature=None) -> str:
        raise AssertionError("quadrant gate must not call the model")


class ScriptedModel:
    def __init__(self, responses: list[object]) -> None:
        self.responses = list(responses)
        self.calls = 0

    def complete(self, prompt: str, *, system=None, model=None, temperature=None) -> str:
        r = self.responses[self.calls % len(self.responses)]
        self.calls += 1
        if isinstance(r, Exception):
            raise r
        return str(r)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(_RECURSION_ENV, raising=False)
    monkeypatch.delenv("POLYRUS_UNDERSTAND", raising=False)
    monkeypatch.delenv("POLYRUS_QUADRANT", raising=False)


# ── 트리아지 분류 ──────────────────────────────────────────────────────────

def test_triage_weather_is_lookup():
    assert triage("오늘 서울 날씨 어때?") == TRIAGE_LOOKUP


def test_triage_news_stock_is_lookup():
    assert triage("삼성전자 주가 알려줘") == TRIAGE_LOOKUP
    assert triage("지금 몇 시야") == TRIAGE_LOOKUP


def test_triage_task_wins_over_lookup_words():
    # "날씨"가 있어도 '만들다'가 있으면 생성 작업이다.
    assert triage("오늘 날씨 알려주는 앱을 만들어줘") == TRIAGE_TASK


def test_triage_implement_is_task():
    assert triage("사용자 인증 기능을 구현해줘 로그인 포함") == TRIAGE_TASK


def test_triage_greeting_is_other():
    assert triage("안녕하세요") == TRIAGE_OTHER


# ── decide: 주입 내용 ──────────────────────────────────────────────────────

def test_lookup_injects_redirect_even_when_short():
    d = UnderstandDecider(NeverCalledModel())
    r = d.decide({"prompt": "오늘 날씨?"})  # min_len(16)보다 짧아도 리다이렉트
    assert r.inject
    assert "트리아지" in r.context
    assert "생성형" in r.context


def test_task_injects_quadrant_protocol():
    d = UnderstandDecider(NeverCalledModel())
    r = d.decide({"prompt": "사용자 인증 기능을 구현해줘 로그인 포함"})
    assert r.inject
    assert "4분면" in r.context
    for marker in ("①", "②", "③", "④"):
        assert marker in r.context
    assert "한 번에 하나씩" in r.context  # 인터뷰 원칙
    assert "행동을 시작하지 마세요" in r.context  # 사전 게이트


def test_short_non_task_stays_silent():
    d = UnderstandDecider(NeverCalledModel())
    r = d.decide({"prompt": "안녕하세요"})
    assert not r.inject


def test_quadrant_never_calls_model():
    # NeverCalledModel이 예외를 안 냈다는 것 자체가 증명이지만, 명시적으로 한 번 더.
    d = UnderstandDecider(NeverCalledModel())
    d.decide({"prompt": "이 버그 고쳐줘 로그인이 깨졌어"})


# ── 폴백/노브 ──────────────────────────────────────────────────────────────

def test_quadrant_off_falls_back_to_llm_understanding(monkeypatch):
    monkeypatch.setenv("POLYRUS_QUADRANT", "0")
    high = '{"interpretation":"인증 구현","assumptions":[],"confidence":0.9}'
    m = ScriptedModel([high, high])
    d = UnderstandDecider(m, k=2)
    r = d.decide({"prompt": "사용자 인증 기능을 구현해줘 로그인 포함"})
    assert m.calls > 0  # 폴백에선 LLM 흐름이 돈다
    assert not r.inject  # 해석 합의 → 침묵


def test_fail_open_on_recursion_guard(monkeypatch):
    monkeypatch.setenv(_RECURSION_ENV, "1")
    out = run_understand({"prompt": "버그 고쳐줘 어서 빨리 지금 당장"}, UnderstandDecider(NeverCalledModel()))
    assert out == {}


def test_hook_output_schema_for_task():
    d = UnderstandDecider(NeverCalledModel())
    out = run_understand({"prompt": "사용자 인증 기능을 구현해줘 로그인 포함"}, d)
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "4분면" in out["hookSpecificOutput"]["additionalContext"]


# ── 컨텍스트 텍스트 계약 ────────────────────────────────────────────────────

def test_redirect_context_forbids_proxy_lookup():
    assert "조회를 대행하지" in redirect_context()


def test_quadrant_context_requires_explicit_none():
    assert "없음" in quadrant_context()
