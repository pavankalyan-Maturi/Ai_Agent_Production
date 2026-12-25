"""OpenAI-compatible mock upstream: stands in for vLLM/Claude behind LiteLLM in CI and load tests.

`uvicorn gateway.mock_llm:app --port 8010`. Models: `mock` answers deterministically,
`mock-agent` behaves like the agent's planner (search once, then cite the first hit) and like the
online judge (always SUPPORTED), `mock-flaky` always returns 503 (to exercise LiteLLM fallbacks),
`mock-slow` streams slowly (to exercise client-disconnect propagation).
MOCK_LATENCY_S adds per-request latency.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

app = FastAPI(title="mock-llm")
app.state.stats = {"requests": 0, "streams_started": 0, "streams_cancelled": 0}


class ChatBody(BaseModel):
    model: str
    messages: list[dict[str, Any]]
    stream: bool = False
    tools: list[dict[str, Any]] | None = None


def _answer(messages: list[dict[str, Any]]) -> str:
    last: dict[str, Any] = next((m for m in reversed(messages) if m.get("role") == "user"), {})
    content = last.get("content", "")
    text = content if isinstance(content, str) else json.dumps(content)
    return f"mock answer ({len(text.split())} words): {text[:80]}"


def _agent(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> dict[str, Any]:
    if any(m["role"] == "system" and "VERDICT:" in str(m["content"]) for m in messages):
        return {"role": "assistant", "content": "The evidence was checked.\nVERDICT: SUPPORTED"}
    results = [str(m.get("content")) for m in messages if m["role"] == "tool"]
    if tools and not results:
        query = next(str(m["content"]) for m in reversed(messages) if m["role"] == "user")
        call = {"name": "search", "arguments": json.dumps({"query": query[:500]})}
        calls = [{"id": "call_search", "type": "function", "function": call}]
        return {"role": "assistant", "content": None, "tool_calls": calls}
    hit = re.search(r"^\[([^\[\]\n]+)\] (.+)$", results[-1], re.M) if results else None
    text = f"{hit[2][:200]} [{hit[1]}]" if hit else "The documents do not contain the answer."
    return {"role": "assistant", "content": text}


def _usage(messages: list[dict[str, Any]], answer: str) -> dict[str, int]:
    p = sum(len(str(m.get("content", "")).split()) for m in messages)
    c = len(answer.split())
    return {"prompt_tokens": p, "completion_tokens": c, "total_tokens": p + c}


@app.get("/health")
async def health() -> dict[str, Any]:
    return {"ok": True, **app.state.stats}


@app.get("/v1/models")
async def models() -> dict[str, Any]:
    ids = ("mock", "mock-agent", "mock-flaky", "mock-slow")
    return {"object": "list", "data": [{"id": i, "object": "model"} for i in ids]}


@app.post("/v1/chat/completions", response_model=None)
async def chat(body: ChatBody) -> dict[str, Any] | StreamingResponse:
    app.state.stats["requests"] += 1
    model = body.model.split("/")[-1]
    if model.startswith("mock-flaky"):
        raise HTTPException(503, "injected upstream failure")
    if delay := float(os.environ.get("MOCK_LATENCY_S", "0")):
        await asyncio.sleep(delay)
    message: dict[str, Any] = {"role": "assistant", "content": _answer(body.messages)}
    if model.startswith("mock-agent"):
        message = _agent(body.messages, body.tools)
    answer = str(message["content"] or "")
    created, rid = int(time.time()), f"chatcmpl-mock-{app.state.stats['requests']}"
    if not body.stream:
        return {
            "id": rid,
            "object": "chat.completion",
            "created": created,
            "model": body.model,
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": "tool_calls" if "tool_calls" in message else "stop",
                }
            ],
            "usage": _usage(body.messages, answer),
        }
    pause = 0.2 if model.startswith("mock-slow") else 0.0

    async def gen() -> AsyncIterator[str]:
        app.state.stats["streams_started"] += 1
        try:
            for word in answer.split(" "):
                chunk = {
                    "id": rid,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": body.model,
                    "choices": [{"index": 0, "delta": {"content": word + " "}}],
                }
                yield f"data: {json.dumps(chunk)}\n\n"
                await asyncio.sleep(pause)
            yield "data: [DONE]\n\n"
        except (asyncio.CancelledError, GeneratorExit):
            app.state.stats["streams_cancelled"] += 1
            raise

    return StreamingResponse(gen(), media_type="text/event-stream")
