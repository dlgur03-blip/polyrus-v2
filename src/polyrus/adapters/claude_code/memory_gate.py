"""기억 쓰기 게이트 — PreToolUse에서 메모리 파일 쓰기를 검증한다.

Polyrus는 지금 *행동*을 게이트한다(이해했나 → 완료됐나). 이 어댑터는 같은 규율을
*기억*에 건다: **검증된 것만 행동한다 → 검증된 것만 기억한다.**

v2 (2026-07-07, 자율성 회복 리팩터):
  hard deny는 **글로벌 HOT/USER 예산 초과 단 하나**만 남긴다(Hermes 토큰 89% 낭비의 본질).
  나머지 규율(프로벤넌스·추측·중복)은 memory_lint.py(PostToolUse, 비차단 경고)로 강등 —
  deny 인터럽트가 반복되면 모델이 자율 메모리 큐레이션을 포기하는 부작용이 실측됐다.

한도 정책(유저 확정 2026-07-07):
  - 글로벌 HOT.md 3000자 / USER.md 1500자 → 초과 시 deny (유일한 차단).
  - 프로젝트 HOT/USER · COLD(errors/patterns/tools/decisions/프로젝트 기억) → **무제한, 항상 통과.**

원칙(quadrant/understand_hook과 동일):
  - 순수 함수 + 정규식 — LLM 호출 0, 결정적, 빠름.
  - fail-open: 파싱 불가·오류·비대상 경로면 침묵(allow)으로 세션을 막지 않는다.
  - 대상은 메모리 스토어 경로뿐(.claude/memory/, .claude/projects/*/memory/) —
    프로젝트 소스의 우연한 memory/ 폴더(src/memory/ 등)는 대상 아님(v1 과포섭 버그 수정).

env 노브:
  POLYRUS_MEMGATE=0  → 이 게이트 비활성(항상 allow).

stdin(PreToolUse):  {"tool_name","tool_input":{"file_path","content"?,"new_string"?,"old_string"?}}
stdout: PreToolUse 결정 JSON (deny 시 reason이 모델에게 반려도장으로 돌아감).
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass

HOT_LIMIT = 3000   # memory-validate.sh와 동일 — 글로벌만
USER_LIMIT = 1500


@dataclass
class Decision:
    allow: bool
    reason: str = ""


def classify(path: str) -> str:
    """메모리 파일 종류. hot/user/index/cold/none.

    메모리 스토어 경로만 대상: ~/.claude/memory/, <proj>/.claude/memory/,
    ~/.claude/projects/<id>/memory/. 그 외(src/memory/ 등 우연한 memory 폴더)는 none.
    """
    if not path.endswith(".md"):
        return "none"
    if not re.search(r"\.claude/(memory|projects/[^/]+/memory)/", path):
        return "none"
    base = os.path.basename(path)
    if base == "HOT.md":
        return "hot"
    if base == "USER.md":
        return "user"
    if base == "MEMORY.md":
        return "index"
    return "cold"


def _is_global_mem(path: str, base: str) -> bool:
    """글로벌 메모리(~/.claude/memory/<base>)인가? 예산은 글로벌 HOT/USER에만 적용.
    프로젝트 HOT/USER·COLD는 무제한(유저 확정 2026-07-07)."""
    try:
        ap = os.path.abspath(os.path.expanduser(path))
        home = os.path.abspath(os.path.expanduser("~"))
        return ap == os.path.join(home, ".claude", "memory", base)
    except Exception:
        return False


def evaluate(tool_name: str, path: str, content: str, *, projected_size: int | None = None) -> Decision:
    """순수 판정. 유일한 deny = 글로벌 HOT/USER 하드리밋 초과. fail-open은 호출측에서."""
    kind = classify(path)
    if kind in ("hot", "user"):
        if not _is_global_mem(path, "HOT.md" if kind == "hot" else "USER.md"):
            return Decision(True)  # 프로젝트 HOT/USER → 무제한 통과
        limit = HOT_LIMIT if kind == "hot" else USER_LIMIT
        size = projected_size if projected_size is not None else len(content)
        if size > limit:
            return Decision(False,
                f"[기억 게이트] {os.path.basename(path)} {size}/{limit}자 한도 초과. "
                f"통합·압축·오래된 항목 축출로 한도 이내로 줄인 뒤 저장하라. "
                f"지금 메인 작업 중이면 이 저장만 건너뛰고 작업을 계속한 뒤, 세션 끝에 정리해도 된다. "
                f"(무한 축적 금지 — Hermes 토큰낭비 방지)")
    # index/cold/none — 전부 통과 (규율 신호는 memory_lint.py가 비차단 경고로 준다)
    return Decision(True)


def _projected_size(tool_name: str, tool_input: dict) -> tuple[str, int | None]:
    """(검사용 본문, 결과 예상 크기). Write=전체; Edit=현재 파일에 치환 적용 추정."""
    path = tool_input.get("file_path", "")
    if tool_name == "Write":
        c = tool_input.get("content", "")
        return c, len(c)
    if tool_name == "Edit":
        old = tool_input.get("old_string", "")
        new = tool_input.get("new_string", "")
        try:
            cur = open(path, encoding="utf-8").read()
            after = cur.replace(old, new, 1 if not tool_input.get("replace_all") else -1)
            return new, len(after)
        except OSError:
            return new, None
    return "", None


def main() -> None:
    if os.environ.get("POLYRUS_MEMGATE") == "0":
        return
    try:
        payload = json.load(sys.stdin)
        tool_name = payload.get("tool_name", "")
        if tool_name not in ("Write", "Edit"):
            return
        ti = payload.get("tool_input", {})
        path = ti.get("file_path", "")
        content, projected = _projected_size(tool_name, ti)
        d = evaluate(tool_name, path, content, projected_size=projected)
    except Exception:
        return  # fail-open: 무엇이든 어긋나면 침묵 통과
    if not d.allow:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": d.reason,
        }}, ensure_ascii=False))


if __name__ == "__main__":
    main()
