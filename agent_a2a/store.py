"""Durable A2A tasks in Postgres, shared by every replica (ADR 016).

The SDK's DatabaseTaskStore with three changes: the table is created under an advisory lock (its
own create_all races when replicas start together), it works through PgBouncer, and the message
history is not stored, because that is the caller's raw text from before PII redaction.
"""

from __future__ import annotations

import warnings

from a2a.server.context import ServerCallContext
from a2a.server.models import create_task_model
from a2a.server.tasks import DatabaseTaskStore
from a2a.types import Task
from sqlalchemy import make_url, text
from sqlalchemy.exc import SAWarning
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

TABLE = "a2a_tasks"
with warnings.catch_warnings():  # the SDK names every such class TaskModel; only relations care
    warnings.simplefilter("ignore", SAWarning)
    _MODEL = create_task_model(TABLE)  # once per process: a second definition is an error


def make_engine(dsn: str) -> AsyncEngine:
    # psycopg, not the SDK extra's asyncpg: one driver, and prepared statements switch off
    # (PgBouncer transaction pooling, SPEC).
    url = make_url(dsn).set(drivername="postgresql+psycopg")
    return create_async_engine(url, pool_pre_ping=True, connect_args={"prepare_threshold": None})


class PgTaskStore(DatabaseTaskStore):
    def __init__(self, engine: AsyncEngine) -> None:
        super().__init__(engine, create_table=False)
        self.task_model = _MODEL

    async def migrate(self) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('pap.migrate.a2a_tasks'))")
            )
            await conn.run_sync(_MODEL.__table__.create, checkfirst=True)  # type: ignore[attr-defined]

    async def save(self, task: Task, context: ServerCallContext) -> None:
        stored = Task()
        stored.CopyFrom(task)
        stored.ClearField("history")
        await super().save(stored, context)

    async def purge(self, days: int) -> list[tuple[str, str]]:
        """Delete tasks untouched for `days`. Returns (tenant, task id) of each deleted row."""
        async with self.engine.begin() as conn:
            rows = await conn.execute(
                text(
                    f"DELETE FROM {TABLE} WHERE last_updated < "  # noqa: S608 - constant name
                    "(now() AT TIME ZONE 'utc') - make_interval(days => :days) RETURNING owner, id"
                ),
                {"days": days},
            )
            return [(str(owner).split(":", 1)[0], str(tid)) for owner, tid in rows]
