"""Agent service rules that need no database (ADR 016)."""

from __future__ import annotations

import random
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
from pydantic import SecretStr

from agent_a2a.card import key_id, signing_key
from apps.agent.main import create_app
from apps.api.telemetry import build_tracer_provider
from gateway.mock_llm import app as mock_llm
from tests.tokens import auth_settings


def settings(**kw: Any) -> Any:
    base = {"env": "ci", "embedder": "hash", "llm_api_key": SecretStr("k")}
    return auth_settings(**(base | {"agent_model": "mock-agent"} | kw))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"agent_model": "unpriced"}, "no price"),
        ({"online_judge_model": "unpriced"}, "no price"),
        ({"llm_api_key": None}, "PAP_LLM_API_KEY"),
        ({"env": "prod"}, "PAP_A2A_SIGNING_KEY"),
    ],
)
def test_refuses_to_start_when_a_control_would_be_off(
    change: dict[str, Any], message: str, tmp_path: Any
) -> None:
    with pytest.raises(RuntimeError, match=message):
        create_app(settings(**change, sentinel_audit_db=str(tmp_path / "a.db")))


def test_refuses_to_start_without_an_identity_provider(tmp_path: Any) -> None:
    s = settings(sentinel_audit_db=str(tmp_path / "a.db")).model_copy(update={"oidc_key": None})
    with pytest.raises(RuntimeError, match="PAP_OIDC"):
        create_app(s)


def test_signing_key_from_one_line_and_stable_key_id() -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    one_line = signing_key(pem.replace("\n", "\\n"))
    assert key_id(one_line) == key_id(key)
    assert key_id(ec.generate_private_key(ec.SECP256R1())) != key_id(key)


def test_mock_agent_searches_then_cites_the_first_hit() -> None:
    client = TestClient(mock_llm)
    tools = [{"type": "function", "function": {"name": "search"}}]

    def ask(messages: list[dict[str, Any]]) -> dict[str, Any]:
        body = {"model": "openai/mock-agent", "messages": messages, "tools": tools}
        r = client.post("/v1/chat/completions", json=body).json()
        return dict(r["choices"][0]["message"])

    q = {"role": "user", "content": "how hot?"}
    first = ask([q])
    assert first["tool_calls"][0]["function"]["name"] == "search"
    found = {"role": "tool", "tool_call_id": "c", "content": "[d1] It is 300 C.\n[d2] No."}
    assert ask([q, first, found])["content"] == "It is 300 C. [d1]"
    nothing = found | {"content": "no results"}
    assert "do not contain" in ask([q, first, nothing])["content"]


def test_sessions_restored_from_one_snapshot_get_different_trace_ids() -> None:
    """AgentCore restores every session with the same `random` state (ADR 017)."""
    tracer = build_tracer_provider(settings()).get_tracer("t")

    def ids() -> tuple[int, int]:
        random.seed(7)
        ctx = tracer.start_span("s").get_span_context()
        return ctx.trace_id, ctx.span_id

    a, b = ids(), ids()
    assert a[0] != b[0] and a[1] != b[1]
