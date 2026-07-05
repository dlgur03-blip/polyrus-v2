"""UserPromptSubmit 이해검증 훅 — 침묵/주입/합의/재귀가드/fail-open."""
from __future__ import annotations

import pytest

from polyrus.adapters.claude_code.understand_hook import (
    _RECURSION_ENV,
    UnderstandDecider,
    UnderstandResult,
    has_task_intent,
    run_understand,
)


class ScriptedModel:
    """호출마다 미리 정한 응답을 돌려주는 더미(네트워크 0). Exception이면 raise."""

    def __init__(self, responses: list[object]) -> None:
        self.responses = list(responses)
        self.calls = 0

    def complete(self, prompt: str, *, system=None, model=None, temperature=None) -> str:
        r = self.responses[self.calls % len(self.responses)]
        self.calls += 1
        if isinstance(r, Exception):
            raise r
        return str(r)


_TASK = "사용자 인증 기능을 구현해줘 로그인 포함"  # 작업 의도 + 충분한 길이
_HIGH = '{"interpretation":"인증 기능을 구현한다","assumptions":["세션은 JWT"],"confidence":0.9}'
_DIV1 = '{"interpretation":"로그인 폼 UI를 만든다","assumptions":[],"confidence":0.85}'
_DIV2 = '{"interpretation":"백엔드 인증 API를 만든다","assumptions":[],"confidence":0.85}'
_LOW = '{"interpretation":"인증 기능을 구현한다","assumptions":[],"confidence":0.3}'


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(_RECURSION_ENV, raising=False)
    monkeypatch.delenv("POLYRUS_UNDERSTAND", raising=False)
    # 이 파일은 LLM 이해검증(폴백 경로)을 검증한다 — 4분면 게이트는 test_quadrant_gate.py 담당.
    monkeypatch.setenv("POLYRUS_QUADRANT", "0")
    yield


# ── 침묵(끼어들지 않음) ──────────────────────────────────────────────────────
def test_silent_on_greeting() -> None:
    model = ScriptedModel([_HIGH])
    res = UnderstandDecider(model).decide({"prompt": "안녕"})
    assert not res.inject and model.calls == 0  # LLM 호출조차 안 함


def test_silent_on_short_even_if_intent() -> None:
    res = UnderstandDecider(ScriptedModel([_HIGH])).decide({"prompt": "고쳐"})
    assert not res.inject


def test_silent_on_non_task_prompt() -> None:
    prompt = "회의가 오후 세시에 잡혔다고 방금 전해 들었어요 참고만 해주세요"
    assert not has_task_intent(prompt)
    res = UnderstandDecider(ScriptedModel([_HIGH])).decide({"prompt": prompt})
    assert not res.inject


def test_silent_on_consensus() -> None:
    # 두 팔이 같은 해석·높은 확신 → 모호하지 않음 → 조용히 진행.
    model = ScriptedModel([_HIGH, _HIGH])
    res = UnderstandDecider(model, k=2).decide({"prompt": _TASK})
    assert not res.inject and model.calls == 2


# ── 주입(가정 표면화, 비차단) ────────────────────────────────────────────────
def test_inject_on_divergent_interpretations() -> None:
    model = ScriptedModel([_DIV1, _DIV2])
    res = UnderstandDecider(model, k=2).decide({"prompt": _TASK})
    assert res.inject
    out = res.as_hook_output()
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    ctx = out["hookSpecificOutput"]["additionalContext"]
    assert "이해검증" in ctx and "아니면 고쳐" in ctx


def test_inject_on_low_confidence() -> None:
    model = ScriptedModel([_LOW, _LOW])
    res = UnderstandDecider(model, k=2).decide({"prompt": _TASK})
    assert res.inject


# ── 출력 스키마 ──────────────────────────────────────────────────────────────
def test_silent_output_is_empty_object() -> None:
    assert UnderstandResult(False, "x").as_hook_output() == {}


# ── run_understand: 재귀가드 / 비활성 / fail-open ────────────────────────────
def test_recursion_guard_returns_empty(monkeypatch) -> None:
    monkeypatch.setenv(_RECURSION_ENV, "1")
    model = ScriptedModel([_DIV1, _DIV2])
    out = run_understand({"prompt": _TASK}, UnderstandDecider(model, k=2))
    assert out == {} and model.calls == 0  # 모델 안 부름


def test_disabled_via_env(monkeypatch) -> None:
    monkeypatch.setenv("POLYRUS_UNDERSTAND", "0")
    model = ScriptedModel([_DIV1, _DIV2])
    out = run_understand({"prompt": _TASK}, UnderstandDecider(model, k=2))
    assert out == {} and model.calls == 0


def test_sets_recursion_guard_for_children(monkeypatch) -> None:
    import os

    model = ScriptedModel([_HIGH, _HIGH])
    run_understand({"prompt": _TASK}, UnderstandDecider(model, k=2))
    assert os.environ.get(_RECURSION_ENV) == "1"  # 자식 claude가 상속 → 중첩 차단


def test_fail_open_on_model_error() -> None:
    model = ScriptedModel([RuntimeError("LLM 다운")])
    out = run_understand({"prompt": _TASK}, UnderstandDecider(model, k=1))
    assert out == {}  # 예외를 삼키고 그대로 진행(세션 안 깨짐)


def test_inject_through_run_understand() -> None:
    model = ScriptedModel([_DIV1, _DIV2])
    out = run_understand({"prompt": _TASK}, UnderstandDecider(model, k=2))
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
