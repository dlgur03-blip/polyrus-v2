"""무설정 Stop-hook — task.json 없이, 대화에서 자동으로.

UX 원칙(트라이얼에서 배운 것):
  - 무설정: 사용자가 시킨 걸 transcript에서 읽어 합격 기준을 *LLM이 자동 생성*(DoDGenerator).
  - 침묵: 일반 대화("하이")·검증 불가·통과는 *아무 말 안 함*(끼어들지 않음).
  - 사람 말: 실패는 pytest 덤프가 아니라 humanize() 한 줄.
  - 옵트인/보수적: 기준을 못 만들면 막지 않는다(잔소리 금지).

완전 인터랙티브 '원탭 확인'은 UI 영역 — 훅은 일방향이라 *무엇을 검증했는지 투명하게 보여주는* 선까지.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from polyrus.adapters.claude_code.stop_hook import HookResult
from polyrus.dod import DoDGenerator
from polyrus.humanize import humanize
from polyrus.models import ModelClient
from polyrus.types import Claim, Termination
from polyrus.verifiers.registry import VerifierBank, default_code_bank

# 코드 작업 의도 신호(한/영). 일반 대화는 여기 안 걸려 → 침묵.
_CODE_INTENT = re.compile(
    r"구현|만들|짜줘|짜라|작성|고쳐|수정|버그|리팩터|함수|클래스|메서드|코드|테스트|"
    r"implement|fix|refactor|write\s+(a\s+)?(function|code|class)|debug",
    re.IGNORECASE,
)


def read_transcript(path: str | Path) -> list[tuple[str, str]]:
    """Claude Code transcript(JSONL) → [(role, text)]. 스키마에 관대하게."""
    out: list[tuple[str, str]] = []
    p = Path(path)
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg = obj.get("message", obj)
        role = msg.get("role") or obj.get("type") or ""
        out.append((role, _text_of(msg.get("content"))))
    return out


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        return "\n".join(p for p in parts if p)
    return ""


def _has_tool_use(content: Any) -> bool:
    """이 메시지가 도구 호출 블록으로 (계속) 작업 중이었는가 — promise-no-act의 구조 신호."""
    if isinstance(content, list):
        return any(
            isinstance(c, dict) and c.get("type") in ("tool_use", "tool_call", "server_tool_use")
            for c in content
        )
    return False


def last_user_request(payload: dict[str, Any]) -> str:
    tp = payload.get("transcript_path")
    if tp:
        for role, text in reversed(read_transcript(tp)):
            if role == "user" and text.strip():
                return text.strip()
    return str(payload.get("prompt", "")).strip()


def last_assistant_response(payload: dict[str, Any]) -> str:
    """모델의 마지막 응답 텍스트(완료 선언) — 변명/회피 검사 대상."""
    tp = payload.get("transcript_path")
    if tp:
        for role, text in reversed(read_transcript(tp)):
            if role in ("assistant", "model") and text.strip():
                return text.strip()
    return str(payload.get("response", "")).strip()


def last_assistant_turn(payload: dict[str, Any]) -> tuple[str, bool]:
    """모델의 마지막 턴 (텍스트, 도구호출_있었나). promise-no-act 가드의 입력.

    도구 호출로 끝났으면(had_tool=True) 아직 작업 중이라 promise 가드를 적용하지 않는다 —
    이 구조 신호가 fablize식 정밀도의 핵심(텍스트 regex 단독은 오탐이 잦다).
    """
    tp = payload.get("transcript_path")
    if tp:
        p = Path(tp)
        if p.exists():
            text, had_tool = "", False
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                msg = obj.get("message", obj)
                role = msg.get("role") or obj.get("type") or ""
                if role in ("assistant", "model"):
                    content = msg.get("content")
                    t, ht = _text_of(content), _has_tool_use(content)
                    if t or ht:
                        text, had_tool = t.strip(), ht
            return text, had_tool
    return str(payload.get("response", "")).strip(), False


def has_code_intent(request: str) -> bool:
    return bool(_CODE_INTENT.search(request))


def find_recent_py(cwd: str | Path) -> tuple[str, str] | None:
    """cwd에서 가장 최근 수정된 .py(테스트·숨김·venv 제외)를 산출물로 본다."""
    root = Path(cwd)
    cands = [
        f for f in root.glob("*.py")
        if not f.name.startswith("test_") and not f.name.startswith("_")
    ]
    if not cands:
        return None
    newest = max(cands, key=lambda f: f.stat().st_mtime)
    return newest.name, newest.read_text(encoding="utf-8")


class AutoStopDecider:
    """무설정 결정기. 컴포넌트는 주입 가능(테스트 네트워크/파일 0)."""

    def __init__(
        self,
        model: ModelClient,
        bank: VerifierBank | None = None,
        *,
        get_request: Callable[[dict], str] = last_user_request,
        get_code: Callable[[str], "tuple[str, str] | None"] = find_recent_py,
        get_response: Callable[[dict], str] = last_assistant_response,
        get_turn: Callable[[dict], "tuple[str, bool]"] = last_assistant_turn,
        max_continues: int = 3,
    ) -> None:
        self.model = model
        self.bank = bank or default_code_bank()
        self.get_request = get_request
        self.get_code = get_code
        self.get_response = get_response
        self.get_turn = get_turn
        self.max_continues = max_continues

    def _shadow_suppress(self, payload: dict[str, Any], gate: str, reason: str) -> bool:
        """차단 결정을 측정 로그에 남기고, holdout off-arm이면 차단을 건너뛴다(베이스라인).

        모든 차단 경로가 이걸 거치게 해서 과발화율·효과를 잰다. 측정은 기본 off(부작용 0).
        """
        from polyrus import shadow

        session = str(payload.get("session_id") or "")
        shadow.record_would_block(session, gate, reason)
        if shadow.holdout_suppresses(session):
            shadow.record(session, "holdout_suppress", {"gate": gate})
            return True
        return False

    def decide(self, payload: dict[str, Any], continues: int = 0) -> HookResult:
        from polyrus.verifiers.plan import completion_excuse, promise_without_action

        # ⓪ promise-no-act 가드: *모든 Stop*에서(코드 아니어도). 마지막 턴이 도구 호출 없이
        #    '~하겠습니다'로 끝났으면 = 말만 하고 안 함. 구조 신호(had_tool)로 오탐을 막는다.
        turn_text, had_tool = self.get_turn(payload)
        if turn_text and not had_tool:
            pr = promise_without_action(turn_text)
            if pr.is_promise:
                reason = (
                    "Polyrus: 하겠다고 말만 하고 실제로 하지 않았다. 지금 도구로 그 작업을 수행하라. "
                    "완료했거나, 사용자 입력이 꼭 필요할 때만 끝내라.\n"
                    + "\n".join(f"  ⚠ {f}" for f in pr.flags)
                )
                if self._shadow_suppress(payload, "promise_no_act", reason):
                    return self._allow("holdout off-arm — promise 가드 미적용(측정)")
                if continues >= self.max_continues:
                    return HookResult(False, "여러 번 말만 하고 안 함 — 사람 확인 필요:\n" + reason,
                                      Termination.BUDGET_ESCALATED)
                return HookResult(True, reason, None)  # block → 말 말고 실제로 하라

        request = self.get_request(payload)
        # ① 일반 대화·비코드 → 침묵(끼어들지 않음).
        if not request or not has_code_intent(request):
            return self._allow("일반 대화 — 검증 안 함")

        # ② 변명/회피 게이트: 작업 완료를 선언하며 *둘러대면* 코드 검증과 무관하게 막는다.
        #    (글로벌 CLAUDE.md '회피 금지'의 집행 — '알려진 제한/내 변경 탓 아님' 등 강신호만, 오탐 방지.)
        response = self.get_response(payload)
        ev = completion_excuse(response)
        if ev.is_evasive:
            reason = (
                "Polyrus: 변명/회피로 끝내지 마라. 완료 선언 금지 — 실제로 해결하라.\n"
                + "\n".join(f"  ⚠ {f}" for f in ev.flags)
            )
            if self._shadow_suppress(payload, "excuse", reason):
                return self._allow("holdout off-arm — 변명 가드 미적용(측정)")
            if continues >= self.max_continues:
                return HookResult(False, "여러 번 둘러댐 — 사람 확인 필요:\n" + reason,
                                  Termination.BUDGET_ESCALATED)
            return HookResult(True, reason, None)  # block → 변명 말고 이어서 해결

        code = self.get_code(payload.get("cwd", "."))
        if code is None:
            return self._allow("코드 산출물 없음 — 통과")
        name, source = code

        # ③ 요청에서 합격 기준 자동 생성(무설정) + 검증.
        #    안전: 어떤 실패(LLM·검증)도 사용자 세션을 막지 않는다 → 통과(잔소리 금지).
        try:
            dod = DoDGenerator(model=self.model).derive_dod(request)
            if not dod.acceptance_tests:
                return self._allow("자동 기준 생성 실패 — 통과")
            verdict = self.bank.run(Claim("auto", source, kind="code", meta={"module": name}), dod)
        except Exception:  # noqa: BLE001 - 절대 사용자 흐름을 깨지 않는다
            return self._allow("검증 불가(오류) — 통과")

        if verdict.passed:
            return self._allow("검증 통과 — 조용히 완료")

        # ④ 실패 → 사람 말 한 줄 + 무엇을 검증했는지 투명하게.
        reason = (
            "Polyrus가 검증했는데 아직 안 맞아요:\n"
            f"  ❌ {humanize(verdict.blocker)}\n"
            f"  (검증 기준: ‘{request[:50]}’에서 자동 생성한 수용 테스트)"
        )
        if self._shadow_suppress(payload, "verify_fail", reason):
            return self._allow("holdout off-arm — 검증 게이트 미적용(측정)")
        if continues >= self.max_continues:
            return HookResult(False, "여러 번 시도했지만 미해결 — 사람 확인이 필요해요:\n" + reason,
                              Termination.BUDGET_ESCALATED)
        return HookResult(True, reason, None)  # block → Claude가 이어서 고침

    @staticmethod
    def _allow(note: str) -> HookResult:
        return HookResult(False, note, Termination.VERIFIED_COMPLETE)


def _resolve_model() -> ModelClient:
    """무설정 훅의 LLM. API 키 있으면 Anthropic, 없으면 계정 기반 claude CLI."""
    import os

    from polyrus.models import AnthropicModel, claude_cli

    if os.environ.get("ANTHROPIC_API_KEY"):
        return AnthropicModel()
    return claude_cli()


def auto_main(argv: list[str] | None = None) -> int:  # pragma: no cover - 실제 훅 진입점
    """`polyrus-auto-hook` 진입점 — task.json 없이 대화에서 자동 검증."""
    import sys

    from polyrus.adapters.claude_code.stop_hook import run_hook

    raw = sys.stdin.read()
    payload = json.loads(raw) if raw.strip() else {}
    decider = AutoStopDecider(_resolve_model())
    out = run_hook(payload, decider)  # decide()/HookResult 계약 동일 → 그대로 재사용
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0
