"""게이트 효과·과발화 측정(shadow/holdout) — 기본 off, opt-in 시에만 기록."""
from __future__ import annotations

from polyrus import shadow


# ── holdout arm ───────────────────────────────────────────────────────────────
def test_holdout_arm_deterministic() -> None:
    assert shadow.holdout_arm("abc") == shadow.holdout_arm("abc")
    arms = {shadow.holdout_arm(str(i)) for i in range(50)}
    assert arms == {"on", "off"}  # 두 arm 모두 도달 가능(50/50 분배)


def test_holdout_suppresses_only_when_active(monkeypatch) -> None:
    monkeypatch.delenv("POLYRUS_HOLDOUT", raising=False)
    assert not shadow.holdout_suppresses("x")  # 실험 꺼져 있으면 절대 suppress 안 함

    monkeypatch.setenv("POLYRUS_HOLDOUT", "1")
    off = next(s for s in map(str, range(200)) if shadow.holdout_arm(s) == "off")
    on = next(s for s in map(str, range(200)) if shadow.holdout_arm(s) == "on")
    assert shadow.holdout_suppresses(off)
    assert not shadow.holdout_suppresses(on)


# ── 로깅: 기본 off (부작용 0) ─────────────────────────────────────────────────────
def test_logging_off_by_default(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("POLYRUS_DATA", str(tmp_path))
    monkeypatch.delenv("POLYRUS_SHADOW", raising=False)
    monkeypatch.delenv("POLYRUS_HOLDOUT", raising=False)
    shadow.record_would_block("s", "promise_no_act", "말만 함")
    assert shadow.read_events() == []  # 켜지 않았으면 파일을 쓰지 않는다
    assert not shadow.events_path().exists()


# ── 로깅: opt-in 후 기록·집계 ─────────────────────────────────────────────────────
def test_record_and_summarize(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("POLYRUS_DATA", str(tmp_path))
    monkeypatch.setenv("POLYRUS_SHADOW", "1")
    shadow.record_would_block("s1", "promise_no_act", "말만 함")
    shadow.record_would_block("s1", "verify_fail", "테스트 실패")
    shadow.record("s2", "holdout_suppress", {"gate": "excuse"})

    events = shadow.read_events()
    assert len(events) == 3

    s = shadow.summarize(events)
    assert s["total"] == 3
    assert s["sessions"] == 2
    assert s["would_block_by_gate"]["promise_no_act"] == 1
    assert s["would_block_by_gate"]["verify_fail"] == 1
    assert s["holdout_suppress"] == 1


def test_holdout_arm_recorded_in_event(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("POLYRUS_DATA", str(tmp_path))
    monkeypatch.setenv("POLYRUS_HOLDOUT", "1")  # 실험 중 → 로깅도 켜짐
    shadow.record_would_block("sess-x", "promise_no_act", "r")
    ev = shadow.read_events()[0]
    assert ev["arm"] in ("on", "off")
    assert ev["arm"] == shadow.holdout_arm("sess-x")
    assert ev["kind"] == "would_block"
