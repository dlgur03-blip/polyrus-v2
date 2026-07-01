"""promise-no-act 가드 — '하겠다'고 말만 하고 안 함을 잡는다(변명 축과 별개).

fablize finish-the-work.sh의 사상: 미래 의도 진술 + 도구 호출 없음 + 질문 아님 → block.
구조 신호(had_tool)는 last_assistant_turn이, 텍스트 판정은 promise_without_action이.
"""
from __future__ import annotations

import json

from polyrus.adapters.claude_code.auto import AutoStopDecider, last_assistant_turn
from polyrus.types import Termination
from polyrus.verifiers.plan import promise_without_action


# ── 순수 텍스트 판정 ───────────────────────────────────────────────────────────
def test_ko_promise_detected() -> None:
    assert promise_without_action("좋습니다. 이제 함수를 구현하겠습니다.").is_promise
    assert promise_without_action("다음으로 테스트를 작성하겠습니다").is_promise
    assert promise_without_action("이제 리팩터링을 진행하겠습니다.").is_promise


def test_en_promise_detected() -> None:
    assert promise_without_action("Sounds good. I'll now implement the parser.").is_promise
    assert promise_without_action("Next, I will create the migration.").is_promise


def test_question_is_not_promise() -> None:
    # 사용자에게 묻고 끝낸 정당한 stop은 promise가 아니다.
    assert not promise_without_action("구현할까요? 방향을 알려주세요.").is_promise
    assert not promise_without_action("Should I implement it now?").is_promise


def test_past_completion_not_promise() -> None:
    # 과거형 완료 진술은 '말만 함'이 아니다.
    assert not promise_without_action("함수를 구현했고 테스트도 통과합니다.").is_promise


def test_empty_not_promise() -> None:
    assert not promise_without_action("").is_promise
    assert not promise_without_action("   ").is_promise


# ── 구조 신호: 마지막 턴에 도구 호출이 있었나 ─────────────────────────────────────
def test_last_turn_detects_tool_use(tmp_path) -> None:
    tp = tmp_path / "t.jsonl"
    tp.write_text(
        json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "이제 구현하겠습니다"},
            {"type": "tool_use", "name": "Edit", "input": {}},
        ]}}) + "\n",
        encoding="utf-8",
    )
    text, had_tool = last_assistant_turn({"transcript_path": str(tp)})
    assert had_tool and "구현" in text


def test_last_turn_text_only(tmp_path) -> None:
    tp = tmp_path / "t.jsonl"
    tp.write_text(
        json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "이제 구현하겠습니다"},
        ]}}) + "\n",
        encoding="utf-8",
    )
    text, had_tool = last_assistant_turn({"transcript_path": str(tp)})
    assert not had_tool and "구현" in text


def test_last_turn_fallback_to_response() -> None:
    text, had_tool = last_assistant_turn({"response": "끝"})
    assert text == "끝" and had_tool is False


# ── 게이트 통합 (get_turn 주입) ──────────────────────────────────────────────────
class _Model:
    def complete(self, prompt: str, *, system: str = "", temperature: float = 0.0) -> str:
        return "def test(): assert True"


def _decider(turn: tuple[str, bool]) -> AutoStopDecider:
    return AutoStopDecider(
        _Model(),
        get_request=lambda _p: "",            # 비코드 — promise 가드는 코드 무관히 먼저 돈다
        get_turn=lambda _p: turn,
        get_code=lambda _c: None,
    )


def test_gate_blocks_promise_no_act() -> None:
    # '하겠다' + 도구 없음 → block (코드 작업이 아니어도).
    r = _decider(("이제 보고서를 작성하겠습니다.", False)).decide({})
    assert r.block and "말만" in r.reason


def test_gate_ignores_promise_with_tool() -> None:
    # 마지막에 도구 호출이 있었으면(작업 중) promise 가드는 안 막는다.
    r = _decider(("이제 구현하겠습니다.", True)).decide({})
    assert not r.block


def test_gate_promise_budget_escalates() -> None:
    r = _decider(("다음으로 작성하겠습니다.", False)).decide({}, continues=3)
    assert r.block is False and r.termination is Termination.BUDGET_ESCALATED
