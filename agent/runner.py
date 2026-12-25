"""Postgres-checkpointed runs. thread_id is namespaced by tenant so tenants never share state."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

# LangGraph's default durability is "async": the checkpoint for step N is written while step
# N+1 runs, so a worker killed in that window loses it. Measured: 8 of 30 kill/resume trials
# found nothing to resume with "async", 0 of 30 with "sync". Pass DURABILITY on every
# invoke/stream of a checkpointed graph.
DURABILITY: Literal["sync"] = "sync"


@asynccontextmanager
async def postgres_checkpointer(dsn: str, max_size: int = 4) -> AsyncIterator[AsyncPostgresSaver]:
    """A pool, not one connection: a service outlives a Postgres restart. No prepared statements,
    so it works through PgBouncer (AsyncPostgresSaver.from_conn_string always prepares)."""
    kwargs = {"autocommit": True, "prepare_threshold": None, "row_factory": dict_row}
    async with AsyncConnectionPool[Any](
        dsn,
        min_size=1,
        max_size=max_size,
        kwargs=kwargs,
        check=AsyncConnectionPool.check_connection,
        open=False,
    ) as pool:
        saver = AsyncPostgresSaver(pool)
        # setup() runs LangGraph's migrations (CREATE ... IF NOT EXISTS). Concurrent workers can
        # race on those (same failure as Phase 1B), so serialise. A transaction lock, not a session
        # lock: PgBouncer may run the unlock of a session lock on another server connection.
        async with (
            await psycopg.AsyncConnection.connect(dsn, prepare_threshold=None) as lock,
            lock.transaction(),
        ):
            await lock.execute("SELECT pg_advisory_xact_lock(hashtext('pap.migrate.checkpoints'))")
            await saver.setup()
        yield saver


def run_config(tenant_id: str, run_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": f"{tenant_id}:{run_id}"}}
