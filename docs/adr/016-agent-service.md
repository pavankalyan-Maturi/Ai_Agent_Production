# ADR 016: Run the agent as its own service, with durable tasks (Phase 9.5)

Status: proposed. Date: 2026-12-25.

## Context
The graph, its guardrails, tool governance, the LiteLLM model, checkpoints, the A2A binding and the
live scorer (ADR 004 to 015) each had tests, but no process put them together. The scorer had no
traffic, and A2A tasks lived in memory, so a restart lost them and replicas could not share them.

## Decision
1. **A separate process** (`apps/agent/main.py`, port 8003, same image as the api). A run holds a
   thread for seconds and waits on a model. The api answers in milliseconds and scales on CPU.
2. **A2A is the only way in** (ADR 008). Tokens come from the same issuer as the api's, but need
   `aud` = the agent's URL and scope `pap:agent`. The api's own token gets 401. In Keycloak both
   come from the optional client scope `pap:agent`. Key rotation works: the JWKS is fetched.
3. **Tasks in Postgres** (`agent_a2a/store.py`): the SDK's `DatabaseTaskStore` on psycopg, without
   prepared statements, created under an advisory lock. Any replica serves any task to its owner.
4. **A killed run can be continued by any replica.** Its task stays `working` and its checkpoint
   stays in Postgres. The client sends a message with the same task id, and the run goes on after
   the last finished step. Finished model calls are not paid for twice.
5. **Keep little text at rest.** The task row has the answer but not the message history, which is the
   caller's text from before PII redaction. A run's checkpoint is deleted when the run ends. An
   hourly job deletes tasks older than 7 days and any checkpoint they left behind.
6. **Refuse to start when a control would be off**: no identity provider, no LLM key, a model
   without a price (it would cost $0 to every USD cap), or no card key outside local and CI.
7. **Limits per process**: 16 runs at once, then "agent busy" instead of a queue; 120 s per run; the
   per-caller rate limits and tenant cache of ADR 011.
8. **The default model is `agent-research`**: Haiku 5.5 with the settings the evals and the judge
   were measured with. Compose uses `mock-agent`, so nothing is paid by accident.
9. **Shutdown drains**: open runs finish, then queued verdicts, then spans are flushed.

## Alternatives
- *A route in `apps.api`*: one deployment fewer, but long runs would share threads, scaling signal and
  rollouts with the fast routes.
- *Celery workers for runs*: a broker gives automatic redelivery after a crash. It also puts user text
  on RabbitMQ and adds a hop to a request someone waits for. SPEC keeps Celery to ingestion.
- *A sweeper that restarts orphaned runs by itself*: needs a lease per run to tell slow from dead.
  Worth it once a client exists that cannot resend.
- *`a2a-sdk[postgresql]`*: brings asyncpg, a second driver that prepares statements by default.
- *A hand-written task store*: no SQLAlchemy, but it would copy the SDK's paging and filtering.
- *Sonnet by default*: probably better answers, but NOT MEASURED on our evals and 20 times the price.

## Tradeoffs
- Recovery needs the client to resend. Until it does, the task shows `working`.
- A tool call that was running when the process died runs again. The researcher role only reads.
- "Busy" is a failed task with HTTP 200, as A2A has it, so a load balancer does not see it.
- The run limit, the judge's daily cap and the tool audit log (SQLite) are per process. On Kubernetes
  the audit log is lost with the pod.
- Graph nodes are sync, so one run needs one thread, and Python code shares one core: see RESULTS for
  the ceiling per process. Scale with replicas.
- The A2A SDK's own spans are off. They bury ours and record exception texts.

## Revisit when
- Real traffic exists: set replicas and a KEDA trigger on `pap_agent_active_runs`, and replace the
  drift baseline (ADR 015).
- Clients want tokens as they arrive: the card says `streaming: false`.

## Pins
New dependency: `sqlalchemy[asyncio]>=2.0.40,<2.1`, only for the A2A task store.
