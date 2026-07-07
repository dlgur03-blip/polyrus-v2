"""기억 린트 — PostToolUse에서 메모리 파일 쓰기를 *비차단* 점검한다.

memory_gate.py(PreToolUse)의 v1 하드 deny 중 ②프로벤넌스 ③추측 ④중복을
여기로 강등했다(2026-07-07). 쓰기는 이미 성공했고, 경고만 additionalContext로
모델에게 돌려준다 — 규율 신호는 유지하되 자율 흐름은 끊지 않는다.

점검 (cold 메모리 파일만 — errors/patterns/tools/decisions/프로젝트 기억):
  ② 프로벤넌스: 프론트매터(name/description/type) 없으면 경고.
  ③ 추측/미검증: hedge 마커 → provenance: assumed 명시 권고.
     - v1 대비 축소: '확인 안'(부정문 오탐)·'모르겠'(인용 오탐) 제거.
     - errors/ 는 면제 — 에러 포스트모템은 '원인 추정'이 정직한 상태.
  ④ 중복: 같은 name 슬러그가 이미 있으면 "그 파일을 업데이트하라" 권고.
  (글로벌 HOT/USER 80% 근접 경고는 memory-validate.sh 몫 — 여기선 안 함)

원칙: 순수 함수 + 정규식, fail-open(오류 시 침묵), 비차단(절대 deny 없음).

env 노브:
  POLYRUS_MEMGATE=0  → 린트도 비활성.

stdin(PostToolUse): {"tool_name","tool_input":{"file_path",...},"tool_response":...}
stdout: {"hookSpecificOutput":{"hookEventName":"PostToolUse","additionalContext":"..."}}
"""
from __future__ import annotations

import json
import os
import re
import sys

# 훅으로 직접 실행될 때도 memory_gate import가 되도록 자기 디렉토리를 경로에 추가
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from memory_gate import classify  # 같은 디렉토리 — 경로 판정 공유
except ImportError:  # 패키지로 임포트될 때
    from polyrus.adapters.claude_code.memory_gate import classify

# 추측/미검증 신호 (v1에서 축소: 부정문·인용 오탐 패턴 제거)
_HEDGE = re.compile(
    r"아마|추측|추정|것\s*같|듯\s*하|미확인|불확실|긴가민가|"
    r"probably|maybe|might\s+be|not\s+sure|unverified|guess|assume",
    re.IGNORECASE,
)
_PROVENANCE_OK = re.compile(r"provenance\s*:\s*(assumed|가정|기록목적)", re.IGNORECASE)


def has_frontmatter(content: str) -> bool:
    m = re.match(r"\s*---\s*\n(.*?)\n---\s*\n", content, re.DOTALL)
    if not m:
        return False
    fm = m.group(1)
    return ("name:" in fm) and ("description:" in fm) and ("type:" in fm or "metadata:" in fm)


def has_structure(content: str) -> bool:
    """구조 인정 = 프론트매터 또는 첫 줄 'tags:' 행(글로벌 CLAUDE.md의 COLD 규격)."""
    return has_frontmatter(content) or bool(re.match(r"\s*tags\s*:", content))


def slug_of(content: str) -> str | None:
    m = re.search(r"^name:\s*(\S+)", content, re.MULTILINE)
    return m.group(1).strip() if m else None


def existing_slugs(path: str) -> set[str]:
    """같은 메모리 스토어 내 기존 name 슬러그 집합(중복 탐지용). 자기 자신 제외."""
    m = re.search(r"(.*\.claude/(?:memory|projects/[^/]+/memory))/", path)
    if not m:
        return set()
    root = m.group(1)
    slugs: set[str] = set()
    for dirpath, _dirs, files in os.walk(root):
        for f in files:
            if not f.endswith(".md"):
                continue
            fp = os.path.join(dirpath, f)
            if os.path.abspath(fp) == os.path.abspath(path):
                continue
            try:
                head = open(fp, encoding="utf-8").read(400)
            except OSError:
                continue
            sm = re.search(r"^name:\s*(\S+)", head, re.MULTILINE)
            if sm:
                slugs.add(sm.group(1).strip())
    return slugs


def lint(path: str, content: str, *, slugs: set[str] | None = None) -> list[str]:
    """순수 판정 — 경고 문자열 리스트(빈 리스트 = 깨끗). 절대 차단하지 않는다."""
    if classify(path) != "cold":
        return []
    warns: list[str] = []
    if not has_structure(content):
        warns.append("구조 헤더 누락(프론트매터 name/description/metadata.type 또는 첫 줄 tags: 행) — 구조 없는 통째 저장은 나중에 검색 못 한다. 다음 편집에서 붙여라.")
    in_errors = "/errors/" in path
    if not in_errors and _HEDGE.search(content) and not _PROVENANCE_OK.search(content):
        warns.append("추측·미검증 표현이 있다. 도구로 확인한 사실인지 점검하고, 의도한 가정이면 프론트매터에 provenance: assumed 를 명시하라.")
    sl = slug_of(content)
    if sl and slugs and sl in slugs:
        warns.append(f"name '{sl}' 슬러그가 이미 존재한다 — 새 파일 난립 대신 기존 파일 업데이트를 검토하라.")
    return warns


def main() -> None:
    if os.environ.get("POLYRUS_MEMGATE") == "0":
        return
    try:
        payload = json.load(sys.stdin)
        if payload.get("tool_name") not in ("Write", "Edit"):
            return
        path = payload.get("tool_input", {}).get("file_path", "")
        if classify(path) != "cold":
            return
        content = open(path, encoding="utf-8").read()  # PostToolUse — 결과 파일을 직접 읽는다
        warns = lint(path, content, slugs=existing_slugs(path))
    except Exception:
        return  # fail-open
    if warns:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": "[기억 린트 — 비차단 권고] " + " / ".join(warns),
        }}, ensure_ascii=False))


if __name__ == "__main__":
    main()
