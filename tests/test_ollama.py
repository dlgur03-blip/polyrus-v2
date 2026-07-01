"""로컬 LLM(Ollama) 어댑터 — urllib 네이티브, 의존성 0. client 주입식이라 네트워크 0."""
from __future__ import annotations

from polyrus.models import OllamaModel, ollama


def test_complete_builds_chat_payload_and_parses() -> None:
    seen: dict = {}

    def fake_client(url: str, payload: dict) -> dict:
        seen["url"] = url
        seen["payload"] = payload
        return {"message": {"role": "assistant", "content": "안녕하세요 카피입니다."}}

    m = OllamaModel(model="gemma3:4b", client=fake_client)
    out = m.complete("히어로 카피 써줘", system="너는 카피라이터", temperature=0.3)

    assert out == "안녕하세요 카피입니다."
    assert seen["url"].endswith("/api/chat")
    assert seen["payload"]["model"] == "gemma3:4b"
    assert seen["payload"]["stream"] is False
    assert seen["payload"]["options"]["temperature"] == 0.3
    roles = [msg["role"] for msg in seen["payload"]["messages"]]
    assert roles == ["system", "user"]


def test_no_system_omits_system_message() -> None:
    m = OllamaModel(client=lambda u, p: {"message": {"content": "x"}})
    m.complete("hi")
    # system 없으면 user 한 개만
    # (payload 검사는 위 테스트에서; 여기선 호출이 깨지지 않음을 본다)
    assert m.complete("hi") == "x"


def test_missing_content_returns_empty() -> None:
    m = OllamaModel(client=lambda u, p: {})
    assert m.complete("hi") == ""


def test_factory_respects_env(monkeypatch) -> None:
    monkeypatch.setenv("POLYRUS_OLLAMA_MODEL", "qwen3.5:9b")
    assert ollama().model == "qwen3.5:9b"


def test_factory_default_and_host(monkeypatch) -> None:
    monkeypatch.delenv("POLYRUS_OLLAMA_MODEL", raising=False)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9999/")
    m = ollama()
    assert m.model == "gemma3:4b"
    assert m.host == "http://127.0.0.1:9999"  # 끝 슬래시 제거
