"""The research agent as a service: `uvicorn --factory apps.agent.main:create_app --port 8003`.

Its own process, not a route of apps.api: a run holds a thread for seconds and scales on active
runs, while the api scales on CPU and must stay quick (ADR 016). It puts together parts that were
built and measured one by one: the graph, its guardrails, tool governance, the LiteLLM model with
per-caller limits, Postgres checkpoints, and live scoring of every finished run.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from functools import lru_cache
from typing import Any

import redis
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from opentelemetry.sdk.trace import TracerProvider

from agent.governance import Governance
from agent.graph import build_graph
from agent.model import PRICES, ChatModel
from agent.quality import JUDGE_MAX_TOKENS, QualityMonitor
from agent.runner import postgres_checkpointer, run_config
from agent.tools import calculator, fetch_doc_tool, search_tool
from agent_a2a.card import JWKS_PATH, RPC_PATH, build_card, jwks, key_id, sign_card, signing_key
from agent_a2a.server import build_a2a_app, run_id_for
from agent_a2a.store import PgTaskStore, make_engine
from apps.api import health
from apps.api.auth import verifier_from_settings
from apps.api.settings import Settings, get_settings
from apps.api.telemetry import add_metrics, build_tracer_provider, instrument
from gateway.agent_model import GatewayModel as TenantModel
from gateway.client import GatewayModel as LiteLLMModel
from gateway.ratelimit import Limit, SyncRateLimiter
from guardrails import Guardrails, PiiGuard, Policy
from retrieval.embedding import Embedder, FastEmbedEmbedder, HashEmbedder
from retrieval.store import PgStore

log = logging.getLogger(__name__)
VERSION = "0.1.0"
MAX_OUTPUT_TOKENS = 1024  # as in the agent evals
PURGE_EVERY_S = 3600


def _llm(s: Settings, name: str, max_tokens: int) -> ChatModel:
    if name not in PRICES:
        raise RuntimeError(f"no price for model {name!r} in agent.model.PRICES: USD caps need one")
    if s.llm_api_key is None:
        raise RuntimeError("PAP_LLM_API_KEY is required to serve the agent")
    return LiteLLMModel(
        s.llm_gateway_url, s.llm_api_key.get_secret_value(), name=name, max_tokens=max_tokens
    )


def _card_key(s: Settings) -> ec.EllipticCurvePrivateKey:
    if s.a2a_signing_key is not None:
        return signing_key(s.a2a_signing_key.get_secret_value())
    if s.env not in ("local", "ci"):
        raise RuntimeError("PAP_A2A_SIGNING_KEY is required outside local and ci")
    log.warning("PAP_A2A_SIGNING_KEY is not set: signing the agent card with a throwaway key")
    return ec.generate_private_key(ec.SECP256R1())


def create_app(
    settings: Settings | None = None, tracer_provider: TracerProvider | None = None
) -> FastAPI:
    s = settings or get_settings()
    base = s.a2a_base_url.rstrip("/")
    # Same issuer and keys as the api, but only tokens minted for this URL are accepted.
    verifier = verifier_from_settings(s.model_copy(update={"oidc_audience": f"{base}{RPC_PATH}"}))
    if verifier is None:
        raise RuntimeError("PAP_OIDC_JWKS_URL or PAP_OIDC_KEY is required to serve the agent")
    model = _llm(s, s.agent_model, MAX_OUTPUT_TOKENS)
    judge = _llm(s, s.online_judge_model, JUDGE_MAX_TOKENS) if s.online_judge_model else None
    quality = QualityMonitor(
        judge,
        sample_rate=s.online_judge_sample_rate,
        max_usd_per_day=s.online_judge_max_usd_per_day,
    )
    provider = tracer_provider or build_tracer_provider(s)
    key = _card_key(s)
    kid = key_id(key)

    dsn = str(s.database_url)
    embedder: Embedder = (
        HashEmbedder(s.embedding_dim) if s.embedder == "hash" else FastEmbedEmbedder()
    )
    store = PgStore(dsn, embedder.dim)
    tools = [search_tool(store, embedder), fetch_doc_tool(store), calculator()]
    governance = Governance.from_yaml(s.sentinel_config, audit_path=s.sentinel_audit_db)
    guards = Guardrails(
        pii=PiiGuard(), spotlight_tools=frozenset({"search", "fetch_doc"}), policy=Policy()
    )
    rds = redis.Redis.from_url(str(s.redis_url), socket_timeout=2.0)
    limiter = SyncRateLimiter(rds, (Limit("rpm", s.rate_limit_rpm), Limit("tpm", s.rate_limit_tpm)))
    tasks = PgTaskStore(make_engine(dsn))
    saver: Any = None  # set in lifespan: it needs the running loop

    @lru_cache(maxsize=256)  # compiling takes about 30 ms and would block the event loop
    def graph_for(tenant: str, caller: str) -> Any:
        """One graph per caller: the model's rate limit and cache are bound to that caller."""
        bound = TenantModel(
            model,
            rds,
            tenant,
            caller,
            limiter,
            ttl_s=s.cache_ttl_s,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            max_wait_s=5.0,
        )
        return build_graph(
            bound, tools, checkpointer=saver, governance=governance, guardrails=guards
        )

    async def purge() -> None:
        while True:
            try:
                for tenant, task_id in await tasks.purge(s.agent_task_retention_days):
                    cfg = run_config(tenant, run_id_for(task_id))
                    await saver.adelete_thread(cfg["configurable"]["thread_id"])
            except Exception as e:  # a database blip must not end the loop
                log.warning("task purge failed: %s", type(e).__name__)
            await asyncio.sleep(PURGE_EVERY_S)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        nonlocal saver
        # Graph nodes are sync and run here. The default pool has cpu + 4 threads, which would cap
        # a 1-cpu pod at 5 runs. The spare threads keep token checks from waiting behind runs.
        asyncio.get_running_loop().set_default_executor(
            ThreadPoolExecutor(s.agent_max_concurrent + 8, thread_name_prefix="agent")
        )
        await asyncio.to_thread(store.migrate)
        await asyncio.to_thread(embedder.embed_query, "warm up")  # not on the first question
        await tasks.migrate()
        await tasks.engine.dispose()  # no socket stays open past startup (ADR 017)
        async with postgres_checkpointer(dsn, max_size=8) as saver:
            purger = asyncio.create_task(purge()) if s.agent_task_retention_days else None
            yield
            # uvicorn has already waited for open requests, so every finished run is queued.
            if purger is not None:
                purger.cancel()
                with suppress(asyncio.CancelledError):
                    await purger
            await asyncio.to_thread(quality.close)
        governance.close()
        await tasks.engine.dispose()
        provider.shutdown()  # last: closing the scorer ends its spans

    app = FastAPI(title="pap-agent", version=VERSION, lifespan=lifespan)
    app.state.settings = s
    app.state.readiness_checks = health.DEFAULT_CHECKS
    app.include_router(health.router)
    build_a2a_app(
        graph_for,
        sign_card(build_card(base, VERSION), key, kid, f"{base}{JWKS_PATH}"),
        jwks(key, kid),
        verifier,
        task_store=tasks,
        quality=quality,
        max_concurrent=s.agent_max_concurrent,
        timeout_s=s.agent_timeout_s,
        app=app,
    )
    add_metrics(app)
    instrument(app, provider)
    return app
