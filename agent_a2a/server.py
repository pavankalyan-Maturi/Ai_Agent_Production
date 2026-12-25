"""A2A JSON-RPC binding over the LangGraph agent (P3.4, ADR 008).

- GET /.well-known/agent-card.json: the signed card (public, cacheable).
- GET /.well-known/jwks.json: the card-signing public key.
- POST /a2a/v1: JSON-RPC (SendMessage, GetTask, ...). Bearer JWT required. The tenant
  and owner come from the token; tasks are stored per owner, so one tenant can never
  read another tenant's task by id.

A2A callers run as the read-only `researcher` role. The run's tool calls still go through
mcp-rbac-gateway governance (ADR 006) when the graph is built with `governance=`.

A run that lost its process (ADR 016) leaves its task in `working` and its checkpoint in Postgres.
Sending a message with that task id to any replica continues it from the last finished step.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from a2a.helpers import new_task_from_user_message, new_text_part
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import (
    add_a2a_routes_to_fastapi,
    create_agent_card_routes,
    create_jsonrpc_routes,
)
from a2a.server.tasks import InMemoryTaskStore, TaskStore, TaskUpdater
from a2a.types import AgentCard
from fastapi import FastAPI
from opentelemetry.trace import StatusCode
from prometheus_client import Gauge, Histogram
from starlette.authentication import (
    AuthCredentials,
    AuthenticationBackend,
    AuthenticationError,
    BaseUser,
)
from starlette.middleware.authentication import AuthenticationMiddleware
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse, Response

from agent.quality import RUNS, QualityMonitor
from agent.runner import DURABILITY, run_config
from agent.telemetry import TENANT, ga, tracer
from agent_a2a.card import JWKS_PATH, RPC_PATH, SCOPE
from apps.api.auth import OidcVerifier
from gateway.agent_model import RateLimited

log = logging.getLogger(__name__)

ROLE = "researcher"
MAX_QUESTION_CHARS = 8_000

GraphFor = Callable[[str, str], Any]  # (tenant, caller) -> compiled graph with a checkpointer

ACTIVE = Gauge("pap_agent_active_runs", "Agent runs in progress in this process")
RUN_SECONDS = Histogram(
    "pap_agent_run_duration_seconds",
    "Agent run latency, refused runs excluded",
    buckets=(0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 40, 80, 160),
)


def run_id_for(task_id: str) -> str:
    return f"a2a-{task_id}"


class TenantUser(BaseUser):
    def __init__(self, tenant: str, subject: str) -> None:
        self.tenant, self.subject = tenant, subject

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def display_name(self) -> str:
        # The task store's owner key: per tenant and per user.
        return f"{self.tenant}:{self.subject}"


class BearerBackend(AuthenticationBackend):
    """Only the JSON-RPC path needs a token; the card and JWKS are public."""

    def __init__(self, verifier: OidcVerifier) -> None:
        self.verifier = verifier

    async def authenticate(self, conn: HTTPConnection) -> tuple[AuthCredentials, BaseUser] | None:
        if not conn.url.path.startswith(RPC_PATH):
            return None
        scheme, _, token = conn.headers.get("authorization", "").partition(" ")
        # In a thread: the first token after a key rotation fetches the issuer's JWKS.
        who = (
            await asyncio.to_thread(self.verifier.verify, token.strip())
            if scheme.lower() == "bearer"
            else None
        )
        if who is None:
            raise AuthenticationError("invalid_token")
        if SCOPE not in who.scopes:
            raise AuthenticationError("insufficient_scope")
        return AuthCredentials(sorted(who.scopes)), TenantUser(who.tenant_id, who.sub)


def _auth_error(conn: HTTPConnection, exc: Exception) -> Response:
    code = str(exc)
    return JSONResponse(
        {"error": code},
        status_code=403 if code == "insufficient_scope" else 401,
        headers={"WWW-Authenticate": f'Bearer error="{code}"'},
    )


class GraphExecutor(AgentExecutor):
    """Runs one agent graph invocation per A2A task."""

    def __init__(
        self,
        graph_for: GraphFor,
        quality: QualityMonitor | None = None,
        *,
        max_concurrent: int = 16,
        timeout_s: float = 120.0,
    ) -> None:
        self.graph_for, self.quality = graph_for, quality
        self.max_concurrent, self.timeout_s = max_concurrent, timeout_s
        self._active = 0

    @property
    def busy(self) -> bool:
        return self._active > 0

    async def execute(self, context: RequestContext, event_queue: EventQueue) -> None:
        # TenantUser.display_name, set from the token
        tenant, caller = context.call_context.user.user_name.split(":", 1)
        task = context.current_task
        resuming = task is not None
        if task is None:
            assert context.message is not None
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)
        updater = TaskUpdater(event_queue, task.id, task.context_id)

        async def fail(reason: str) -> None:
            await updater.failed(updater.new_agent_message([new_text_part(f"failed: {reason}")]))

        question = context.get_user_input()
        # Failing a task is final, so a run being continued is never refused here.
        if not resuming:
            reason = ""
            if not question.strip() or len(question) > MAX_QUESTION_CHARS:
                reason = f"the question must have 1 to {MAX_QUESTION_CHARS} characters"
            elif self._active >= self.max_concurrent:  # shed load, do not queue without limit
                reason = "agent busy, retry later"
            if reason:
                RUNS.labels("rejected").inc()
                return await fail(reason)
        self._active += 1
        ACTIVE.inc()
        started = time.perf_counter()
        try:
            await updater.start_work()
            graph = self.graph_for(tenant, caller)
            try:
                out = await self._run(graph, tenant, run_id_for(task.id), question)
            except RateLimited as e:
                RUNS.labels("rate_limited").inc()
                await fail(str(e))
            except TimeoutError:
                RUNS.labels("timeout").inc()
                await fail(f"no answer within {self.timeout_s:g}s")
            except Exception as e:  # type only: the text can echo the question
                RUNS.labels("error").inc()
                log.error("agent run failed: %s", type(e).__name__)
                await fail("internal error")
            else:
                if "__interrupt__" in out:  # cannot happen for the read-only role; fail closed
                    await fail("needs approval")
                elif out.get("status") != "done":
                    await fail(out.get("stop_reason") or out.get("failure") or "agent stopped")
                else:
                    await updater.add_artifact(
                        [new_text_part(out.get("answer", ""))], name="answer"
                    )
                    await updater.complete()
            # Reached only when the task is over. A killed or cancelled process skips it, which
            # leaves the checkpoint for the replica that continues the run.
            await self._forget(graph, tenant, task.id)
        finally:
            self._active -= 1
            ACTIVE.dec()
            RUN_SECONDS.observe(time.perf_counter() - started)

    async def _run(self, graph: Any, tenant: str, run_id: str, question: str) -> dict[str, Any]:
        # One root span per run, so its chat, tool and evaluation spans share a trace.
        # Exceptions are recorded by type only: their text can echo the question.
        with tracer().start_as_current_span(
            "invoke_agent", record_exception=False, set_status_on_exception=False
        ) as span:
            span.set_attribute(ga.GEN_AI_OPERATION_NAME, "invoke_agent")
            span.set_attribute(TENANT, tenant)
            config = run_config(tenant, run_id)
            try:
                async with asyncio.timeout(self.timeout_s):
                    saved = await graph.aget_state(config)
                    span.set_attribute("pap.resumed", bool(saved.values))
                    out: dict[str, Any]
                    if saved.values and not saved.next:  # finished, but the task never heard
                        out = saved.values
                    else:
                        out = await graph.ainvoke(
                            None  # continue after the last checkpoint
                            if saved.next
                            else {"tenant_id": tenant, "role": ROLE, "question": question},
                            config,
                            durability=DURABILITY,
                        )
            except Exception as e:
                span.set_attribute("error.type", type(e).__name__)
                span.set_status(StatusCode.ERROR)
                raise
            if self.quality is not None and "__interrupt__" not in out:
                self.quality.observe(run_id, out, span)
            return out

    async def _forget(self, graph: Any, tenant: str, task_id: str) -> None:
        """Drop the transcript once the task is over: it is only needed to resume."""
        thread = run_config(tenant, run_id_for(task_id))["configurable"]["thread_id"]
        try:
            await graph.checkpointer.adelete_thread(thread)
        except Exception as e:  # the hourly purge gets it later
            log.warning("checkpoint cleanup failed: %s", type(e).__name__)

    async def cancel(self, context: RequestContext, event_queue: EventQueue) -> None:
        assert context.task_id and context.context_id
        await TaskUpdater(event_queue, context.task_id, context.context_id).cancel()


def build_a2a_app(
    graph_for: GraphFor,
    card: AgentCard,
    jwks: dict[str, Any],
    verifier: OidcVerifier,
    *,
    task_store: TaskStore | None = None,
    quality: QualityMonitor | None = None,
    max_concurrent: int = 16,
    timeout_s: float = 120.0,
    app: FastAPI | None = None,
) -> FastAPI:
    app = app or FastAPI(title="pap A2A")
    executor = GraphExecutor(graph_for, quality, max_concurrent=max_concurrent, timeout_s=timeout_s)
    handler = DefaultRequestHandler(
        agent_executor=executor,
        task_store=task_store or InMemoryTaskStore(),
        agent_card=card,
    )
    add_a2a_routes_to_fastapi(
        app,
        agent_card_routes=create_agent_card_routes(card, cache_control="public, max-age=300"),
        jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url=RPC_PATH),
    )

    @app.get(JWKS_PATH, include_in_schema=False)
    async def keys() -> dict[str, Any]:
        return jwks

    @app.get("/ping", include_in_schema=False)
    async def ping() -> dict[str, str]:
        """AgentCore's health check (ADR 017). HealthyBusy keeps a session alive while a run that
        was started with returnImmediately is still going."""
        return {"status": "HealthyBusy" if executor.busy else "Healthy"}

    app.add_middleware(
        AuthenticationMiddleware, backend=BearerBackend(verifier), on_error=_auth_error
    )
    return app
