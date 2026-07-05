"""Claude Code UserPromptSubmit 훅 — 이해 검증(§5.5) '맞는 질문에 답하고 있나'.

Stop-hook이 *출력*(완료 선언)을 검증한다면, 이 훅은 그 *상류* — 사용자의 요청 자체를
점검한다. 쓰레기 스펙을 완벽히 구현하면 '검증됐지만 틀림'이다. 그래서 작업 착수 전에
"이 요청을 내가 맞게 이해했나"를 먼저 본다.

메커니즘(understanding.py 재사용):
  요청 → k개의 팔이 *구현 말고 해석*을 냄(온도로 탈상관) → 해석이 갈리거나 확신이 낮으면 모호.
  모호할 때만, *막는 질문*이 아니라 additionalContext로 '이렇게 이해했다 — 아니면 고쳐줘'를
  주입한다(회복 가능한 가정). Claude가 그 맥락을 받아 진행 전 사용자에게 한 줄로 확인한다.

원칙(잔소리 금지 + fail-open):
  - 실질 작업 요청에만 발동(인사·짧은 말·잡담은 침묵).
  - 해석이 합의되면 조용히 통과(끼어들지 않음).
  - 어떤 오류·타임아웃도 사용자 세션을 막지 않는다(빈 출력 = 정상 진행).
  - 이 훅이 부른 `claude`가 다시 이 훅을 트리거하지 않게 재귀 가드(env).

env 노브:
  POLYRUS_UNDERSTAND=0        → 이 훅 비활성(조용히 통과).
  POLYRUS_UNDERSTAND_K=<n>    → 해석 팔 수(기본 2). 크면 정확·느림.
  POLYRUS_QUADRANT=0          → 4분면 게이트 비활성(기존 LLM 이해검증으로 폴백).
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Callable

from polyrus.adapters.claude_code.quadrant import (
    TRIAGE_LOOKUP,
    TRIAGE_TASK,
    quadrant_context,
    redirect_context,
    triage,
)
from polyrus.models import ModelClient
from polyrus.understanding import assess_understanding, interpret_task

# 이 훅이 내부적으로 부른 claude 서브프로세스가 다시 이 훅을 돌지 않게 하는 가드.
_RECURSION_ENV = "POLYRUS_UNDERSTAND_ACTIVE"

# 실질 작업 요청 신호(한/영). 인사·잡담·짧은 확인엔 안 걸려 → 침묵.
_TASK_INTENT = re.compile(
    r"구현|만들|짜(줘|라)|작성|고쳐|수정|버그|리팩터|설계|분석|추가|개선|정리|바꿔|"
    r"implement|build|create|fix|refactor|design|analy|add|write|debug|improve|change|refac",
    re.IGNORECASE,
)


def has_task_intent(prompt: str) -> bool:
    return bool(_TASK_INTENT.search(prompt))


@dataclass
class UnderstandResult:
    """이해검증 한 번의 결정. inject=True면 additionalContext로 가정을 표면화(비차단)."""

    inject: bool
    context: str  # inject=False면 왜 침묵했는지(디버그용, 출력 안 됨)

    def as_hook_output(self) -> dict[str, Any]:
        """Claude Code UserPromptSubmit 훅 stdout 스키마. 빈 객체 = 그대로 진행."""
        if self.inject:
            return {
                "hookSpecificOutput": {
                    "hookEventName": "UserPromptSubmit",
                    "additionalContext": self.context,
                }
            }
        return {}


def _prompt_of(payload: dict[str, Any]) -> str:
    return str(payload.get("prompt", "")).strip()


class UnderstandDecider:
    """이해 게이트. 컴포넌트 주입 가능(테스트 네트워크 0)."""

    def __init__(
        self,
        model: ModelClient,
        *,
        k: int = 2,
        conf_threshold: float = 0.6,
        min_len: int = 16,
        get_prompt: Callable[[dict], str] = _prompt_of,
    ) -> None:
        self.model = model
        self.k = k
        self.conf_threshold = conf_threshold
        self.min_len = min_len
        self.get_prompt = get_prompt

    def decide(self, payload: dict[str, Any]) -> UnderstandResult:
        prompt = self.get_prompt(payload)

        # ⓪ 4분면 게이트(기본 ON) — LLM 호출 없이 결정적으로 판정.
        #    생성형/대화형 범위를 먼저 자르고(트리아지), 작업이면 4칸 채우기 전 행동 금지.
        if os.environ.get("POLYRUS_QUADRANT", "1") != "0":
            t = triage(prompt)
            if t == TRIAGE_LOOKUP:
                return UnderstandResult(True, redirect_context())
            if t == TRIAGE_TASK and len(prompt) >= self.min_len:
                return UnderstandResult(True, quadrant_context())
            return UnderstandResult(False, "비작업/짧은 요청 — 4분면 게이트 침묵")

        # ① (게이트 OFF 폴백) 짧은 말·인사·비작업 → 침묵(끼어들지 않음).
        if len(prompt) < self.min_len or not has_task_intent(prompt):
            return UnderstandResult(False, "일반/짧은 요청 — 이해검증 생략")

        # ② 해석을 k개 팔로 뽑아 갈림/확신을 본다.
        interps = interpret_task(self.model, goal=prompt, spec=prompt, k=self.k)
        u = assess_understanding(interps, conf_threshold=self.conf_threshold)
        if not u.ambiguous:
            return UnderstandResult(False, "해석 합의 — 조용히 진행")

        # ③ 모호 → 막지 말고 가정을 표면화(회복 가능한 가정).
        lines = [
            "[Polyrus 이해검증] 이 요청은 해석이 갈릴 수 있습니다. 작업에 바로 뛰어들기 전에,",
            "아래 해석을 한 줄로 사용자에게 확인하세요 — 막는 질문이 아니라 "
            "'이렇게 이해했는데 맞나요? 아니면 고쳐주세요' 식으로.",
            f"- 내 해석: {u.recovery_question}",
        ]
        if u.assumptions:
            lines.append("- 메운 가정: " + "; ".join(u.assumptions[:5]))
        return UnderstandResult(True, "\n".join(lines))


def _resolve_model() -> ModelClient:
    """이해검증용 LLM. API 키 있으면 Anthropic, 없으면 계정 기반 claude CLI(키 불요)."""
    from polyrus.models import AnthropicModel, claude_cli

    if os.environ.get("ANTHROPIC_API_KEY"):
        return AnthropicModel()
    return claude_cli()


def run_understand(payload: dict[str, Any], decider: UnderstandDecider) -> dict[str, Any]:
    """payload(파싱됨) → 훅 출력 dict. 재귀 가드 + 비활성 스위치 + fail-open."""
    # 재귀 가드: 이 훅이 부른 claude가 다시 이 훅을 트리거하면 즉시 통과.
    if os.environ.get(_RECURSION_ENV) == "1":
        return {}
    if os.environ.get("POLYRUS_UNDERSTAND", "1") == "0":
        return {}
    os.environ[_RECURSION_ENV] = "1"  # 자식 claude가 상속 → 중첩 실행 차단
    try:
        return decider.decide(payload).as_hook_output()
    except Exception:  # noqa: BLE001 - 절대 사용자 흐름을 깨지 않는다(fail-open)
        return {}


def understand_main(argv: list[str] | None = None) -> int:  # pragma: no cover - 실제 훅 진입점
    """`polyrus-understand-hook` 진입점 — stdin(UserPromptSubmit payload) → stdout(JSON)."""
    raw = sys.stdin.read()
    payload = json.loads(raw) if raw.strip() else {}
    k = int(os.environ.get("POLYRUS_UNDERSTAND_K", "2") or "2")
    decider = UnderstandDecider(_resolve_model(), k=k)
    out = run_understand(payload, decider)
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    return 0
