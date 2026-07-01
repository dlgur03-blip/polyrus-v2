"""게이트 효과·과발화 측정 — shadow 로깅 + holdout A/B (fablize의 측정 규율 차용).

왜: Polyrus는 No-Pass 게이트가 *효과 있는지·과하게 막는지(false-positive)*를 측정할 장치가
없었다. calibration.py는 검증기 *확신도 보정*(ECE)일 뿐, 게이트 발화율과는 무관하다.
fablize는 같은 측정으로 normal-모드 하드블록을 *철회*했다 — 측정 없이 공격적으로 돌리면
오탐으로 거슬린다는 교훈. 여기가 그 측정면이다.

설계:
- **기본 off**: `POLYRUS_SHADOW=1`(또는 `POLYRUS_HOLDOUT=1`)일 때만 파일에 기록한다.
  로깅을 켜지 않으면 부작용 0 — 일반 사용·테스트는 홈을 오염시키지 않는다.
- **holdout A/B**: `POLYRUS_HOLDOUT=1`이면 세션이 결정적으로 on/off arm으로 갈린다.
  off-arm은 게이트를 *건너뛴다*(순수 베이스라인) → on(차단 적용) vs off(미적용) 다운스트림
  결과를 비교해 "게이트가 실제로 도움 되나"를 잰다. arm은 세션 ID 해시라 모델엔 안 보인다.
- **fail-open**: 어떤 기록 실패도 호출자(훅) 흐름을 절대 깨지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def data_root() -> Path:
    """shadow 이벤트 루트. POLYRUS_DATA로 재정의(테스트·격리용), 기본 ~/.polyrus."""
    env = os.environ.get("POLYRUS_DATA")
    base = Path(env).expanduser() if env else Path.home() / ".polyrus"
    return (base / "shadow").resolve()


def events_path() -> Path:
    return data_root() / "events.jsonl"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def holdout_active() -> bool:
    return os.environ.get("POLYRUS_HOLDOUT") == "1"


def logging_enabled() -> bool:
    """기록 여부. 명시 opt-in(POLYRUS_SHADOW)이거나 holdout 실험 중일 때만 True."""
    return os.environ.get("POLYRUS_SHADOW") == "1" or holdout_active()


def holdout_arm(session_id: str) -> str:
    """세션을 결정적으로 on/off arm으로 가른다(50/50, 세션 ID 해시). 모델엔 안 보임."""
    digest = hashlib.sha256((session_id or "").encode("utf-8", "replace")).hexdigest()
    return "off" if int(digest[:8], 16) % 2 == 0 else "on"


def holdout_suppresses(session_id: str) -> bool:
    """holdout 실험 중이고 이 세션이 off-arm이면 게이트를 건너뛴다(베이스라인)."""
    return holdout_active() and holdout_arm(session_id) == "off"


def make_event(session_id: str, kind: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "ts": utc_now(),
        "session": session_id or "",
        "arm": holdout_arm(session_id or ""),
        "holdout": holdout_active(),
        "kind": kind,
        "data": data or {},
    }


def append_event(event: dict[str, Any]) -> None:
    """events.jsonl에 한 줄 추가. 로깅 off거나 실패 시 조용히 통과(fail-open)."""
    if not logging_enabled():
        return
    try:
        path = events_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001 — 측정이 사용자 흐름을 절대 깨지 않는다
        pass


def record(session_id: str, kind: str, data: dict[str, Any] | None = None) -> None:
    append_event(make_event(session_id, kind, data))


def record_would_block(session_id: str, gate: str, reason: str) -> None:
    """게이트가 차단을 *결정한 순간* 기록. 실제 차단됐는지와 무관(holdout off-arm은 차단 안 됨).
    이 분포가 과발화 신호다 — gate별 빈도 + reason으로 오탐을 가려낸다."""
    record(session_id, "would_block", {"gate": gate, "reason": (reason or "")[:240]})


def read_events(root: Path | None = None) -> list[dict[str, Any]]:
    path = (root / "events.jsonl") if root else events_path()
    if not path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
    except OSError:
        return out
    return out


def summarize(events: list[dict[str, Any]]) -> dict[str, Any]:
    """집계 — 과발화·효과 측정의 1차 신호."""
    by_kind: dict[str, int] = {}
    by_gate: dict[str, int] = {}
    by_arm: dict[str, int] = {"on": 0, "off": 0}
    suppress = 0
    sessions: set[str] = set()
    for e in events:
        kind = str(e.get("kind", ""))
        by_kind[kind] = by_kind.get(kind, 0) + 1
        sessions.add(str(e.get("session", "")))
        if kind == "would_block":
            gate = str(e.get("data", {}).get("gate", "?"))
            by_gate[gate] = by_gate.get(gate, 0) + 1
            arm = e.get("arm")
            if arm in by_arm:
                by_arm[arm] += 1
        elif kind == "holdout_suppress":
            suppress += 1
    return {
        "total": len(events),
        "sessions": len(sessions),
        "by_kind": by_kind,
        "would_block_by_gate": by_gate,
        "holdout_suppress": suppress,
        "by_arm": by_arm if (by_arm["on"] or by_arm["off"]) else {},
    }
