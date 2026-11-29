# Tech stack tutor

This tab teaches every technology in prod-agent-platform using the project itself as the worked example. For each tool you get what it is, the handful of ideas that matter, a code template, where it lives in our repo, why we chose it, what it achieved, the traps we fell into, and one small exercise. Read a card, open the files it names, do the exercise, and you will know the tool better than most tutorials leave you.

## How to use this tab

**Templates come in two kinds.** A template marked **(repo)** is copied from our code, sometimes trimmed, and that code runs in CI at our pinned versions. A template marked **(sketch)** is a minimal teaching version written for this tab. Sketches follow the same APIs as the repo code but were not run as written, so treat them as UNVERIFIED until you run them.

**Every card has the same parts:**

| Part | What it answers |
|---|---|
| In one line | The job this tool does, in plain words |
| Key ideas | The 4 to 8 concepts you must understand to use it well |
| Template | The smallest code that shows the idea |
| How we used it | Files and line numbers in this repo |
| Why this one | What we compared it with and why it won |
| What it achieved | Numbers from `docs/RESULTS.md`, or NOT MEASURED |
| Gotchas we hit | Real problems from this project, not generic warnings |
| Try it | One exercise you can do in this repo in under an hour |

**Versions** are the ones locked in `uv.lock`, the compose file, or the SPEC pins on 2026-11-29. APIs change between major versions, so check the version before you copy a template into another project.

**Where the deeper material is.** The Phases tabs have the full code for each phase, the Research lab tab has the paper techniques, and the War stories tab has the long version of each gotcha. This tab links to them instead of repeating them.

## The stack on one page

```mermaid
flowchart TB
  subgraph Edge["Edge and identity"]
    KC["Keycloak 26.4 (OIDC)"]
    API["FastAPI 0.165 + Uvicorn"]
    JWT["PyJWT + JWKS"]
  end
  subgraph Agent["Agent and models"]
    LG["LangGraph 1.2 StateGraph"]
    SDK["Anthropic SDK 2.14"]
    LLM["LiteLLM proxy 1.110"]
    VLLM["vLLM 0.34 on L40S"]
  end
  subgraph Tools["Tools and protocols"]
    GOV["mcp-rbac-gateway 0.2"]
    MCP["MCP server (mcp 2.3)"]
    A2A["A2A card (a2a-sdk 1.3)"]
  end
  subgraph Data["Data"]
    PG["Postgres 17 + pgvector 0.8.6"]
    PGB["PgBouncer 1.24"]
    RD["Redis 7.4"]
    S3["S3 / SeaweedFS"]
  end
  subgraph Async["Ingestion"]
    RMQ["RabbitMQ 4.2 quorum queues"]
    CEL["Celery 5.7 workers"]
    FE["fastembed (bge-small, MiniLM)"]
  end
  subgraph Obs["Observability"]
    OT["OpenTelemetry SDK + Collector"]
    LF["Langfuse v4 + ClickHouse"]
    PR["Prometheus + Grafana + Loki"]
  end
  subgraph Ship["Build, test, deploy"]
    UV["uv, ruff, mypy, pytest"]
    DK["Docker + compose profiles"]
    GH["GitHub Actions, pip-audit, Trivy"]
    TF["Terraform + AWS EKS"]
    K8S["Helm, Argo CD, KEDA, Chaos Mesh, PGO"]
  end
  KC --> JWT --> API
  API --> LG --> SDK
  LG --> LLM --> VLLM
  LG --> GOV --> MCP
  API --> A2A
  MCP --> PGB --> PG
  API --> RD
  S3 --> RMQ --> CEL --> FE --> PG
  API --> OT --> LF
  API --> PR
  UV --> GH --> DK --> TF --> K8S
```

## Learning order

Learn in this order. Each level uses the ones before it, and each matches the phase where the project first needed it.

| Level | Tools | Why at this point | Phase |
|---|---|---|---|
| 1. Foundations | uv, ruff, mypy, pytest, Docker, compose | Every other card assumes you can install, lint, test and run the stack | 0 |
| 2. The service | FastAPI, Pydantic, pydantic-settings, SSE, Prometheus client | A typed HTTP service with health checks is the shell everything plugs into | 0, 4 |
| 3. Data | Postgres, psycopg, PgBouncer, Redis | State lives here; tenancy rules are enforced here | 0, 1 |
| 4. Search | pgvector, Postgres FTS, RRF, fastembed | Retrieval quality decides answer quality | 1A |
| 5. Async work | S3, RabbitMQ, Celery | Ingestion must survive crashes, retries and poison input | 1B |
| 6. LLM and agent | Anthropic SDK, LangGraph | The reasoning loop, its state and its budgets | 2 |
| 7. Protocols | MCP, A2A, mcp-rbac-gateway, OIDC/JWT with Keycloak | How tools and other agents are reached safely | 3, 5 |
| 8. Gateway and serving | LiteLLM, vLLM | One door to every model, and running your own model on a GPU | 4, 7 |
| 9. Seeing it run | OpenTelemetry, Langfuse, Grafana, Loki, Locust | You cannot fix what you cannot see or load | 0, 4, 8 |
| 10. Proving it | Eval toolkit, GitHub Actions, pip-audit, Trivy | Changes ship only when numbers and scans say so | 6 |
| 11. Cloud | Terraform, AWS, Kubernetes, Helm, Argo CD, KEDA, Chaos Mesh, PGO, pgBackRest | Running the same system on a real cluster and breaking it on purpose | 8 |

A sensible pace is one level per evening for levels 1 to 6 and two evenings each for 7 to 11. The exercises are where the learning happens.

## Layer 1: Python foundations

### 1. uv `0.11.32`

**In one line:** installs Python and every dependency from a lockfile, fast and the same way on every machine.

**Key ideas**
- `pyproject.toml` says what you want (ranges); `uv.lock` records exactly what was resolved (versions and hashes). Commit both.
- `uv sync --frozen` installs exactly the lockfile and fails if `pyproject.toml` and the lock disagree. Use it in CI and Docker so nothing resolves silently.
- `uv run <cmd>` runs a command inside the project's virtualenv, syncing first if needed. `uv run --no-sync` skips that sync.
- Dependency groups (`[dependency-groups]`) keep dev and eval tools out of the production image.
- `uvx <tool>` runs a tool in a throwaway environment without adding it to the project (we ran Locust this way).

**Template (repo, `pyproject.toml` trimmed)**

```toml
[project]
name = "prod-agent-platform"
requires-python = ">=3.12,<3.13"
dependencies = [
  "fastapi>=0.165,<0.166",
  "psycopg[binary,pool]>=3.3,<3.4",
  "langgraph==1.2.24",  # exact pin: durability and interrupt semantics matter
]

[dependency-groups]
dev = ["pytest>=9.1,<10", "pytest-asyncio>=1.3", "ruff>=0.14", "mypy>=1.18", "moto[server]>=5.2,<6"]
eval = ["fastembed>=0.9.1,<0.10"]
```

```bash
uv sync --frozen                    # exact lockfile, dev group included by default
uv sync --frozen --no-dev --group eval   # what the Dockerfile installs
uv run pytest -q                    # run inside the venv
uv lock --upgrade-package mcp       # bump one package and re-lock
```

**How we used it:** the gate command in `CLAUDE.md`; `Dockerfile:11,20` installs dependencies first, then the project, so the dependency layer caches; `.github/workflows/ci.yml` pins uv 0.11.32 with `astral-sh/setup-uv@v7`.

**Why this one:** it is the SPEC's tool from Phase 0, and no ADR compares it with Poetry or pip-tools. What it gives us in practice: one tool for Python versions, venvs, locking and running, a hash-checked lockfile, and CI syncs fast enough to run on every push.

**Gotchas we hit:** on the RunPod GPU box, `uv sync` removed a vLLM that had been pip-installed into the same venv, so every benchmark arm "did not run". The fix was a separate venv at `/opt/vllm` and `uv run --no-sync` for the bench (War stories tab, Phase 7).

**Try it:** run `uv tree --depth 1` and find which of our direct dependencies pulls in `numpy`.

### 2. ruff `0.17.6` and mypy `2.4.1`

**In one line:** ruff lints and formats Python in milliseconds; mypy checks that types line up before the code runs.

**Key ideas**
- `ruff check` finds bugs and style issues by rule family. We enable `E F W I B UP S ASYNC RUF`: pyflakes errors, import order, bugbear, pyupgrade, bandit security rules (`S`), async misuse.
- `ruff format` is a Black-compatible formatter. In 0.17 it also formats Python code blocks inside Markdown files.
- `# noqa: S311` silences one rule on one line. Always write why next to it.
- mypy reads type hints. `Protocol` gives structural interfaces (any class with the right methods fits), which is how we swap real and fake models, embedders and rerankers.
- `# type: ignore[code]` with a specific code, never a bare ignore.

**Template (repo, `pyproject.toml`)**

```toml
[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "W", "I", "B", "UP", "S", "ASYNC", "RUF"]
ignore = ["S101"]  # assert is fine in tests

[tool.ruff.lint.per-file-ignores]
"evals/**" = ["E501", "S311"]  # long tables, seeded non-crypto sampling
```

**Template (sketch): a Protocol seam that mypy checks**

```python
from typing import Protocol

import numpy as np


class Embedder(Protocol):
    dim: int

    def embed_documents(self, texts: list[str]) -> list[np.ndarray]: ...
    def embed_query(self, text: str) -> np.ndarray: ...


class HashEmbedder:
    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def embed_documents(self, texts: list[str]) -> list[np.ndarray]:
        return [self.embed_query(t) for t in texts]

    def embed_query(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for tok in text.lower().split():
            v[hash(tok) % self.dim] += 1.0
        return v / (np.linalg.norm(v) or 1.0)


def index(e: Embedder, texts: list[str]) -> int:
    return len(e.embed_documents(texts))  # mypy accepts HashEmbedder here: it fits the Protocol
```

**How we used it:** the gate runs `ruff check`, `ruff format --check` and `mypy` over nine packages. `retrieval/embedding.py:16` (`Embedder`), `retrieval/rerank.py:10` (`Reranker`) and `agent/model.py:57` (`ChatModel`) are the Protocol seams that let CI run with no paid calls.

**Why this one:** both are in the gate from Phase 0; no ADR compares them with alternatives. ruff covers what flake8, isort, pyupgrade and bandit used to do, in one fast binary. mypy is the long-standing reference type checker for Python.

**Gotchas we hit:** the master reference PR failed `ruff format --check` because ruff now formats Python blocks inside `.md` files. Fragments such as bare keyword arguments got rewritten into tuples, so doc snippets must be complete, valid statements (War stories tab).

**Try it:** add `import os` to an unused place in `apps/api/health.py`, run `uv run ruff check apps/api/health.py --fix`, and watch it disappear.

### 3. pytest `9.2.0`, pytest-asyncio `1.5.0`, moto `5.2.6`

**In one line:** pytest runs tests and builds fixtures; pytest-asyncio runs `async def` tests; moto fakes AWS S3 locally.

**Key ideas**
- A **fixture** is a function that builds something a test needs and cleans it up after `yield`. Scope (`function`, `module`, `session`) controls how often it is rebuilt.
- **Markers** tag tests. We deselect slow integration tests by default (13 deselected in the gate) and run them in a separate CI job with real Postgres and RabbitMQ.
- **Fakes beat mocks.** We pass a `ScriptedModel`, `HashEmbedder` or in-memory span exporter through the same seam the real thing uses, instead of patching internals.
- `ThreadedMotoServer` starts a fake S3 over HTTP, so boto3 code runs unchanged with `endpoint_url` pointed at it.

**Template (sketch; the fixture is the one in `tests/ingest/test_ingest_integration.py:30-62`)**

```python
from collections.abc import Iterator

import boto3
import pytest


@pytest.fixture(scope="module")
def s3_endpoint() -> Iterator[str]:
    from moto.server import ThreadedMotoServer

    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0)
    server.start()
    host, port = server.get_host_and_port()
    yield f"http://{host}:{port}"
    server.stop()


def test_bucket_roundtrip(s3_endpoint: str) -> None:
    s3 = boto3.client(
        "s3",
        endpoint_url=s3_endpoint,
        region_name="us-east-1",
        aws_access_key_id="test",
        aws_secret_access_key="test",  # noqa: S106 - moto dummy credentials
    )
    s3.create_bucket(Bucket="docs")
    s3.put_object(Bucket="docs", Key="a.txt", Body=b"hello")
    assert s3.get_object(Bucket="docs", Key="a.txt")["Body"].read() == b"hello"
```

**How we used it:** 193 tests in the default run (13 integration tests deselected) across `tests/` folders that mirror the packages. `tests/agent/crash_worker.py` is a real subprocess that we SIGKILL mid-tool to test checkpoint durability.

**What it achieved:** the durability test is the reason we switched LangGraph to `durability="sync"`: 8 of 30 kill-and-resume runs lost a checkpoint with the default, 0 of 30 after (RESULTS 2B).

**Gotchas we hit:** a test that only checks that code runs proves little. Our tests assert behaviour, such as "the poison document lands in the DLQ" or "tenant B never sees tenant A's chunk".

**Try it:** run `uv run pytest tests/retrieval -q -k fusion -vv` and read what each RRF test asserts.

## Layer 2: the service and who may call it

### 4. FastAPI `0.165.0`, Starlette and Uvicorn `0.54.0`

**In one line:** FastAPI turns typed Python functions into a validated HTTP API; Starlette is the ASGI toolkit underneath; Uvicorn is the server process that runs it.

**Key ideas**
- **ASGI** is the async interface between server and app. One Uvicorn worker can hold many slow requests (LLM streams) at once because each one awaits I/O.
- **Path operations** (`@router.post(...)`) validate the request body against a Pydantic model and return 422 on bad input, for free.
- **Dependencies** (`Depends`, usually through `Annotated`) inject shared things such as the current user or a DB handle, and are easy to override in tests.
- **App factory:** `create_app()` builds the app on demand instead of at import time, so tests can build one with fakes. Uvicorn runs it with `--factory`.
- **Lifespan** is one async context manager for startup and shutdown work, such as opening and closing pools.
- **Routers** split endpoints by area (`health`, `ingest`, `chat`, `security`).
- `async def` endpoints must never call blocking code directly. Use `await asyncio.to_thread(fn)` for sync libraries.

**Template (sketch, shaped like `apps/api/main.py`)**

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

router = APIRouter()


class Ask(BaseModel):
    question: str


def tenant(x_tenant: Annotated[str | None, Header()] = None) -> str:
    if not x_tenant:
        raise HTTPException(status_code=401, detail="no tenant")
    return x_tenant


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}  # touches nothing: a DB blip must not restart the pod


@router.post("/v1/ask")
async def ask(body: Ask, who: Annotated[str, Depends(tenant)]) -> dict[str, str]:
    return {"tenant": who, "answer": f"echo: {body.question}"}


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield  # open pools before, close after

    app = FastAPI(title="demo", lifespan=lifespan)
    app.include_router(router)
    return app
```

```bash
uv run uvicorn --factory app:create_app --port 8000
```

(The header-based tenant above is only for the sketch. In our API the tenant comes from the verified token, never from a header; see card 7.)

**How we used it:** `apps/api/main.py:59` (`create_app`, lifespan at 71, routers at 81-87), `apps/api/health.py:54-66` (split probes), `apps/api/chat.py:102` (streaming chat), `Dockerfile:33` (`uvicorn --factory apps.api.main:create_app`).

**Why this one:** typed request models, automatic OpenAPI and first-class async. The app factory beat a module-level `app` because import-time side effects made tests order-dependent (ADR 001).

**What it achieved:** `/healthz` p50 1.41 ms and `/readyz` p50 10.67 ms over 1,000 calls host to container (RESULTS Phase 0). On EKS the same app served 230 req/s with 0 failures in 137,649 requests (RESULTS 8.3).

**Gotchas we hit:** `/readyz` reports only the exception type of a failed check, because exception messages can contain a DSN with a password. Metrics are labelled by route template, not raw path, so a scanner hitting random URLs cannot create unlimited label values.

**Try it:** start the core stack, stop Redis (`docker compose -f deploy/compose/docker-compose.yml stop redis`), and compare `/healthz` with `/readyz`. Then read `apps/api/health.py` to see why only one of them fails.

### 5. Pydantic `2.14.4` and pydantic-settings `2.16.3`

**In one line:** Pydantic validates and converts data into typed objects; pydantic-settings does the same for environment variables.

**Key ideas**
- `BaseModel` fields are validated on construction. Wrong types raise `ValidationError` with a clear path to the bad field.
- `Field(...)` adds limits (`max_length`, `ge`) and defaults. `Literal["a", "b"]` restricts a value to a set.
- `SecretStr` hides a value in `repr` and logs; read it with `.get_secret_value()` only where needed.
- `BaseSettings` reads env vars, with `env_prefix` so `PAP_REDIS_URL` fills `redis_url`. Typed DSNs (`PostgresDsn`, `RedisDsn`) fail at startup instead of at first use.
- `model_validate(dict)` builds from data you already have; `model_dump()` turns a model back into a dict.

**Template (repo, `apps/api/settings.py` trimmed)**

```python
from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, RedisDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PAP_", env_file=".env", extra="ignore")

    env: Literal["local", "ci", "staging", "prod"] = "local"
    database_url: PostgresDsn = Field(
        default=PostgresDsn("postgresql://pap:pap@localhost:6432/pap")
    )
    redis_url: RedisDsn = Field(default=RedisDsn("redis://localhost:6379/0"))
    broker_url: SecretStr = SecretStr("amqp://guest:guest@localhost:5672//")
    otel_capture_content: bool = False  # PII stays out of traces unless explicitly enabled


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

**How we used it:** every service reads `Settings` (`apps/api/settings.py`); request bodies such as `ChatRequest` are `BaseModel`s; the MCP server builds its `AuthSettings` with `model_validate` (`mcp_server/server.py`).

**Why this one:** FastAPI is built on it, and typed settings turn a missing or malformed env var into a startup error with the variable's name.

**Gotchas we hit:** on EKS the Helm chart set `PAP_ENV: burst`, which is not in the `Literal`, so the API crashed at startup. The fix was `staging` (Handoff, P8.3). That crash was the validation doing its job, early and loudly.

**Try it:** run `PAP_ENV=oops uv run python -c "from apps.api.settings import Settings; Settings()"` and read the error.

### 6. Server-Sent Events (SSE) streaming

**In one line:** one long HTTP response that sends small `event:` and `data:` frames as soon as tokens arrive, so the user sees text appear immediately.

**Key ideas**
- The format is plain text: `event: <name>\ndata: <json>\n\n`. The blank line ends a frame.
- Content type `text/event-stream`, and `Cache-Control: no-store` so no proxy buffers it.
- Send a `meta` frame first (cache hit or miss, model), then `delta` frames, then `done` or `error`. A client can always tell a clean end from a cut connection.
- Time to first token (TTFT) is the latency users feel; SSE is how you deliver it.

**Template (repo, `apps/api/chat.py:98-149` trimmed)**

```python
import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi.responses import StreamingResponse


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def tokens() -> AsyncIterator[str]:
    for t in ["Hel", "lo"]:
        yield t


def stream() -> StreamingResponse:
    async def events() -> AsyncIterator[str]:
        yield _sse("meta", {"cache": "miss", "model": "agent-fast"})
        try:
            async for delta in tokens():
                yield _sse("delta", {"text": delta})
        except Exception:
            yield _sse("error", {"error": "upstream unavailable"})  # never leak internals
            return
        yield _sse("done", {})

    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-store"}
    )
```

**How we used it:** `POST /v1/chat/stream` (`apps/api/chat.py:102`) streams through the tenant cache and LiteLLM.

**What it achieved:** first token p50 5 ms on an exact cache hit vs 87 ms on a miss (Locust, 50 users, mock upstream 50 ms; RESULTS Phase 4).

**Try it:** run `uv run pytest tests/gateway/test_chat_stream.py -q -vv`, then read `test_upstream_failure_is_an_sse_error` to see how a client tells a failed stream from a finished one.

### 7. OAuth 2.0, OIDC and JWT: Keycloak `26.4.2`, PyJWT `2.15.1`, cryptography `50.0.2`

**In one line:** Keycloak issues signed tokens; our services verify the signature and claims locally with PyJWT and the issuer's public keys (JWKS), and take the tenant only from the token.

**Key ideas**
- **OIDC** adds identity on top of OAuth 2.0. A service-to-service caller uses the **client credentials** grant: client id plus secret in, access token out.
- A **JWT** is `header.payload.signature`, base64url-encoded. The payload holds claims: `iss` (issuer), `aud` (audience), `sub` (subject), `exp` (expiry), and our custom `tenant_id`.
- **JWKS** is the issuer's public key set at a well-known URL. Each token's header names its key with `kid`. `PyJWKClient` fetches and caches it.
- **Asymmetric** (RS256, ES256) means only the issuer can sign and anyone can verify. **HS256** shares one secret, which is fine for a local load test but wrong next to a public JWKS.
- **Algorithm confusion:** never accept `none`, and never accept HS256 when keys come from a JWKS, or anyone with the public key can forge tokens.
- `leeway` tolerates small clock skew on `exp` and `nbf`.

**Template (repo, `apps/api/auth.py:43-81` trimmed)**

```python
from typing import Any

import jwt

_ASYMMETRIC = {"RS256", "RS384", "RS512", "PS256", "ES256", "ES384", "EdDSA"}


class Verifier:
    def __init__(self, issuer: str, audience: str, jwks_url: str) -> None:
        self.issuer, self.audience, self.algorithms = issuer, audience, ["RS256"]
        if not set(self.algorithms) <= _ASYMMETRIC:
            raise ValueError("JWKS keys need asymmetric algorithms")  # HS* would allow forgery
        self._jwks = jwt.PyJWKClient(jwks_url, cache_keys=True)

    def verify(self, token: str) -> str | None:
        try:
            claims: dict[str, Any] = jwt.decode(
                token,
                self._jwks.get_signing_key_from_jwt(token).key,
                algorithms=self.algorithms,
                audience=self.audience,
                issuer=self.issuer,
                leeway=30,
                options={"require": ["exp", "iss", "aud", "sub", "tenant_id"]},
            )
        except jwt.PyJWTError:
            return None
        return str(claims["tenant_id"])  # tenant comes only from a verified token
```

```bash
# Client credentials against the local Keycloak realm (auth profile)
curl -s -d grant_type=client_credentials -d client_id=pap-demo -d client_secret="$SECRET" \
  http://localhost:8080/realms/pap/protocol/openid-connect/token
```

**How we used it:** `apps/api/auth.py` for the API, `mcp_server/auth.py` (`JwtVerifier`) for the MCP server as an OAuth resource server, the compose `auth` profile for Keycloak (realm `pap`, client `pap-demo`), and `cryptography` EC keys to sign the A2A card (card 20).

**Why this one:** Keycloak is a real OIDC provider that runs in compose with no cloud account; Cognito was rejected as AWS-only (ADR 009). PyJWT is small and supports JWKS.

**Gotchas we hit:** a second terminal without `~/pap-burst.env` made Locust sign with its fallback secret, so every request got 401 (Handoff, P8.3 prep). The MCP `AuthSettings` needed the issuer as a plain string so a path-less issuer keeps no trailing slash, which the `iss` check compares exactly (`mcp_server/server.py` comment).

**Try it:** mint a test token with `uv run python -c "from tests.tokens import token; print(token('acme'))"` (it signs with a throwaway RSA key that stands in for Keycloak). Decode it without verifying, `jwt.decode(t, options={'verify_signature': False})`, find `tenant_id`, and then explain why the API must never read claims this way.

## Layer 3: data

### 8. PostgreSQL `17` with psycopg `3.3.9`

**In one line:** one database holds documents, chunks, vectors, full-text indexes, the ingest job ledger and the agent's checkpoints; psycopg 3 is the Python driver.

**Key ideas**
- **Transactions.** `with conn.transaction():` commits on success and rolls back on an exception. Keep them short.
- **Parameters, never f-strings.** `conn.execute("... WHERE tenant_id = %s", (tenant,))` sends values separately, so SQL injection is impossible.
- **Transaction-local settings.** `SELECT set_config('hnsw.ef_search', '40', true)` sets a value only until the transaction ends. The `true` is what makes it safe behind PgBouncer (card 10).
- **Advisory locks.** `pg_advisory_xact_lock(hashtext('name'))` is a named mutex inside the database. We use it so two workers starting at once cannot run migrations at the same time.
- **Full-text search (FTS).** A `tsvector` column of normalised words, a GIN index on it, a `tsquery` built from the user's text, ranked with `ts_rank_cd`. It is not BM25: there is no IDF saturation, so we label it "FTS" in results.
- **Generated columns.** `tsv tsvector GENERATED ALWAYS AS (...) STORED` keeps the search column in sync with no trigger.
- **Composite primary keys** with `tenant_id` first make tenancy part of the data model: every lookup is per tenant by construction.
- **Upserts and claims.** `UPDATE ... WHERE ... RETURNING 1` lets exactly one worker claim a job; zero rows back means someone else has it.

**Template (repo, `retrieval/store.py:22-60` trimmed)**

```python
import psycopg
from pgvector.psycopg import register_vector

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS chunks (
    tenant_id  text NOT NULL,
    chunk_id   text NOT NULL,
    doc_id     text NOT NULL,
    content    text NOT NULL,
    embedding  vector(384) NOT NULL,
    tsv        tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    PRIMARY KEY (tenant_id, chunk_id)
);
CREATE INDEX IF NOT EXISTS chunks_tsv_gin ON chunks USING gin (tsv);
"""


def migrate(dsn: str) -> None:
    with psycopg.connect(dsn, prepare_threshold=None) as conn, conn.transaction():
        # Two workers starting together would race on CREATE ... IF NOT EXISTS.
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('pap.migrate.chunks'))")
        conn.execute(SCHEMA)


def fts(dsn: str, tenant_id: str, query: str, k: int) -> list[tuple[str, float]]:
    with psycopg.connect(dsn, prepare_threshold=None) as conn:
        register_vector(conn)
        rows = conn.execute(
            """
            WITH q AS (
              SELECT replace(plainto_tsquery('english', %s)::text, '&', '|')::tsquery AS q
            )
            SELECT chunk_id, ts_rank_cd(tsv, q.q) AS r
            FROM chunks, q WHERE tenant_id = %s AND tsv @@ q.q
            ORDER BY r DESC LIMIT %s
            """,
            (query, tenant_id, k),
        ).fetchall()
    return [(r[0], float(r[1])) for r in rows]
```

**How we used it:** `retrieval/store.py` (schema 22-40, migration lock 56-60, dense search 90-129, FTS 131-149), `apps/ingest/jobs.py` (job ledger and `claim`), LangGraph's `AsyncPostgresSaver` for checkpoints (card 18), and Crunchy PGO on EKS (card 35).

**Why this one:** one Postgres for vectors, text search and state keeps tenant isolation in plain SQL and needs no second database to secure or back up. A separate vector database was rejected until we outgrow one Postgres (ADR 002).

**Gotchas we hit:** concurrent workers raced on `CREATE ... IF NOT EXISTS` during Phase 1B; the advisory lock fixed it, and the same pattern was reused around LangGraph's `setup()` (`agent/runner.py`). `plainto_tsquery` ANDs every word, which makes a long question match almost nothing; that is why our query turns the `&` into `|` (an OR over the words).

**Try it:** in `psql`, run `SELECT to_tsvector('english', 'Running dogs ran')` and `SELECT plainto_tsquery('english', 'dogs running')`. Notice the stemming, then check that `@@` matches.

### 9. pgvector `0.8.6` (pgvector-python `0.5.1`)

**In one line:** adds a `vector` column type, distance operators and approximate nearest-neighbour (ANN) indexes to Postgres.

**Key ideas**
- **Distance operators:** `<=>` cosine distance, `<->` L2, `<#>` negative inner product. Cosine similarity is `1 - (a <=> b)`.
- **HNSW** is a layered graph index. `m` is links per node and `ef_construction` is build-time search width; both trade build time and memory for recall. At query time `hnsw.ef_search` is how many candidates the search keeps.
- **The filtered-ANN trap:** the index finds the `ef_search` nearest rows first, and only then applies `WHERE tenant_id = ...`. A small tenant on a shared index gets back almost nothing.
- **Iterative scans** (new in 0.8): `hnsw.iterative_scan = relaxed_order` keeps walking the graph until enough rows pass the filter, capped by `hnsw.max_scan_tuples`. `relaxed_order` can return rows slightly out of order, so re-sort them.
- **Exact search** (index off) is the ground truth you measure recall against.
- `register_vector(conn)` teaches psycopg to send and receive numpy arrays as vectors.

**Template (repo, `retrieval/store.py:90-129` trimmed)**

```python
import numpy as np
import psycopg

INDEX = """
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON chunks
    USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
"""


def dense(
    conn: psycopg.Connection, tenant_id: str, q: np.ndarray, k: int
) -> list[tuple[str, float]]:
    with conn.transaction():
        conn.execute("SELECT set_config('hnsw.ef_search', %s, true)", ("40",))
        conn.execute("SELECT set_config('hnsw.iterative_scan', %s, true)", ("relaxed_order",))
        conn.execute("SELECT set_config('hnsw.max_scan_tuples', %s, true)", ("20000",))
        rows = conn.execute(
            """
            SELECT chunk_id, embedding <=> %s AS dist
            FROM chunks WHERE tenant_id = %s
            ORDER BY embedding <=> %s LIMIT %s
            """,
            (q, tenant_id, q, k),
        ).fetchall()
    rows.sort(key=lambda r: r[1])  # relaxed_order may emit slightly out-of-order rows
    return [(r[0], 1.0 - float(r[1])) for r in rows]
```

**How we used it:** the `chunks` table and HNSW index (`retrieval/store.py`), `pgvector/pgvector:0.8.6-pg17` in compose and CI, and a pgvector-enabled PGO cluster on EKS.

**What it achieved:** a 200-row tenant sharing an HNSW index with a 20,000-row tenant had recall@10 of **0.015**. With `iterative_scan=relaxed_order` it rose to **0.845** (RESULTS 1A). This is the single most interview-worthy number in the data layer.

**Why this one:** vectors next to the tenant column means isolation is one `WHERE`, and 0.8's iterative scan fixed filtered recall without a per-tenant index (ADR 002).

**Gotchas we hit:** the filtered-ANN collapse itself, found only because the test compared ANN results with exact search per tenant. Without a ground-truth comparison it would have looked like "retrieval is a bit weak for small customers".

**Try it:** read `test_filtered_ann_recall_needs_iterative_scan` in `tests/retrieval/test_store_integration.py:60-77`. It runs the same query with `iterative_scan="off"` and `"relaxed_order"` against exact search. Run it with the core stack up: `uv run pytest -m integration tests/retrieval -q -k iterative`.

### 10. PgBouncer `1.24.1` (transaction pooling)

**In one line:** a lightweight proxy that lets hundreds of app connections share a few real Postgres connections.

**Key ideas**
- Each Postgres connection is a process using several MB of memory, so you cannot open one per request at scale.
- **Session mode** gives a client one server connection until it disconnects: safe, but it saves little.
- **Transaction mode** hands a server connection to a client only for one transaction. It saves the most, but anything that lives on a session breaks: server-side prepared statements, `SET` without `LOCAL`, session advisory locks, `LISTEN`, temp tables.
- So the client must turn off automatic prepared statements (`prepare_threshold=None` in psycopg 3) and use transaction-local settings (`set_config(..., true)`).
- The app talks to port 6432 (PgBouncer); Postgres stays on 5432.

**Template (repo, `apps/api/settings.py` and `retrieval/store.py`)**

```python
import psycopg

# Through PgBouncer in transaction mode: no server-side prepared statements.
DSN = "postgresql://pap:pap@localhost:6432/pap"
with psycopg.connect(DSN, prepare_threshold=None) as conn, conn.transaction():
    conn.execute("SELECT set_config('statement_timeout', '2000', true)")  # LOCAL to this tx
    conn.execute("SELECT 1")
```

**How we used it:** the `pgbouncer` compose service, `database_url` defaulting to port 6432 (`apps/api/settings.py`), `prepare_threshold=None` on every psycopg connection, and the PGO `proxy.pgBouncer` block on EKS (`deploy/helm/pap/templates/postgres.yaml:31-33`).

**Why this one:** transaction mode gives the most connection reuse. We turned it on from day one, together with `prepare_threshold=None`, because forgetting that setting is what breaks LangGraph's checkpointer when pooling is added later (ADR 001).

**Gotchas we hit:** none in production, because the rule was set before the code that would break. That is the lesson: decide pooling mode before you write the data layer.

**Try it:** find `POOL_MODE: transaction` in `deploy/compose/docker-compose.yml`, then grep the repo for `prepare_threshold` and `set_config(` and explain why every hit is needed in this mode.

### 11. Redis `7.4` with redis-py `8.2.0`

**In one line:** an in-memory key-value server we use for per-tenant rate limits (Lua token buckets) and the tenant-scoped LLM response cache.

**Key ideas**
- Data types: strings, hashes, sorted sets, streams. Every key can have a TTL (`EXPIRE`, `PEXPIRE`).
- **Lua scripts run atomically** on the server: no other command runs in the middle, so read-modify-write is race-free across all API replicas.
- `register_script` sends the script once and calls it by hash (`EVALSHA`) after that.
- Use the server's clock (`redis.call('TIME')`), not each API pod's clock, so replicas agree on time.
- **Token bucket:** a bucket holds up to `cap` tokens and refills at `rate` per second; a request spends `cost`. It allows short bursts but enforces the average.
- **Key design is security.** Our keys always start with the tenant id, so tenant A's cache can never answer tenant B.

**Template (repo, `gateway/ratelimit.py:16-71` trimmed)**

```python
import redis.asyncio as aioredis

LUA = """
local cap = tonumber(ARGV[1]); local rate = tonumber(ARGV[2]); local cost = tonumber(ARGV[3])
local t = redis.call('TIME'); local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local s = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(s[1]) or cap; local ts = tonumber(s[2]) or now
tokens = math.min(cap, tokens + (now - ts) * rate / 1000)
local allowed = 0; local wait = 0
if tokens >= cost then tokens = tokens - cost; allowed = 1
else wait = math.ceil((cost - tokens) * 1000 / rate) end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('PEXPIRE', KEYS[1], math.ceil(cap * 1000 / rate) + 1000)
return {allowed, wait, math.floor(tokens)}
"""


async def take(r: aioredis.Redis, tenant: str, caller: str, per_minute: int) -> bool:
    script = r.register_script(LUA)
    allowed, _wait_ms, _left = await script(
        keys=[f"rl:{tenant}:{caller}:requests"], args=[per_minute, per_minute / 60.0, 1]
    )
    return bool(allowed)
```

**How we used it:** `gateway/ratelimit.py` (request and token buckets per tenant and caller), `gateway/cache.py` (exact cache key `"{prefix}:exact:{tenant}:{sha}"` at 83-86, semantic namespace at 88-92, the salient-term guard at 48-52), and a separate `noeviction` Redis for Langfuse.

**What it achieved:** exact cache hits gave first token p50 **5 ms** vs 87 ms on a miss. The semantic cache had 0 false hits out of 20 at threshold 0.9 with the salient guard, but added under 1 point of hit rate over exact matching (838 exact vs 6 semantic hits on a Zipf workload; RESULTS Phase 4).

**Why this one:** LiteLLM's own cache key has no tenant, so caching moved into our API (ADR 011). A numpy scan over 256 cached embeddings took 1.6 ms, so RedisVL was not needed.

**Gotchas we hit:** a semantic cache can return the answer for "refund policy for order 123" to "refund policy for order 456". The salient guard (numbers, ids and rare tokens must match exactly) is what makes 0 false hits possible.

**Try it:** with Redis up, set `PAP_TEST_REDIS_URL=redis://localhost:6379/0`, run `redis-cli MONITOR` in one terminal and `uv run pytest tests/gateway/test_ratelimit_cache.py -q` in another, and spot `EVALSHA` calls with tenant-prefixed keys.

## Layer 4: async ingestion

### 12. S3, SeaweedFS `4.01` and boto3 `1.44.12`

**In one line:** S3 is object storage (bucket plus key to bytes); SeaweedFS is an S3-compatible server we run locally; boto3 is the AWS SDK for Python.

**Key ideas**
- Objects are immutable blobs with metadata. The **ETag** changes when the content changes, so it is a free version id.
- `head_object` reads metadata without downloading, so you can reject a 5 GB file before fetching it.
- `endpoint_url` points boto3 at any S3-compatible server (SeaweedFS, MinIO, moto). `None` means real AWS.
- Error codes come back in `ClientError.response["Error"]["Code"]`: `404`, `NoSuchKey`, `AccessDenied`.
- On AWS, credentials should come from the environment or a role (IRSA on EKS), never from code.

**Template (repo, `apps/ingest/tasks.py:57-93` trimmed)**

```python
import boto3
import botocore.exceptions


class PoisonDocument(Exception):
    """Retrying will never help: send it to the dead-letter queue."""


def fetch_text(bucket: str, key: str, max_bytes: int, endpoint: str | None = None) -> str:
    s3 = boto3.client("s3", endpoint_url=endpoint, region_name="us-east-1")
    try:
        head = s3.head_object(Bucket=bucket, Key=key)
    except botocore.exceptions.ClientError as e:
        if str(e.response.get("Error", {}).get("Code", "")) in {"404", "NoSuchKey", "NotFound"}:
            raise PoisonDocument(f"missing object s3://{bucket}/{key}") from e
        raise  # anything else may be transient: let the caller retry
    if int(head["ContentLength"]) > max_bytes:
        raise PoisonDocument("object too large")
    body: bytes = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError as e:
        raise PoisonDocument("not UTF-8 text") from e
```

**How we used it:** the ingest task reads documents from S3 (`apps/ingest/tasks.py`), the idempotency key includes the ETag (`apps/ingest/jobs.py:28-33`), tests use moto (card 3), and on EKS pgBackRest writes backups to a real S3 bucket created by Terraform.

**Why this one:** S3 is the default landing zone for documents in most companies. SeaweedFS replaced MinIO locally only because the MinIO images could not be pulled (ADR 001).

**Gotchas we hit:** on EKS the pgBackRest `stanza-create` failed with exit code 31 because only the backup service accounts had the IAM role, not the Postgres instance's own service account. The role annotation had to move to the cluster's `spec.metadata` (Handoff, P8.3).

**Try it:** in the integration test, upload a file with invalid UTF-8 bytes and follow it to `ingest.dlq`.

### 13. RabbitMQ `4.2` (quorum queues, dead-lettering)

**In one line:** a message broker that holds ingestion jobs durably until a worker confirms it finished them.

**Key ideas**
- **Exchange, queue, binding, routing key:** producers publish to an exchange; bindings route messages to queues by key.
- **Acknowledgements:** a message stays "unacked" until the consumer acks it. If the consumer dies, the broker re-delivers it.
- **Quorum queues** are replicated with Raft and are the durable default in RabbitMQ 4. They also count deliveries.
- `x-delivery-limit`: after N deliveries a message is dead-lettered instead of looping forever.
- **Dead-letter exchange (DLX):** rejected or over-limit messages go to a DLQ that no worker consumes, where a human can inspect them.
- **Prefetch** limits how many unacked messages one consumer holds. With prefetch 1, a slow job never sits behind another worker's backlog.

**Template (repo, `apps/ingest/celery_app.py:24-46`)**

```python
from kombu import Exchange, Queue

INGEST_QUEUE, DLX, DLQ, DELIVERY_LIMIT = "ingest", "ingest.dlx", "ingest.dlq", 5


def ingest_queue() -> Queue:
    return Queue(
        INGEST_QUEUE,
        Exchange(INGEST_QUEUE, type="direct", durable=True),
        routing_key=INGEST_QUEUE,
        durable=True,
        queue_arguments={
            "x-queue-type": "quorum",
            "x-dead-letter-exchange": DLX,
            "x-dead-letter-routing-key": DLQ,
            "x-delivery-limit": DELIVERY_LIMIT,
        },
    )


def dead_letter_queue() -> Queue:
    # Declared but never consumed: poison messages wait here for a human.
    return Queue(
        DLQ,
        Exchange(DLX, type="direct", durable=True),
        routing_key=DLQ,
        durable=True,
        queue_arguments={"x-queue-type": "quorum"},
    )
```

(The constants match `apps/ingest/celery_app.py:18-21`.)

**How we used it:** the `rabbitmq` compose service and CI service (`rabbitmq:4.2-management-alpine`), topology in `apps/ingest/celery_app.py`.

**What it achieved:** in CI, 4 of 4 poison documents reached the DLQ, 10 of 10 duplicate uploads were de-duplicated, and throughput was 41 docs/s with the hash embedder (RESULTS 1B).

**Why this one:** per-message dead-lettering and delivery limits are built in. A Redis broker cannot dead-letter one message; Kafka is built for streams, not job queues; SQS with a redrive policy would win on AWS-native deploys (ADR 003).

**Try it:** open the management UI at `localhost:15672`, find `ingest.dlq`, and read a poison message's `x-death` header.

### 14. Celery `5.7.0` (with kombu)

**In one line:** a task queue library. You call `task.delay(...)` in the API, and a worker process runs the function later, with retries.

**Key ideas**
- **Late acks** (`task_acks_late=True`): ack after the task finishes, not when it starts, so a crash mid-task means re-delivery, not loss.
- `task_reject_on_worker_lost=True`: if the worker process is killed, the message is rejected and re-delivered instead of acked.
- `task_acks_on_failure_or_timeout=False`: an unexpected exception rejects the message (to the DLQ) instead of acking it away.
- `worker_prefetch_multiplier=1`: one message per worker slot at a time.
- **Retries:** `self.retry(exc=e, countdown=...)` for transient errors. Use **full-jitter backoff**, `uniform(0, min(cap, base * 2**n))`, so many workers do not retry in lockstep.
- **Poison vs transient:** a bad file never gets better, so `Reject(requeue=False)` sends it to the DLQ at once. A database blip does get better, so retry.
- **Idempotency:** a task can run twice (re-delivery). A key derived from tenant, bucket, key and ETag, plus a database claim, makes the second run a no-op.

**Template (repo, `apps/ingest/tasks.py` and `celery_app.py` trimmed)**

```python
import random

import psycopg
from celery import Celery, Task, shared_task
from celery.exceptions import Reject


class PoisonDocument(Exception):
    pass


def backoff(retries: int, base: float = 2.0, cap: float = 60.0) -> float:
    return random.uniform(0, min(cap, base * 2**retries))  # noqa: S311 - jitter, not crypto


def make_app(broker_url: str) -> Celery:
    app = Celery("pap-ingest", broker=broker_url)
    app.conf.update(
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        task_acks_on_failure_or_timeout=False,  # unknown failure -> DLQ, never silently acked
        worker_prefetch_multiplier=1,
        task_serializer="json",
        accept_content=["json"],
    )
    return app


@shared_task(bind=True, name="pap.ingest_document", acks_late=True, max_retries=None)
def ingest_document(self: Task, tenant_id: str, bucket: str, key: str, ikey: str) -> str:
    try:
        claimed = True  # jobs.claim(tenant_id, ikey): UPDATE ... RETURNING 1
    except psycopg.OperationalError as e:  # DB not reachable yet: retry, never drop
        raise self.retry(exc=e, countdown=backoff(self.request.retries), max_retries=10) from e
    if not claimed:
        return "duplicate"
    try:
        pass  # fetch_text, chunk, embed, upsert
    except PoisonDocument as e:
        raise Reject(str(e), requeue=False) from e  # -> dead-letter exchange
    return "done"
```

**How we used it:** `apps/ingest/celery_app.py:56-72` (config), `apps/ingest/tasks.py` (task, backoff at 38-41), `apps/ingest/jobs.py` (idempotency key and job ledger), the `ingest-worker` compose service.

**Why this one:** mature, well-known, and its ack settings map one to one onto RabbitMQ's dead-lettering. Requeue-on-unknown-error was rejected so a bug cannot hot-loop (ADR 003).

**Gotchas to know (from the design, ADR 003):** with late acks, Celery's default still acks a task that raised an unexpected exception, which silently loses the document. Setting `task_acks_on_failure_or_timeout=False` is easy to miss and essential.

**Try it:** start a worker, enqueue a document, `kill -9` the worker mid-task, start it again, and check the job ledger shows one `done` row, not two.

## Layer 5: retrieval models

### 15. fastembed `0.9.1` (bge-small embeddings, MiniLM cross-encoder) and numpy `2.5.5`

**In one line:** runs small embedding and reranking models on CPU through ONNX, with no PyTorch and no GPU.

**Key ideas**
- An **embedding model** (bi-encoder) maps text to a vector; similar meaning gives nearby vectors. `BAAI/bge-small-en-v1.5` gives 384 dimensions.
- **Query vs document embeddings:** bge models expect an instruction prefix on queries. `query_embed` adds it; `embed` does not. Mixing them up quietly lowers recall.
- A **cross-encoder reranker** reads the query and one passage together and scores relevance. It is far more accurate per pair and far slower, so it only reorders the top 20 to 50.
- Normalised vectors make cosine similarity a plain dot product (`a @ b`).
- Weights download on first use; bake them into the image or a cache volume.

**Template (repo, `retrieval/embedding.py:46-66` and `retrieval/rerank.py:16-22`)**

```python
import numpy as np
from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder

emb = TextEmbedding(model_name="BAAI/bge-small-en-v1.5")
docs = ["pgvector adds ANN indexes to Postgres", "RabbitMQ is a message broker"]
doc_vecs = [np.asarray(v, dtype=np.float32) for v in emb.embed(docs, batch_size=64)]
q = np.asarray(next(iter(emb.query_embed("vector search in postgres"))), dtype=np.float32)
scores = [float(q @ d) for d in doc_vecs]  # bge vectors are normalised: dot = cosine

reranker = TextCrossEncoder(model_name="Xenova/ms-marco-MiniLM-L-6-v2")
rerank_scores = list(reranker.rerank("vector search in postgres", docs))
```

**How we used it:** `retrieval/embedding.py` (`FastEmbedEmbedder`, with `HashEmbedder` for tests), `retrieval/rerank.py` (`FastEmbedReranker`), and tool retrieval in `agent/tool_retrieval.py` (Phase 3C). It is in the `eval` dependency group, which the Docker image installs.

**What it achieved:** on SciFact (200 queries), recall@20 was dense 0.925, hybrid 0.939, hybrid plus rerank 0.947, with all 95% CIs overlapping. Rerank cost 20 to 30 times the latency on CPU (p50 1.77 s), so it is off by default (RESULTS 1A, ADR 002). For tool retrieval, the same embedder kept recall@10 at 0.994 over 163 tools while cutting tool-spec tokens by 94% (RESULTS 3C).

**Gotchas we hit:** the rerank gain was inside the noise, which is only visible because we reported confidence intervals. "It went up" is not the same as "it is better".

**Try it:** embed one query with `embed` and again with `query_embed`, and compare the two vectors. The repo comment says `query_embed` adds bge's query instruction; this checks it (not checked for this tab).

### 16. Hybrid search: FTS plus vectors plus Reciprocal Rank Fusion

**In one line:** run keyword search and vector search separately, then merge the two ranked lists by rank alone.

**Key ideas**
- Keyword search finds exact terms (ids, rare names); vector search finds paraphrases. Each misses what the other catches.
- Their scores are on different scales (`ts_rank_cd` vs cosine), so adding them is meaningless.
- **RRF** ignores scores: each list gives a document `1 / (k + rank)`, and the sums are sorted. `k = 60` is the value from the original paper and our default.
- Take about 50 candidates from each side, fuse, then optionally rerank the top of the fused list.

**Template (repo, `retrieval/fusion.py:8-21`)**

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class Hit:
    chunk_id: str
    doc_id: str
    score: float
    content: str


def rrf(ranked_lists: list[list[Hit]], k: int = 60, top_k: int | None = None) -> list[Hit]:
    """Score = sum over lists of 1 / (k + rank). Rank-only, so no score calibration."""
    scores: dict[str, float] = {}
    first: dict[str, Hit] = {}
    for hits in ranked_lists:
        for rank, h in enumerate(hits, start=1):
            scores[h.chunk_id] = scores.get(h.chunk_id, 0.0) + 1.0 / (k + rank)
            first.setdefault(h.chunk_id, h)
    order = sorted(scores, key=lambda cid: (-scores[cid], cid))
    out = [Hit(cid, first[cid].doc_id, scores[cid], first[cid].content) for cid in order]
    return out[:top_k] if top_k else out
```

**How we used it:** `retrieval/fusion.py`, called from the retrieval pipeline with 50 candidates from each side (ADR 002).

**What it achieved:** hybrid beat dense by 0.014 recall@20 on SciFact (0.939 vs 0.925), within the confidence intervals. Contextual retrieval (Haiku-written chunk contexts) on top gave no gain and cost $0.67 (RESULTS 1A). The Research lab tab has the full ladder.

**Try it:** make a query that is just a document id. Compare where that document ranks in dense alone, FTS alone and fused.

## Layer 6: the LLM and the agent

### 17. Anthropic Python SDK `2.14.0` (Claude Haiku 5.5, Sonnet 5.5)

**In one line:** the official client for Claude's Messages API, which we use for the agent's planner, chunk contexts, the eval judge and the injection tests.

**Key ideas**
- **The API is stateless.** Every call sends the whole conversation: an optional `system`, then alternating `user` and `assistant` messages. Your code owns the history.
- **Content blocks.** A message is a list of typed blocks: `text`, `tool_use`, `tool_result`, `thinking`. Read blocks by `type`, never by position.
- **The tool loop.** You describe tools with a JSON Schema. When the model wants one, the response ends with `stop_reason == "tool_use"` and holds `tool_use` blocks (`id`, `name`, `input`). You run the tools and send **all** results back in **one** `user` message as `tool_result` blocks with the matching `tool_use_id`. Repeat until the stop reason is not `tool_use`.
- **Stop reasons** to handle: `end_turn` (done), `tool_use`, `max_tokens` (cut off), `refusal` (check this before reading content), `pause_turn`.
- **Usage** on every response: `input_tokens`, `output_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`. This is how you count cost and enforce budgets.
- **Prompt caching.** `"cache_control": {"type": "ephemeral"}` on a block caches the prompt prefix up to that block. It is a prefix match: any changed byte before the marker is a miss, and short prefixes silently do not cache. Check `cache_read_input_tokens` to confirm it works.
- **Thinking and effort differ per model.** `output_config={"effort": "low"}` trades depth for speed and cost. Per the API docs on 2026-11-29 (not measured here): Haiku 5.5 accepts `thinking={"type": "disabled"}` at effort `high` or below; Sonnet 5.5 rejects `disabled` (it offers `between_tools` instead); Opus 5.5 cannot turn thinking off at all, so you lower effort. Sonnet 5.5 and Opus 5.5 also reject a forced `tool_choice`.
- **Replay assistant blocks unchanged**, thinking blocks included. Editing history can break newer models' checks on earlier thinking.
- `anthropic.Anthropic(max_retries=5)` retries rate limits and server errors with backoff. The key comes from `ANTHROPIC_API_KEY`, never from code.

**Template (sketch of the tool loop, shaped like `agent/model.py:76-150`)**

```python
from typing import Any

import anthropic

client = anthropic.Anthropic(max_retries=5)  # reads ANTHROPIC_API_KEY from the environment

TOOLS = [
    {
        "name": "search",
        "description": "Search this tenant's documents. Returns passages tagged [doc_id].",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    }
]


def search(query: str) -> str:
    return "[doc-1] pgvector 0.8 added iterative index scans."


messages: list[dict[str, Any]] = [{"role": "user", "content": "What did pgvector 0.8 add?"}]
for _ in range(5):  # a hard step budget, like the agent graph's max_steps
    resp = client.messages.create(
        model="claude-haiku-5-5",
        max_tokens=1024,
        system="Answer only from tool results. Cite [doc_id].",
        thinking={"type": "disabled"},  # Haiku 5.5 allows this at effort high or below
        output_config={"effort": "low"},
        tools=TOOLS,
        messages=messages,
    )
    if resp.stop_reason == "refusal":
        break
    messages.append(
        {"role": "assistant", "content": [b.model_dump(exclude_none=True) for b in resp.content]}
    )
    if resp.stop_reason != "tool_use":
        break
    results = [
        {"type": "tool_result", "tool_use_id": b.id, "content": search(**b.input)}
        for b in resp.content
        if b.type == "tool_use"
    ]
    messages.append({"role": "user", "content": results})  # every result in one message
```

**Template (repo, `retrieval/contextual.py:109-140` trimmed): caching a long document across many calls**

```python
import anthropic

client = anthropic.Anthropic()
DOC_PROMPT = "<document>\n{doc}\n</document>"
CHUNK_PROMPT = "Situate this chunk within the document in one or two sentences:\n{chunk}"


def chunk_context(doc_text: str, chunk_text: str) -> str:
    resp = client.messages.create(
        model="claude-haiku-5-5",
        max_tokens=200,
        thinking={"type": "disabled"},
        output_config={"effort": "low"},
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": DOC_PROMPT.format(doc=doc_text),
                        "cache_control": {"type": "ephemeral"},  # same doc for every chunk
                    },
                    {"type": "text", "text": CHUNK_PROMPT.format(chunk=chunk_text)},
                ],
            }
        ],
    )
    if resp.stop_reason == "refusal":
        return ""
    print(resp.usage.cache_read_input_tokens)  # > 0 from the second chunk on
    return " ".join(b.text for b in resp.content if b.type == "text").strip()
```

(The prompt strings above are shortened stand-ins; the real `DOC_PROMPT` and `CHUNK_PROMPT`, version `v2`, are in `retrieval/contextual.py:26-36`.)

**How we used it:** `agent/model.py` (`AnthropicModel`, the `ChatModel` seam, `cost_usd` at 49), `retrieval/contextual.py` (chunk contexts with the cached document), `evals/judge.py` (the judge), and `evals/agent/run.py:53` (`HAIKU_EXTRA` with thinking off and low effort). The `ScriptedModel` behind the same seam lets CI run the whole agent for $0.

**Why this one:** the user chose Claude Haiku for evals because the Groq free tier was too rate-limited. Haiku is cheap enough to run an eval on every PR. The `ChatModel` seam means the agent never imports a vendor SDK directly, so `GatewayModel` (card 22) could replace it.

**What it achieved:** all paid eval API spend for the project was about $1.4 (COSTS). Contextual retrieval cost $0.67 of Haiku and gave no recall gain (RESULTS 1A). Haiku as the judge reached Cohen's kappa 0.827 against 100 human labels (RESULTS 6A).

**Gotchas we hit:** compaction rebuilds old assistant turns from `tool_calls`, which drops their raw provider blocks; whether that passes newer models' checks on replayed thinking is UNVERIFIED (`agent/compaction.py:6-7`). A `refusal` is mapped to `[refused]` with no tool calls, so the graph cannot act on a half-refused turn (`agent/model.py`).

**Try it:** run the cached-document template on one long document with three chunks and print `cache_creation_input_tokens` and `cache_read_input_tokens` for each call. (This spends a few cents of API credit.)

### 18. LangGraph `1.2.24` with the Postgres checkpointer `3.2.1`

**In one line:** builds the agent as an explicit state machine of nodes and edges, saves state after every step, and can pause for a human and resume later, even on another machine.

**Key ideas**
- **State** is a `TypedDict`. A field annotated with a reducer, such as `Annotated[list, operator.add]`, is appended to instead of replaced, which is how `messages` grows.
- **Nodes** are functions that take the state and return a partial update. **Edges** connect them; **conditional edges** call a router function that names the next node.
- A **super-step** is one round of node runs. After each one, the **checkpointer** saves the state under `thread_id`.
- **Durability:** `"async"` (the default) writes step N's checkpoint while step N+1 runs; `"sync"` waits for the write. Pass it on every `invoke` and `stream` call.
- **Human in the loop:** `interrupt(payload)` inside a node stops the run and saves it. `Command(resume=value)` on the same `thread_id` continues, and `interrupt` returns `value`. The node runs again from its first line on resume, so put `interrupt` first and keep side effects after it.
- `AsyncPostgresSaver.from_conn_string(dsn)` gives a durable checkpointer; `setup()` creates its tables.
- Budgets (steps, tokens, dollars) belong in the graph as state plus routing, so running out leads to a `degrade` node that returns a partial answer, not a crash.

**Template (sketch, shaped like `agent/graph.py:240-447` and `agent/runner.py`)**

```python
import operator
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

MAX_STEPS = 6


class State(TypedDict, total=False):
    tenant_id: str
    messages: Annotated[list[dict[str, Any]], operator.add]
    steps: int
    status: str


def plan(state: State) -> State:
    steps = state.get("steps", 0) + 1
    if steps > MAX_STEPS:
        return {"steps": steps, "status": "degraded"}
    if any(m["role"] == "tool" for m in state.get("messages", [])):
        answer = {"role": "assistant", "content": "ticket created"}
        return {"steps": steps, "status": "done", "messages": [answer]}
    call = {"id": "c1", "name": "create_ticket", "args": {"title": "disk full"}}
    return {
        "steps": steps,
        "messages": [{"role": "assistant", "content": "", "tool_calls": [call]}],
    }


def route(state: State) -> str:
    if state.get("status") == "degraded":
        return "degrade"
    if state.get("status") == "done":
        return END
    return "approve"


def approve(state: State) -> State:
    decision = interrupt({"tool_calls": state["messages"][-1]["tool_calls"]})  # first line
    return {} if decision.get("approved") else {"status": "rejected"}


def after_approve(state: State) -> str:
    return END if state.get("status") == "rejected" else "act"


def act(state: State) -> State:
    call = state["messages"][-1]["tool_calls"][0]
    return {"messages": [{"role": "tool", "tool_call_id": call["id"], "content": "ok"}]}


def degrade(state: State) -> State:
    return {"status": "done", "messages": [{"role": "assistant", "content": "partial answer"}]}


g = StateGraph(State)
g.add_node("plan", plan)
g.add_node("approve", approve)
g.add_node("act", act)
g.add_node("degrade", degrade)
g.add_edge(START, "plan")
g.add_conditional_edges("plan", route, ["approve", "degrade", END])
g.add_conditional_edges("approve", after_approve, ["act", END])
g.add_edge("act", "plan")
g.add_edge("degrade", END)
graph = g.compile(checkpointer=InMemorySaver())  # AsyncPostgresSaver in production

cfg = {"configurable": {"thread_id": "acme:run-1"}}  # tenant in the thread id
graph.invoke({"tenant_id": "acme", "messages": []}, cfg, durability="sync")  # pauses
graph.invoke(Command(resume={"approved": True}), cfg, durability="sync")  # resumes
```

(The sketch simply ends on a rejection. The real graph records the rejection in the audit log and answers every flagged call with a rejection message, so the transcript stays valid and the model can re-plan; `approve` also handles a resumed checkpoint with nothing left to review, `agent/graph.py:248-280`.)

**Template (repo, `agent/runner.py:12-34`): the durable checkpointer**

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

DURABILITY: Literal["sync"] = "sync"  # "async" lost 8 of 30 checkpoints under SIGKILL


@asynccontextmanager
async def postgres_checkpointer(dsn: str) -> AsyncIterator[AsyncPostgresSaver]:
    async with AsyncPostgresSaver.from_conn_string(dsn) as saver:
        async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as lock:
            await lock.execute("SELECT pg_advisory_lock(hashtext('pap.migrate.checkpoints'))")
            try:
                await saver.setup()  # migrations; concurrent workers would race without the lock
            finally:
                await lock.execute("SELECT pg_advisory_unlock(hashtext('pap.migrate.checkpoints'))")
        yield saver


def run_config(tenant_id: str, run_id: str) -> dict[str, Any]:
    return {"configurable": {"thread_id": f"{tenant_id}:{run_id}"}}
```

**How we used it:** `agent/graph.py` (`build_graph` at 61, nodes start, plan, approve, act, degrade and reflect at 436-447), `agent/state.py` (the state with `operator.add` reducers), `agent/runner.py` (checkpointer, durability, thread id), and `agent_a2a/server.py` (an A2A task runs one graph invocation).

**Why this one:** a hand-built `StateGraph` beat the prebuilt `create_react_agent` because budgets and approval need explicit routing. The interrupt sits in its own `approve` node before `act`, because an interrupt inside `act` would re-run tool calls on resume (ADR 004).

**What it achieved:** checkpointing costs about 2.4 ms per super-step (run p50 74.7 ms with AsyncPostgresSaver vs 21.1 ms in memory). Under SIGKILL mid-tool, **8 of 30** runs lost their checkpoint with `durability="async"` and **0 of 30** with `"sync"`. Compaction cut peak context from 17,755 to 4,668 estimated tokens in a scripted 12-tool run (RESULTS 2B).

**Gotchas we hit:** the async-durability loss, found only by the kill-and-resume test. The pins are exact (`langgraph==1.2.24` plus its checkpoint packages), so an upgrade cannot change these semantics without a reviewed diff.

**Try it:** run the sketch, print the result of the first `invoke` and find the `__interrupt__` entry. Then change `durability` to `"exit"` and read the LangGraph docs on what it saves and when.

## Layer 7: tools, agents and governance

### 19. Model Context Protocol (MCP), Python SDK `mcp 2.3.0`

**In one line:** a standard way for an agent host to discover and call tools on a separate server, so one tool server works with any MCP client.

**Key ideas**
- **Roles:** the host (our agent) runs an MCP **client**; the **server** exposes tools, resources and prompts. Messages are JSON-RPC 2.0.
- **Transports:** stdio for local processes, **Streamable HTTP** for network servers (one `POST /mcp` endpoint).
- **Tools** have a name, a description and an input schema, which the SDK builds from Python type hints. **Annotations** (`readOnlyHint`, `destructiveHint`, `openWorldHint`) tell clients and gateways how risky a tool is.
- **Stateless mode** (`stateless_http=True`) drops the session id, so any replica can answer any request, and `json_response=True` returns plain JSON instead of an SSE stream.
- **Auth:** the server is an OAuth **resource server**. It validates bearer tokens, requires scopes, and publishes metadata pointing clients at the authorization server.
- **Transport security:** an allowlist of `Host` headers blocks DNS-rebinding attacks on a server bound to a local port.

**Template (repo, `mcp_server/server.py:26-68` trimmed)**

```python
import asyncio
from typing import Any

from mcp.server import MCPServer
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.applications import Starlette

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


def build_server(verifier: Any, issuer_url: str) -> MCPServer:
    mcp = MCPServer(
        "pap-retrieval",
        instructions="Search and read this tenant's documents. Cite [doc_id].",
        token_verifier=verifier,
        auth=AuthSettings.model_validate(
            {
                "issuer_url": issuer_url,  # a plain string keeps a path-less issuer exact
                "resource_server_url": verifier.audience,
                "required_scopes": ["pap:search"],
                "validate_token_resource": True,
            }
        ),
    )

    @mcp.tool(name="search", description="Search documents.", annotations=READ_ONLY)
    async def search_docs(query: str) -> str:
        return await asyncio.to_thread(lambda: f"results for {query}")  # sync work off the loop

    return mcp


def build_app(mcp: MCPServer, allowed_hosts: list[str]) -> Starlette:
    return mcp.streamable_http_app(
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(allowed_hosts=allowed_hosts),
    )
```

(The scope matches `SCOPE` in `mcp_server/auth.py:19`. In the repo each tool calls `current_tenant()`, which reads the tenant from the verified token.)

**How we used it:** `mcp_server/server.py` (the retrieval server with `search` and `fetch_doc`), `mcp_server/auth.py` (JWT verification and the tenant context), `mcp_server/app.py`, and `mcp_server/gateway.py` (the governing proxy in front, card 21).

**Why this one:** stateless means horizontal scaling with no session store, and the tenant comes only from the token, never from a header or an argument the model could set (ADR 007, spec version 2026-07-28).

**What it achieved:** a direct call p50 2.63 ms vs 6.07 ms through the governing proxy (RESULTS 3B).

**Gotchas we hit:** pip-audit flagged five CVEs in `mcp 2.0.1`, so the pin moved to `2.3.*` (ADR 007). The issuer URL had to stay a string because a URL type added a trailing slash that broke the exact `iss` comparison.

**Try it:** run `uv run pytest tests/mcp -q -vv` and read `test_tenant_comes_only_from_the_token` (`tests/mcp/test_mcp.py:101`). Its integration twin, `test_search_through_gateway_is_tenant_scoped`, runs the same check through the gateway with the core stack up.

### 20. Agent2Agent (A2A), `a2a-sdk 1.3.1`

**In one line:** a protocol for one agent to discover another agent and hand it a task; our research agent publishes a signed "agent card" and answers tasks over JSON-RPC.

**Key ideas**
- The **Agent Card** is a JSON document at `/.well-known/agent-card.json`: name, provider, skills, the RPC endpoint and which auth schemes it accepts. It is how a client discovers what an agent can do.
- **Tasks** have a lifecycle (submitted, working, completed, failed, canceled). A server-side **AgentExecutor** receives the request context and reports progress through a `TaskUpdater` onto an `EventQueue`.
- Results come back as **artifacts** made of **parts** (text, data, files).
- **Signed cards:** the card is signed with JWS over its RFC 8785 canonical JSON form. The protected header names the key (`kid`), the algorithm (`alg`) and where to fetch keys (`jku`).
- A verifier must accept only the expected algorithm and only keys from a `jku` it already trusts. Otherwise an attacker can substitute their own key.

**Template (repo, `agent_a2a/card.py:88-108`): sign and verify the card**

```python
import json
from collections.abc import Callable
from typing import Any

import jwt
from a2a.types import AgentCard
from a2a.utils.signing import ProtectedHeader, create_agent_card_signer, create_signature_verifier
from cryptography.hazmat.primitives.asymmetric import ec

ALG = "ES256"


def sign_card(card: AgentCard, key: ec.EllipticCurvePrivateKey, kid: str, jku: str) -> AgentCard:
    header: ProtectedHeader = {"kid": kid, "alg": ALG, "jku": jku, "typ": "JOSE"}
    return create_agent_card_signer(key, header)(card)  # type: ignore[arg-type]


def jwks(key: ec.EllipticCurvePrivateKey, kid: str) -> dict[str, Any]:
    pub = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(key.public_key()))
    pub.update({"kid": kid, "alg": ALG, "use": "sig"})
    return {"keys": [pub]}  # public half only


def verifier_from_jwks(keyset: dict[str, Any], *, trusted_jku: str) -> Callable[[AgentCard], None]:
    keys = {k["kid"]: jwt.PyJWK(k) for k in keyset.get("keys", [])}

    def provider(kid: str | None, jku: str | None) -> jwt.PyJWK:
        if jku != trusted_jku or kid not in keys:
            raise jwt.InvalidKeyError(f"untrusted key kid={kid!r} jku={jku!r}")
        return keys[kid]

    return create_signature_verifier(provider, [ALG])
```

**How we used it:** `agent_a2a/card.py` (card, signing, JWKS), `agent_a2a/server.py:88-123` (`GraphExecutor`: one LangGraph run per task, tenant from the authenticated user, a read-only role so a task can never pause for approval).

**Why this one:** an unsigned card can be swapped by anyone between the two agents. ES256 with a trusted `jku` blocks algorithm confusion and key substitution; tests cover tampering, a missing signature, a forged key under the same `kid` and an untrusted `jku` (ADR 008).

**Gotchas we hit:** our package was first called `a2a/`, which shadowed the SDK's own `a2a` import. It is now `agent_a2a/` (ADR 008).

**Try it:** in a Python shell, build a card, sign it, change one character of its description, and run the verifier. Then sign with a fresh key under the same `kid` and confirm it is rejected too.

### 21. mcp-rbac-gateway `0.2.0` (your library, imported as `mcp_rbac_gateway`)

**In one line:** the zero-trust layer between the agent and every tool: a default-deny role policy, argument rules, human approval for risky tools, injection checks on results, and an audit row for every call.

**Key ideas**
- **Policy as config** (`sentinel.yaml`): roles with `allow` lists, `inherits`, `require_approval`, and per-argument rules (`required`, `max_length`, `pattern`, `deny_pattern`). `default_action: deny` means anything unlisted is refused.
- **Visibility:** a role is only shown the tools it may use, so the model is never offered the rest.
- **The call pipeline:** `check_call` (policy, argument rules, approval) → run the tool → `check_result` (redaction and injection scoring) → `record` (audit). The library's `@guard` decorator does the same steps; we call them one by one so the audit row carries tenant, request and trace ids.
- **Approvals** go through an `ApprovalBroker`; an HTTP route resolves them. In the graph, approval is a LangGraph `interrupt` (card 18), so it survives restarts.
- **`StatelessHttpProxy`** puts the same policy in front of a remote MCP server over HTTP.

**Template (repo, `sentinel.yaml` trimmed)**

```yaml
version: 1
default_agent: anonymous
default_action: deny
agents:
  anonymous:
    deny: ["*"]
  researcher:
    token_env: PAP_MCP_RESEARCHER_TOKEN
    allow: [search, fetch_doc, calculator]
    arguments:
      fetch_doc:
        doc_id: {required: true, max_length: 200, deny_pattern: "\\.\\./|^/|[\\x00-\\x1f]"}
  operator:
    inherits: [researcher]
    allow: [create_ticket]
    require_approval: [create_ticket]
```

**Template (sketch, condensed from `agent/governance.py:145-206`)**

```python
import asyncio
from typing import Any

from mcp_rbac_gateway import AuditDecision, RequestMeta, Sentinel


async def governed_call(
    sentinel: Sentinel, tool: Any, tenant_id: str, role: str, args: dict[str, Any], call_id: str
) -> str:
    async def record(verdict: Any, **kw: Any) -> None:
        await sentinel.record(
            verdict,
            transport="langgraph",
            session_id=f"tenant:{tenant_id}",
            request_id=call_id,
            meta=RequestMeta(traceparent=None),  # the repo injects the current trace's traceparent
            **kw,
        )

    verdict = await sentinel.check_call(role, tool.spec.name, args)
    if not verdict.allowed:
        await record(verdict)
        return f"error: tool_denied {verdict.reason}"
    result = await asyncio.to_thread(tool.fn, tenant_id, verdict.arguments)
    check = sentinel.check_result(result)
    if check.blocked:
        await record(verdict, decision=AuditDecision.BLOCKED_INJECTION, reason=check.reason)
        return "error: tool_denied blocked_injection"
    await record(verdict, result=check.payload, result_check=check)
    return str(check.payload)
```

**How we used it:** `sentinel.yaml` (roles), `agent/governance.py` (the step-by-step pipeline, approvals, visibility), `mcp_server/gateway.py` (`StatelessHttpProxy` in front of the MCP server, with a required approval token so its approvals route is never open).

**Why this one:** it is the user's own library, built for exactly this layer. Calling the steps directly (instead of `@guard` on each tool) was chosen because audit rows need tenant, request and trace ids (ADR 006).

**What it achieved:** governance costs p50 2.08 ms per tool call, including policy, scans and a SQLite audit write (RESULTS 3A).

**Gotchas we hit:** two open items are recorded honestly: the approvals API takes the approver's name from the request body, and pending approvals are not tenant-filtered, because the library's broker is global in versions below 0.3 (ADR 009). A library fix for both is the natural next release.

**Try it:** add `calculator` to `anonymous` in a copy of `sentinel.yaml`, load it with `Governance.from_yaml(path)`, and check what `visible("anonymous", tools)` returns before and after.

## Layer 8: the LLM gateway and model serving

### 22. LiteLLM proxy `1.110.0`

**In one line:** one OpenAI-compatible endpoint in front of every model (Claude, our vLLM box, mocks), with routing, retries and fallbacks set in one YAML file.

**Key ideas**
- **Virtual model names.** Callers ask for `agent-default` or `local-vllm`; the YAML maps each name to a real provider and model. Swapping a model is a config change.
- **Fallbacks:** if `local-vllm` fails, retry on `agent-fast` (Haiku). Removing the line makes it fail closed instead.
- `num_retries` and `timeout` at the router level.
- `drop_params: true` removes parameters a provider does not support instead of erroring.
- **Privacy settings:** `turn_off_message_logging` keeps prompts and completions out of proxy logs.
- `allowed_routes` exposes only chat completions, health and model listing, not the admin API.
- The master key comes from the environment (`os.environ/LITELLM_MASTER_KEY`).

**Template (repo, `gateway/litellm.yaml` trimmed)**

```yaml
model_list:
  - model_name: agent-default
    litellm_params: {model: anthropic/claude-sonnet-5-5, api_key: os.environ/ANTHROPIC_API_KEY}
  - model_name: agent-fast
    litellm_params: {model: anthropic/claude-haiku-5-5, api_key: os.environ/ANTHROPIC_API_KEY}
  - model_name: local-vllm
    litellm_params: {model: hosted_vllm/local-llm, api_base: os.environ/VLLM_API_BASE,
                     api_key: os.environ/VLLM_API_KEY}
router_settings:
  num_retries: 1
  timeout: 60
  fallbacks:
    - agent-default: [agent-fast]
    - local-vllm: [agent-fast]  # GPU box down -> paid Haiku; drop this line to fail closed
litellm_settings:
  drop_params: true
  turn_off_message_logging: true  # no prompts or completions in proxy logs (PII)
  cache: false                    # our cache is tenant-scoped, in the API
general_settings:
  master_key: os.environ/LITELLM_MASTER_KEY
  disable_spend_logs: true
  allowed_routes: ["/chat/completions", "/v1/chat/completions", "/health/liveliness",
                   "/health/readiness", "/v1/models", "/models"]
```

**How we used it:** `gateway/litellm.yaml`, our own `pap-litellm:dev` image, the `litellm` compose service, `gateway/client.py` and `gateway/agent_model.py` (`GatewayModel`, so the agent can call any model through the proxy).

**Why this one:** one OpenAI-compatible API for Claude, self-hosted vLLM and mocks; Envoy AI Gateway and Kong were the alternatives. We use it for routing only: its cache key has no tenant and its upstream image runs as root, so caching and rate limits live in our API and we build our own image (ADR 011).

**What it achieved:** the compose-smoke CI job calls `local-vllm` through the proxy against the mock, which is the only automated check of the `hosted_vllm` route. The latency the LiteLLM hop adds in front of vLLM is NOT MEASURED (Handoff, P7.3).

**Gotchas we hit:** version choice is a supply-chain decision. On 2026-11-27, 1.110.0 had no known advisories and was pinned over the two-day-old 1.111.0 as a one-week cooldown; 1.107.0 is banned (ADR 011).

**Try it:** with the core stack up, call the proxy with model `mock-flaky` and watch the response come from `mock` through the fallback.

### 23. vLLM `0.34.0` (prefix caching, EAGLE-3 speculative decoding)

**In one line:** a high-throughput server for open-weight models with an OpenAI-compatible API; we ran Llama-3.1-8B-Instruct on one rented L40S GPU.

**Key ideas**
- **PagedAttention:** the KV cache (each request's attention memory) is stored in fixed-size blocks, like virtual memory pages, so many requests share GPU memory with little waste.
- **Continuous batching:** new requests join the running batch at every decode step instead of waiting for a batch to finish.
- **Prefix caching:** requests that start with the same tokens (a long shared system prompt) reuse those KV blocks, so the prompt is computed once. It mainly cuts time to first token.
- **Speculative decoding (EAGLE-3):** a small draft head proposes several tokens; the big model checks them in one pass. Accepted tokens are free speed. It cuts time per output token (TPOT).
- **Metrics that matter:** TTFT (time to first token), TPOT (time per output token), output tokens per second, at several concurrency levels.
- Key flags: `--max-model-len`, `--gpu-memory-utilization`, `--max-num-seqs`, `--enable-prefix-caching`, `--speculative-config`.

**Template (repo, `serving/vllm.env` and `serving/serve.sh:14-28` trimmed)**

```bash
MODEL=meta-llama/Llama-3.1-8B-Instruct
EAGLE3_DRAFT=yuhuili/EAGLE3-LLaMA3.1-Instruct-8B
vllm serve "$MODEL" --served-model-name local-llm \
  --max-model-len 8192 --gpu-memory-utilization 0.90 --max-num-seqs 64 \
  --api-key "$VLLM_API_KEY" --port 8000 \
  --enable-prefix-caching \
  --speculative-config '{"method":"eagle3","model":"'"$EAGLE3_DRAFT"'","num_speculative_tokens":3}'
```

**How we used it:** `serving/serve.sh` and `serving/run_all.sh` (four arms: baseline, prefix, eagle3, prefix plus eagle3), `serving/bench.py` (streaming TTFT and TPOT at concurrency 1, 8 and 32 with a shared prompt of about 1.8k tokens), `docs/runbooks/vllm.md`, and the `local-vllm` route in LiteLLM.

**What it achieved (RESULTS 7.3, L40S at $1.09/h):** at concurrency 32, throughput went from **97** tok/s (baseline) to **862** with prefix caching and **1,103** with prefix caching plus EAGLE-3. TTFT p50 at c=32 fell from 2,962 ms to 161 ms. EAGLE-3 halved TPOT at c=1 (21.5 to 10.2 ms, acceptance 2.71) and, unexpectedly, still added 28% at c=32. Recommended default: prefix plus EAGLE-3.

**Why this one:** the SPEC pin, and LiteLLM's best-trodden self-hosted path. SGLang, TGI, TensorRT-LLM (per-GPU engine builds) and Ollama were the alternatives (ADR 013).

**Gotchas we hit:** `--disable-log-requests` was removed in 0.34, so every arm would have failed at startup until it was dropped. On the RunPod box, environment exports made before `tmux new` were lost inside tmux, and `uv sync` removed a pip-installed vLLM from the shared venv (War stories tab).

**Try it:** without a GPU, read `serving/bench.py` and work out which number in the results table each function produces. With a GPU, follow `docs/runbooks/vllm.md` and compare your numbers with ours.

## Layer 9: seeing it run

### 24. OpenTelemetry: SDK `1.45.2`, GenAI semantic conventions `0.66b2`, Collector contrib `0.140.0`

**In one line:** the vendor-neutral standard for traces (and logs and metrics); our services emit spans, the Collector cleans and routes them, and any backend can read them.

**Key ideas**
- A **trace** is one request's journey; a **span** is one timed step in it, with attributes and a parent. Context propagates across services in the `traceparent` header.
- **Resource** attributes (`service.name`, `deployment.environment.name`) say which service produced a span.
- **TracerProvider** plus **BatchSpanProcessor** plus an **exporter** (OTLP over HTTP) is the SDK pipeline. Batching keeps export off the request path.
- **Auto-instrumentation** (`FastAPIInstrumentor`) creates a span per HTTP request; you add your own spans for LLM calls and tool calls.
- **GenAI semantic conventions** standardise attribute names: `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`. Any GenAI-aware backend understands them.
- The **Collector** is a separate process: receivers (OTLP), processors (`memory_limiter`, `batch`, `attributes` to delete fields), exporters (Langfuse, Loki). It is where you enforce rules for every service at once.
- **Content capture is a privacy decision.** Prompts and completions can contain PII, so they stay off by default.

**Template (repo, `apps/api/telemetry.py:28-48` trimmed)**

```python
from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor


def build_tracer_provider(service: str, env: str, endpoint: str | None) -> TracerProvider:
    provider = TracerProvider(
        resource=Resource.create({"service.name": service, "deployment.environment.name": env})
    )
    if endpoint:  # unset in unit tests: spans are not exported
        exporter = OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces")
        provider.add_span_processor(BatchSpanProcessor(exporter))
    return provider


def instrument(app: FastAPI, provider: TracerProvider) -> None:
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(
        app, tracer_provider=provider, excluded_urls="healthz,readyz,metrics"
    )
```

**Template (repo, `agent/graph.py:172-178` trimmed): a GenAI span**

```python
from opentelemetry import trace
from opentelemetry.semconv._incubating.attributes import gen_ai_attributes as ga

tracer = trace.get_tracer("pap.agent")
with tracer.start_as_current_span("chat claude-haiku-5-5") as span:
    span.set_attribute(ga.GEN_AI_OPERATION_NAME, "chat")
    span.set_attribute(ga.GEN_AI_PROVIDER_NAME, "anthropic")
    span.set_attribute(ga.GEN_AI_REQUEST_MODEL, "claude-haiku-5-5")
    span.set_attribute("pap.tenant_id", "acme")  # tenant on every span, never the prompt
    span.set_attribute(ga.GEN_AI_USAGE_INPUT_TOKENS, 1234)
```

(The repo writes the tenant key through its `TENANT` constant, `"pap.tenant_id"`, in `agent/telemetry.py:14`.)

**Template (repo, `deploy/compose/otel/config.yaml`): the Collector as a PII filter**

```yaml
processors:
  batch: {}
  memory_limiter: {check_interval: 1s, limit_mib: 256}
  attributes/strip_pii:
    actions:
      - {key: gen_ai.input.messages, action: delete}
      - {key: gen_ai.output.messages, action: delete}
      - {key: gen_ai.system_instructions, action: delete}
      - {key: http.request.header.authorization, action: delete}
service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [memory_limiter, attributes/strip_pii, batch]
      exporters: [debug, otlphttp/langfuse]
    logs:
      receivers: [otlp]
      processors: [memory_limiter, batch]
      exporters: [otlphttp/loki]
```

**How we used it:** `apps/api/telemetry.py` (provider and FastAPI instrumentation), `agent/telemetry.py` and `agent/graph.py:172` (GenAI spans for model and tool calls), `agent/governance.py` (passes `traceparent` into audit rows), `deploy/compose/otel/config.yaml`.

**Why this one:** one standard from the app to any backend, and the Collector deletes content attributes as defence in depth even if a client sends them. The app also defaults `otel_capture_content=false` (ADR 001). OTel metrics through the Collector were rejected for now: one service did not need the extra hop.

**Try it:** read `tests/test_telemetry.py`, which builds the app with an in-memory span exporter, then add a print of each finished span's name and attributes and run it with `-s`.

### 25. Langfuse v4 (with ClickHouse `25.12`)

**In one line:** an LLM-focused trace viewer: each agent run appears as a tree of model and tool calls with tokens, latency and cost.

**Key ideas**
- Langfuse v4 accepts **OTLP** directly, so the app does not need the Langfuse SDK. The Collector exports to its OTLP endpoint with HTTP Basic auth built from the project's public and secret keys.
- It reads the GenAI attributes (card 24) to show model, tokens and cost.
- Its storage is ClickHouse (a column store for analytics), plus its own Redis and an S3 bucket. Its Redis must use `noeviction`, so it is separate from the cache Redis.
- Use it to answer "why was this run slow or expensive?" by drilling from the slowest trace into the step that took the time.

**Template (repo, `deploy/compose/otel/config.yaml` exporter)**

```yaml
exporters:
  otlphttp/langfuse:
    endpoint: ${env:LANGFUSE_OTLP_ENDPOINT}
    headers: {Authorization: "Basic ${env:LANGFUSE_AUTH}"}  # base64("public_key:secret_key")
```

**How we used it:** the `llmobs` compose profile (`langfuse-web`, ClickHouse, `langfuse-redis` with `noeviction`, and an S3 init job), and `scripts/compose_smoke.sh --llmobs` to boot and check it.

**What it achieved:** the full stack including Langfuse came up healthy in 25 s in Phase 0 (RESULTS Phase 0).

**Why this one:** open source, self-hostable in compose, and OTLP-native, so traces stay vendor-neutral (ADR 001).

**Try it:** boot with `--llmobs`, send a few requests to the API, and find their traces in the Langfuse UI. Check that no prompt text or `Authorization` header appears in any span.

### 26. Prometheus `3.7.3`, prometheus-client `0.26.0`, Grafana `12.2.1`, Loki `3.5.7`

**In one line:** Prometheus scrapes numeric metrics from `/metrics`, Grafana draws dashboards and alerts from them, and Loki stores logs that Grafana can search next to the metrics.

**Key ideas**
- **Metric types:** a Counter only goes up (requests, errors); a Histogram counts observations into buckets (latency), so you can compute p50 and p95 later; a Gauge goes up and down.
- **Labels** split a metric (`method`, `route`, `status`). Every distinct label combination is a separate time series, so never use unbounded values (raw paths, user ids) as labels.
- **PromQL:** `rate(pap_http_requests_total[5m])` gives per-second rate; `histogram_quantile(0.95, sum by (le) (rate(pap_http_request_duration_seconds_bucket[5m])))` gives p95.
- Prometheus **pulls** from targets on a schedule; Loki receives logs **pushed** to it (from the Collector over OTLP here).
- Grafana dashboards can be provisioned from JSON files, so they live in git.

**Template (repo, `apps/api/telemetry.py:16-22` and `apps/api/chat.py:32-34`)**

```python
from prometheus_client import Counter, Histogram

HTTP_REQUESTS = Counter("pap_http_requests_total", "HTTP requests", ["method", "route", "status"])
HTTP_LATENCY = Histogram(
    "pap_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],  # route TEMPLATE such as /v1/docs/{id}, never the raw path
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
CACHE_RESULTS = Counter("pap_llm_cache_total", "LLM cache lookups", ["result"])

CACHE_RESULTS.labels(result="exact").inc()
HTTP_LATENCY.labels(method="POST", route="/v1/chat/stream").observe(0.087)
```

**How we used it:** metrics in `apps/api/telemetry.py` and `apps/api/chat.py` (cache results, rate-limit refusals, stream outcomes), `deploy/compose/prometheus/`, the provisioned dashboard `deploy/compose/grafana/dashboards/pap-api.json`, and Loki fed by the Collector's logs pipeline.

**Gotchas we hit:** labelling by raw path would let a scanner hitting random URLs create unlimited series; there is a test that proves route templates are used (ADR 001).

**Try it:** open Grafana, then write the PromQL for "cache hit ratio over 5 minutes" from `pap_llm_cache_total`.

### 27. Locust `2.47.0`

**In one line:** a load tester where each simulated user is a Python class, so realistic traffic (auth, popular and unique questions, streaming) is plain code.

**Key ideas**
- `HttpUser` is one simulated user; `@task` methods are what it does; `wait_time` is think time between tasks.
- `on_start` runs once per user, for example to build its auth header.
- `catch_response=True` lets you decide what counts as a failure (a stream that ends without `done` is a failure even with status 200).
- Run headless with `-u` users, `-r` spawn rate, `-t` duration, and `--csv` to save stats files you can commit as evidence.
- A **Zipf-like** mix (a few popular questions asked often, plus unique ones) is how you test a cache honestly.

**Template (sketch, condensed from `loadtest/locustfile.py:19-80`)**

```python
import os
import random
import time

import jwt
from locust import HttpUser, between, task

SECRET = os.environ["LOAD_JWT_SECRET"]  # HS256 only for load tests; never next to a JWKS
POPULAR = [f"Summarise the onboarding policy section {i}" for i in range(20)]
WEIGHTS = [1 / (i + 1) for i in range(20)]  # Zipf-like popularity


def _token(tenant: str, sub: str) -> str:
    claims = {"iss": "pap", "aud": "pap-api", "sub": sub, "tenant_id": tenant}
    claims |= {"scope": "pap:chat", "exp": int(time.time()) + 3600}
    return jwt.encode(claims, SECRET, algorithm="HS256")


class ChatUser(HttpUser):
    wait_time = between(0.5, 1.5)

    def on_start(self) -> None:
        self.headers = {"Authorization": f"Bearer {_token('t1', 'u1')}"}

    @task
    def chat(self) -> None:
        popular = random.random() < 0.7  # noqa: S311 - load mix, not crypto
        q = random.choices(POPULAR, WEIGHTS)[0] if popular else f"unique {time.time_ns()}"
        body = {"model": "mock", "messages": [{"role": "user", "content": q}], "max_tokens": 64}
        with self.client.post(
            "/v1/chat/stream", json=body, headers=self.headers, stream=True, catch_response=True
        ) as r:
            if b"event: done" not in r.content:
                r.failure("stream ended without done")
```

```bash
uvx locust==2.47.0 -f loadtest/locustfile.py --headless -u 100 -r 10 -t 600s \
  -H "http://$HOST" --only-summary --csv deploy/results/scale
```

**How we used it:** `loadtest/locustfile.py` for the Phase 4 cache test (50 users) and every Phase 8 drill on EKS (scale, chaos); raw CSVs are committed in `deploy/results/p8.3/`.

**What it achieved:** on EKS, 230 req/s with **0 failures in 137,649 requests**, p50 260 ms, p95 390 ms, p99 560 ms, from India over the internet to two spot t3.large nodes (RESULTS 8.3).

**Gotchas we hit:** a terminal without `~/pap-burst.env` signed tokens with the wrong secret, so every request failed with 401. Every terminal now sources the same env file (Handoff, P8.3 prep).

**Try it:** run the locustfile for 60 s against the core stack with model `mock` and compare the `exact` and `miss` counts it prints with the cache counter in Grafana.

## Layer 10: build and ship

### 28. Docker and Docker Compose profiles

**In one line:** Docker packages the API into an image that runs the same everywhere; Compose starts the whole local stack (18 services) with one command, in profiles so you start only what you need.

**Key ideas**
- **Multi-stage builds:** a build stage installs dependencies; the final stage copies only the result, so build tools never ship.
- **Layer caching:** copy the lockfile and install dependencies before copying source, so a code change does not reinstall everything.
- **Non-root with a fixed uid:** `USER app` plus a pinned uid, because Kubernetes' `runAsNonRoot` can only verify a numeric uid.
- `HEALTHCHECK` lets Compose (and you) see when the app is really up.
- **Build secrets** (`--mount=type=secret`) pass a CA bundle or token to one step without baking it into a layer.
- **Compose profiles** group services: `core` (Postgres, PgBouncer, Redis, RabbitMQ, SeaweedFS S3, the API, the ingest worker, the mock LLM, LiteLLM), `obs` (Collector, Prometheus, Loki, Grafana), `llmobs` (Langfuse with ClickHouse and its own Redis), `auth` (Keycloak), and `full` (everything).
- `depends_on` with `condition: service_healthy` starts services in order of readiness, not just order of launch.

**Template (repo, `Dockerfile`, a few COPY lines trimmed)**

```dockerfile
# syntax=docker/dockerfile:1
FROM python:3.12-slim AS build
# Optional extra CA for builds behind a TLS-inspecting proxy; never baked into a layer.
ARG CA_SETUP='if [ -f /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca SSL_CERT_FILE=/run/secrets/extra_ca; fi'
RUN --mount=type=secret,id=extra_ca sh -c "$CA_SETUP; pip install --no-cache-dir uv==0.11.32"
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock README.md ./
# Dependencies first: this layer is reused until the lockfile changes.
RUN --mount=type=secret,id=extra_ca sh -c "$CA_SETUP; uv sync --frozen --no-dev --group eval --no-install-project"
COPY apps ./apps
COPY retrieval ./retrieval
COPY agent ./agent
# ... the other packages and sentinel.yaml ...
RUN --mount=type=secret,id=extra_ca sh -c "$CA_SETUP; uv sync --frozen --no-dev --group eval"

FROM python:3.12-slim
# Pull Debian security fixes newer than the base image (Trivy gates HIGH/CRITICAL with a fix).
RUN apt-get update -o APT::Update::Error-Mode=any && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
RUN groupadd --system --gid 999 app && useradd --system --uid 999 --gid app --home /app app
WORKDIR /app
COPY --from=build --chown=app:app /app /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)" || exit 1
CMD ["uvicorn", "--factory", "apps.api.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
```

```bash
docker build -t pap-api:dev .
docker build --platform linux/amd64 -t pap-api:burst .   # for EKS nodes from an ARM laptop
scripts/compose_smoke.sh            # core profile, asserts the Phase 0 acceptance checks
scripts/compose_smoke.sh --llmobs   # plus Langfuse
```

**How we used it:** `Dockerfile`, `deploy/compose/docker-compose.yml` (18 services, 9 health-gated dependencies), `scripts/compose_smoke.sh`, and the `compose-smoke` CI job.

**Gotchas we hit:** on EKS the pods failed with `CreateContainerConfigError` because `runAsNonRoot` cannot verify a named user. The fix pinned uid 999 in the Dockerfile and set `runAsUser: 999` in the chart (Handoff, P8.3). Locally, SeaweedFS replaced MinIO because MinIO's images could not be pulled (ADR 001).

**Try it:** `docker run --rm pap-api:dev id` and confirm it prints uid 999.

### 29. GitHub Actions, pip-audit `2.10.1` and Trivy `0.69.3`

**In one line:** every push runs the gate, integration tests, security scans and, for agent or retrieval changes, a paid eval gate; nothing merges red.

**Key ideas**
- A **workflow** is YAML in `.github/workflows/`, triggered `on:` events such as `pull_request`, `push` and `workflow_dispatch`, optionally filtered by `paths`.
- **Service containers** (`services:`) give a job a real Redis, Postgres or RabbitMQ.
- `permissions: {contents: read}` gives the job's token least privilege. `concurrency` with `cancel-in-progress` stops stale runs.
- **Secrets** (`${{ secrets.ANTHROPIC_API_KEY }}`) are injected at run time and masked in logs; only jobs that need them get them.
- **pip-audit** checks resolved dependencies against vulnerability databases; **Trivy** scans the built image (OS packages and libraries) and the IaC config.
- Pin tool versions (uv `0.11.32`, `aquasec/trivy:0.69.3`) so CI cannot change under you.

**Template (repo, `.github/workflows/ci.yml` and `security.yml` trimmed)**

```yaml
name: ci
on:
  pull_request:
  push: {branches: [main]}
permissions: {contents: read}
concurrency:
  group: ci-${{ github.ref }}
  cancel-in-progress: true
jobs:
  lint-type-test:
    runs-on: ubuntu-24.04
    timeout-minutes: 10
    services:
      redis:
        image: redis:7.4-alpine
        ports: ["6379:6379"]
        options: --health-cmd "redis-cli ping" --health-interval 2s --health-retries 30
    env:
      PAP_TEST_REDIS_URL: redis://localhost:6379/0
    steps:
      - uses: actions/checkout@v5
      - uses: astral-sh/setup-uv@v7
        with: {version: "0.11.32", enable-cache: true}
      - run: uv sync --frozen --python 3.12
      - run: uv run ruff check .
      - run: uv run ruff format --check .
      - run: uv run mypy apps retrieval evals agent mcp_server agent_a2a guardrails gateway serving
      - run: uv run pytest -q
  pip-audit:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v5
      - uses: astral-sh/setup-uv@v7
      - run: uv export --frozen --no-dev --no-emit-project -o requirements.txt
      - run: uvx pip-audit==2.10.1 -r requirements.txt --disable-pip
```

```bash
# Trivy from its pinned image (fewer moving parts than a marketplace action)
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock aquasec/trivy:0.69.3 \
  image --scanners vuln --severity CRITICAL,HIGH --ignore-unfixed --exit-code 1 pap-api:scan
```

**How we used it:** nine workflows: `ci`, `compose-smoke`, `security`, `infra` (terraform fmt and validate, tflint, helm lint, kubeconform), and five eval workflows (`eval-retrieval`, `eval-agent`, `eval-tools`, `eval-security`, `eval-gate`). `eval-gate` runs only when `agent/`, `evals/` or `retrieval/` change.

**What it achieved:** pip-audit caught five CVEs in `mcp 2.0.1` before it shipped (ADR 007). The master reference PR passed all six checks it triggered.

**Try it:** open the latest `security` run on GitHub and read the Trivy table. Then run the same `docker run aquasec/trivy...` command locally against `pap-api:dev`.

## Layer 11: cloud and Kubernetes

### 30. Terraform `1.13.4` with the AWS provider `6.20.0` (VPC, EKS `1.34`, IAM/IRSA, S3, ECR, KMS, Budgets)

**In one line:** describes the whole AWS environment as code, so `terraform apply` builds it in minutes and `terraform destroy` removes every billable piece.

**Key ideas**
- **Resources** are things to create (`aws_eks_cluster`); **data sources** read existing things (`aws_iam_policy_document`); **variables** and **outputs** are the module's inputs and results.
- **State** records what Terraform created. We kept it local because the cluster lives for hours; a long-lived environment needs remote state (S3 plus locking).
- `plan` shows the diff; `apply` makes it; `destroy` removes it. Read every plan.
- **Version pins:** `required_version = "~> 1.13.0"` accepts only 1.13.x; the provider is pinned exactly.
- **IRSA (IAM Roles for Service Accounts):** the cluster has an OIDC provider; an IAM role trusts tokens for one Kubernetes service account. Pods get short-lived AWS credentials with no keys in secrets.
- **Cost guards in code:** spot instances, public subnets with no NAT gateway, one AZ for nodes, and an AWS Budget that emails at 50% and 100%.
- Things created outside Terraform (an ALB made by the Load Balancer Controller, EBS volumes made by the CSI driver) are not in state and must be deleted first, or `destroy` fails or leaves cost behind.

**Template (repo, `deploy/terraform/eks/main.tf:143-216` trimmed): a spot node group and an IRSA role**

```hcl
resource "aws_eks_node_group" "this" {
  cluster_name    = aws_eks_cluster.this.name
  node_group_name = "default"
  node_role_arn   = aws_iam_role.node.arn
  subnet_ids      = [aws_subnet.public[0].id]
  capacity_type   = var.node_capacity_type # "SPOT"
  instance_types  = [var.node_instance_type] # "t3.large"
  disk_size       = 30

  scaling_config {
    desired_size = var.node_count
    min_size     = 1
    max_size     = var.node_count
  }
}

data "aws_iam_policy_document" "irsa" {
  for_each = local.irsa # e.g. pgbackrest = "system:serviceaccount:pap:pap-db-*"
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.eks.arn]
    }
    condition {
      test     = "StringLike"
      variable = "${local.oidc_host}:sub"
      values   = [each.value]
    }
    condition {
      test     = "StringEquals"
      variable = "${local.oidc_host}:aud"
      values   = ["sts.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "irsa" {
  for_each           = local.irsa
  name               = "${var.name}-${replace(each.key, "_", "-")}"
  assume_role_policy = data.aws_iam_policy_document.irsa[each.key].json
}
```

```bash
scripts/burst_preflight.sh   # free, read-only checks: tool pins, quota, EKS version, env vars
scripts/burst_up.sh          # terraform apply + add-ons + Argo CD + the app
scripts/burst_destroy.sh     # ALB and EBS first, then terraform destroy, then a leftover and bill check
```

**How we used it:** `deploy/terraform/eks` (VPC, EKS with KMS-encrypted secrets, spot node group, add-ons, IRSA for EBS CSI, the Load Balancer Controller and pgBackRest, the S3 backup bucket, ECR, Secrets Manager, the Budget at `main.tf:294`), `deploy/terraform/k3s` (a one-node alternative), and the scripts above. CI runs `terraform fmt`, `validate` and `tflint` in `infra.yml`.

**Why this one:** raw resources instead of the `terraform-aws-modules/eks` module, because every line is readable and auditable for a cluster that lives a few hours (ADR 014).

**What it achieved:** the whole burst (cluster, load test, chaos, restore drill, teardown) cost **$0.64** of AWS, and teardown was verified empty (RESULTS 8.3).

**Gotchas we hit:** AWS CLI v2's pager would hang the scripts, so both set `AWS_PAGER=""`; `~> 1.13.0` refuses Terraform 1.14, so the preflight checks the binary; the IRSA role annotation had to cover the Postgres instance's own service account (card 35). The War stories tab lists all twelve burst problems.

**Try it:** run `terraform -chdir=deploy/terraform/eks init -backend=false && terraform -chdir=deploy/terraform/eks validate`, then read `burst_destroy.sh` and explain why the ALB goes before `terraform destroy`.

### 31. Kubernetes and Helm (chart `deploy/helm/pap`)

**In one line:** Kubernetes keeps the declared number of healthy pods running; Helm templates the YAML so one chart serves local, k3s and EKS with different values files.

**Key ideas**
- **Deployment** (desired pods), **Service** (stable address), **Ingress** (outside traffic; an AWS ALB on EKS), **ConfigMap** and **Secret** (config).
- **Probes:** readiness decides whether a pod gets traffic (`/readyz`); liveness decides whether to restart it (`/healthz`). Never point liveness at a dependency check.
- **Resources:** requests reserve CPU and memory for scheduling; limits cap them. CPU autoscaling is computed against requests.
- **Security context:** `runAsNonRoot` with a numeric `runAsUser`, `readOnlyRootFilesystem`, `allowPrivilegeEscalation: false`, `capabilities: drop [ALL]`.
- **PodDisruptionBudget:** keeps at least N pods up during voluntary disruptions such as node drains.
- **Helm:** `templates/` plus `values.yaml`; `{{ .Values.x }}` substitutes, `include` reuses named templates, `toYaml | nindent` embeds blocks. `helm lint` and `helm template` check it offline; `kubeconform -strict` validates the rendered YAML against the schemas.

**Template (repo, `deploy/helm/pap/templates/api.yaml` trimmed)**

```yaml
spec:
  template:
    spec:
      securityContext:
        runAsNonRoot: true
        runAsUser: 999  # numeric: kubelet cannot verify a named USER (app) is non-root
        runAsGroup: 999
      containers:
        - name: api
          image: {{ include "pap.image" . }}
          ports: [{name: http, containerPort: 8000}]
          readinessProbe:
            httpGet: {path: /readyz, port: http}
          livenessProbe:
            httpGet: {path: /healthz, port: http}
          resources: {{- toYaml .Values.api.resources | nindent 12 }}
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities: {drop: [ALL]}
---
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: pap-api
spec:
  minAvailable: 1
  selector:
    matchLabels: {app.kubernetes.io/name: pap-api}
```

(Trimmed from `api.yaml:29-84`. The repo's comment on the PDB: the chaos drill kills one API pod at a time, and this keeps at least one serving.)

```bash
helm lint deploy/helm/pap
helm template pap deploy/helm/pap -f deploy/helm/pap/values-eks.yaml | kubeconform -strict -summary
scripts/check_manifests.sh   # what CI runs
```

**How we used it:** `deploy/helm/pap` (api, mock LLM, Redis, KEDA ScaledObject, ALB Ingress for EKS, the PGO PostgresCluster), `values.yaml` and `values-eks.yaml`.

**What it achieved:** kubeconform passed 26 of 26 rendered resources in strict mode before anything ran on AWS (Handoff, Phase 8). On EKS, 6 pods held 230 req/s with 0 failures (RESULTS 8.3).

**Gotchas we hit:** `CreateContainerConfigError` from `runAsNonRoot` with a named user (fixed with uid 999), and `PAP_ENV: burst` failing the settings `Literal` and crashing the API (card 5). ECR tags are immutable, so a fixed image needs a new tag (Handoff, P8.3).

**Try it:** render the chart with `values-eks.yaml` and find the Ingress annotations that make the Load Balancer Controller build an ALB.

### 32. Argo CD (chart `9.1.0`)

**In one line:** GitOps: Argo CD watches a path in git and keeps the cluster equal to it, so a deploy is a commit and a manual change is undone.

**Key ideas**
- An **Application** names a source (repo, revision, path, Helm values) and a destination (cluster, namespace).
- **Sync policy** `automated` applies changes without a click; `prune: true` deletes what was removed from git; `selfHeal: true` reverts drift made by hand.
- `ServerSideApply=true` lets large CRDs and field ownership work cleanly; `CreateNamespace=true` creates the target namespace.
- The UI shows health and diff per resource, which is the fastest way to see why a rollout is stuck.

**Template (repo, `deploy/argocd/application.yaml` trimmed)**

```yaml
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: pap
  namespace: argocd
spec:
  project: default
  syncPolicy:
    automated: {prune: true, selfHeal: true}
    syncOptions: [CreateNamespace=true, ServerSideApply=true]
  destination:
    server: https://kubernetes.default.svc
    namespace: pap
  source:
    repoURL: ${REPO_URL}
    targetRevision: ${GIT_REVISION}
    path: deploy/helm/pap
    helm:
      valuesObject:  # burst_up.sh appends values-eks.yaml here (envsubst, indented)
```

**How we used it:** `deploy/argocd/application.yaml`, installed by `scripts/burst_up.sh`. Add-ons (KEDA, Chaos Mesh, PGO, the Load Balancer Controller) are plain Helm installs; only the app is GitOps (ADR 014).

**Gotchas we hit:** with `selfHeal` on, a `kubectl patch` to fix a pod is reverted within moments. The fix has to go into git (or the values) instead (Handoff, P8.3).

**Try it:** read `scripts/burst_up.sh:67`, which renders this file with `envsubst` and appends `values-eks.yaml` under `valuesObject`. Then find the value in `values-eks.yaml` that turns on the ALB Ingress.

### 33. KEDA `2.18.1` with metrics-server `3.13.0`

**In one line:** autoscaling for Kubernetes: a ScaledObject says when to add or remove pods; KEDA turns it into a Horizontal Pod Autoscaler.

**Key ideas**
- A **ScaledObject** targets a Deployment with `minReplicaCount`, `maxReplicaCount` and one or more **triggers**.
- **Triggers** can be CPU or memory (read from metrics-server) or external signals such as queue length, Prometheus queries or cron. Queue-based scaling is KEDA's main advantage over a plain HPA.
- CPU `Utilization` is a percentage of the pod's CPU **request**, so wrong requests mean wrong scaling.
- Scale-down is deliberately slower than scale-up to avoid flapping.

**Template (repo, `deploy/helm/pap/templates/scaledobject.yaml`, values from `values.yaml:23-27`)**

```yaml
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata:
  name: pap-api
spec:
  scaleTargetRef: {name: pap-api}
  minReplicaCount: 2
  maxReplicaCount: 6
  triggers:
    - type: cpu
      metricType: Utilization
      metadata:
        value: "60"
```

**What it achieved:** under load, pods went 2 → 4 → 6 in about 1.5 to 2 minutes and back to 2 about 5.5 minutes after the load stopped (RESULTS 8.3). Six was the cap, so the next step is right-sizing `maxReplicas` against node capacity (Handoff follow-ups).

**Why this one:** ADR 014 records KEDA on a CPU trigger for this drill. What KEDA adds over a plain HPA is event triggers, such as RabbitMQ queue depth for the ingest workers, without changing tools (that second point is synthesis, not from the ADR).

**Try it:** write a second trigger of type `rabbitmq` for the ingest worker on the `ingest` queue and validate it with kubeconform (it will not run without a broker, which is fine for this exercise).

### 34. Chaos Mesh `2.7.3`

**In one line:** injects failures into a Kubernetes cluster on purpose (killed pods, network delay, CPU stress) so you measure resilience instead of assuming it.

**Key ideas**
- Experiments are CRDs: **PodChaos** (pod-kill, pod-failure, container-kill), NetworkChaos, StressChaos, and more.
- A **Schedule** repeats an experiment (`@every 60s`); `concurrencyPolicy: Forbid` stops overlaps.
- **Selectors** pick targets by namespace and labels; `mode: one` hits one random matching pod.
- Run chaos under load, or you learn nothing: the interesting number is the error rate users see while pods die.

**Template (repo, `deploy/chaos/pod-kill.yaml`)**

```yaml
apiVersion: chaos-mesh.org/v1alpha1
kind: Schedule
metadata:
  name: pap-api-pod-kill
  namespace: pap
spec:
  schedule: "@every 60s"
  type: PodChaos
  historyLimit: 10
  concurrencyPolicy: Forbid
  podChaos:
    action: pod-kill
    mode: one
    selector:
      namespaces: [pap]
      labelSelectors:
        app.kubernetes.io/name: pap-api
```

**What it achieved:** with one API pod killed every 60 s under load, **0.24%** of requests failed, all of them ALB 502 or 504 responses, with p95 430 ms (RESULTS 8.3).

**Gotchas we hit:** the Chaos Mesh webhook returned Forbidden under EKS access entries until the chart was installed with `dashboard.securityMode=false` (`scripts/burst_up.sh:55`). The 0.24% points at the fix: a `preStop` drain plus an ALB readiness gate, so the load balancer stops sending traffic before the pod dies (Handoff follow-ups).

**Try it:** sketch the `lifecycle.preStop` block and the readiness-gate annotation you would add to `api.yaml`, and predict which of the 0.24% they remove.

### 35. Crunchy Postgres Operator (PGO `5.8.2`) and pgBackRest

**In one line:** PGO runs production Postgres on Kubernetes from one `PostgresCluster` resource; pgBackRest is the backup engine it uses to stream backups and WAL to S3 and restore from them.

**Key ideas**
- An **operator** is a controller that turns a custom resource into the many pods, services, secrets and jobs a real database needs, and keeps them correct.
- `PostgresCluster` declares the version, instances and replicas, storage, a **PgBouncer** proxy, and **backups**.
- **pgBackRest** takes full and incremental backups plus continuous WAL archiving to a repo (S3 here), so you can restore to a point in time. A **stanza** is pgBackRest's name for one database's backup set.
- Credentials for S3 come from IRSA (`repo1-s3-key-type: web-id`), so no AWS keys live in the cluster.
- **A backup you have not restored is not a backup.** The drill restores into a new cluster from the S3 repo (`dataSource.pgbackrest`) and checks that a marker row written before the backup is there.
- **RTO** (recovery time objective) is how long restore takes; **RPO** is how much data you can lose.

**Template (repo, `deploy/pgbackrest/restore-cluster.yaml` trimmed)**

```yaml
apiVersion: postgres-operator.crunchydata.com/v1beta1
kind: PostgresCluster
metadata:
  name: pap-db-restore
  namespace: pap
spec:
  metadata:  # the instance ServiceAccount needs the IRSA role too
    annotations:
      eks.amazonaws.com/role-arn: ${PGBACKREST_ROLE_ARN}
  postgresVersion: 17
  dataSource:
    pgbackrest:
      stanza: db
      global:
        repo1-path: /pgbackrest/pap-db/repo1
        repo1-s3-key-type: web-id
      repo:
        name: repo1
        s3:
          bucket: ${PGBACKREST_BUCKET}
          endpoint: s3.${AWS_REGION}.amazonaws.com
          region: ${AWS_REGION}
  instances:
    - name: instance1
      replicas: 1
```

(The full file also declares storage and its own backup repo.)

**How we used it:** `deploy/helm/pap/templates/postgres.yaml` (the main cluster with pgvector, PgBouncer and pgBackRest to S3), `deploy/pgbackrest/restore-cluster.yaml` and `restore_drill.sh` (restore, marker check, RTO written as JSON).

**Why this one:** PGO's native backup engine is pgBackRest, and it runs the same on any cluster. RDS and CloudNativePG were the alternatives (ADR 014).

**What it achieved:** the restore drill found the marker (`marker_found: 1`). RTO was reported as 429 s, inflated by an IRSA retry gap; a clean run should take about 60 s (ESTIMATE, RESULTS 8.3).

**Gotchas we hit:** `stanza-create` exit code 31 because only the pgBackRest service accounts had the IAM role, so the annotation moved to the cluster's `spec.metadata`; and the drill raced PGO's Job creation until it polled for the Job (Handoff, P8.3).

**Try it:** read `restore_drill.sh` and write down each step it waits for, in order. Then explain what RPO this setup gives you, and what in the config decides it.

## Layer 12: proving it with evals

### 36. The eval toolkit: BEIR SciFact, HotpotQA, paired bootstrap, Cohen's kappa, an LLM judge

**In one line:** the statistics and datasets that decide whether a change ships: measure on a fixed question set, compare per question, put a confidence interval on the difference, and only trust a judge that agrees with humans.

**Key ideas**
- **Retrieval metrics:** recall@k (did the right passage appear in the top k?) on a labelled set. We used SciFact from the BEIR benchmark.
- **Answer metrics:** token F1 against a gold answer on HotpotQA (multi-hop questions), plus a judged "correct" label.
- **Paired comparison:** score both versions on the same questions and bootstrap the per-question differences. Pairing cancels out question difficulty, so you need far fewer questions than an unpaired test.
- **Bootstrap CI:** resample the differences with replacement many times; the 2.5th and 97.5th percentiles of the means are a 95% interval. If it includes 0, you have not shown a change.
- **Minimum effect:** a gain smaller than `min_effect` is noise for decision purposes, even if the interval excludes 0.
- **LLM as judge:** cheap, but it must be calibrated. **Cohen's kappa** measures agreement with human labels beyond chance (1 is perfect, 0 is chance). Gate on the judge only when kappa is at least 0.6 on at least 100 labels.
- **Cost cap:** every eval run has a hard dollar budget, and cached responses are free on re-runs.

**Template (repo, `evals/agent/run.py:285-292` and `evals/judge.py:57-64`)**

```python
import random
import statistics
from collections.abc import Sequence


def paired_ci(
    a: list[float], b: list[float], iters: int = 2000, seed: int = 0
) -> tuple[float, float, float]:
    """Mean of (b - a) with a 95% paired-bootstrap interval."""
    d = [y - x for x, y in zip(a, b, strict=True)]
    rng = random.Random(seed)
    means = sorted(statistics.fmean(rng.choices(d, k=len(d))) for _ in range(iters))
    return statistics.fmean(d), means[int(0.025 * iters)], means[int(0.975 * iters)]


def cohen_kappa(a: Sequence[bool], b: Sequence[bool]) -> float:
    n = len(a)
    if n == 0 or n != len(b):
        raise ValueError("need two equal-length, non-empty label lists")
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)
```

**Template (repo, `evals/gate.toml` trimmed)**

```toml
[gate]
cost_cap_usd = 0.30   # new model spend of agent run + judge (cache hits are free)
enforce_cost_cap = true
min_kappa = 0.6       # the judge may gate only at or above this kappa vs human labels
min_labels = 100

[metric.f1]
direction = "higher"
min_effect = 0.03
enforce = true
```

**How we used it:** `evals/retrieval/` (SciFact ladder), `evals/agent/run.py` (HotpotQA arms, `paired_ci`), `evals/judge.py` (judge prompt at 21-27, kappa), `evals/gate.py` and `evals/gate.toml` (the decision), and the `eval-gate` workflow on PRs that touch `agent/`, `evals/` or `retrieval/`.

**What it achieved:** the Haiku judge reached kappa **0.827** [0.657, 0.960] on 100 human labels, while the lexical rule "F1 ≥ 0.5 means correct" reached only 0.241 (RESULTS 6A). The same discipline stopped two plausible features: experience memory scored F1 0.421 with memory on vs **0.501** off (0.401 gated) on HotpotQA, so it stays off; rerank's SciFact gain sat inside overlapping CIs, so it stays off too (RESULTS 1A, 2B).

**Why this one:** a fixed tolerance on a mean is fooled by question difficulty, and an unpaired test needs many more questions for the same power. RAGAS and DeepEval were the alternatives; one small gate we fully understand won (ADR 012).

**Try it:** run `paired_ci` on two made-up score lists of 50 questions where `b` is better on 5 questions by 0.2. Check whether the interval excludes 0, then change it to 2 questions and check again.

## One request through the whole stack

Follow a single chat request and name each technology as it touches it. If you can tell this story without notes, you know the stack.

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant KC as Keycloak
  participant API as FastAPI pod
  participant R as Redis
  participant L as LiteLLM
  participant M as Claude or vLLM
  participant O as OTel Collector
  C->>KC: client credentials grant
  KC-->>C: signed JWT with tenant_id
  C->>API: POST /v1/chat/stream with Bearer JWT
  API->>API: PyJWT verifies signature via JWKS, tenant from claims
  API->>R: Lua token bucket per tenant and caller
  API->>R: tenant-scoped cache lookup
  alt cache hit
    API-->>C: SSE meta, delta, done
  else cache miss
    API->>L: chat completion for agent-fast
    L->>M: routed model, fallback if it fails
    M-->>L: token stream
    L-->>API: token stream
    API-->>C: SSE meta, delta frames, done
    API->>R: store answer under tenant key
  end
  API->>O: spans with GenAI attributes, no content
  O->>O: delete content and auth attributes
```

In words, with the card for each step:

1. The client gets a token from **Keycloak** with the client credentials grant (card 7).
2. **FastAPI** on **Uvicorn** receives the request (card 4); **PyJWT** checks the signature against Keycloak's **JWKS** and reads `tenant_id` from the claims (card 7).
3. A **Redis** Lua token bucket decides whether this tenant and caller may proceed (card 11).
4. The tenant-scoped **Redis** cache is checked; a hit streams back over **SSE** in about 5 ms (cards 6 and 11).
5. On a miss, **LiteLLM** routes `agent-fast` to **Claude Haiku** (or `local-vllm` to **vLLM**), falling back if the first choice fails (cards 22 and 23).
6. Tokens stream back to the client as SSE `delta` frames; the answer is cached under the tenant's key.
7. **OpenTelemetry** spans go to the **Collector**, which deletes content attributes and sends traces to **Langfuse** and logs to **Loki**; **Prometheus** scrapes the counters and **Grafana** draws them (cards 24 to 26).

An agent task (for example through **A2A**, card 20) adds the middle of the stack: **LangGraph** plans with the **Anthropic SDK** (cards 17 and 18), every tool call passes **mcp-rbac-gateway** (card 21) on its way to the **MCP** server (card 19), retrieval runs **pgvector** plus **FTS** with **RRF** in **Postgres** through **PgBouncer** (cards 8 to 10 and 16), and each step is checkpointed to Postgres. Documents got there earlier through **S3**, **RabbitMQ**, **Celery** and **fastembed** (cards 12 to 15). On EKS the same pods sit behind an **ALB**, deployed by **Argo CD** from the **Helm** chart, scaled by **KEDA**, and backed by a **PGO** cluster with **pgBackRest** on S3 (cards 30 to 35).

## Cheat sheet

| # | Tool | Version | Its job here, in one line | Start reading at |
|---|---|---|---|---|
| 1 | uv | 0.11.32 | Lockfile installs, venvs, running tools | `pyproject.toml`, `uv.lock` |
| 2 | ruff, mypy | 0.17.6, 2.4.1 | Lint, format, type-check in the gate | `pyproject.toml` |
| 3 | pytest, moto | 9.2.0, 5.2.6 | Unit and integration tests, fake S3 | `tests/` |
| 4 | FastAPI, Uvicorn | 0.165.0, 0.54.0 | The typed async HTTP API | `apps/api/main.py` |
| 5 | Pydantic, pydantic-settings | 2.14.4, 2.16.3 | Request models and env config | `apps/api/settings.py` |
| 6 | SSE | (protocol) | Streaming tokens to the client | `apps/api/chat.py` |
| 7 | Keycloak, PyJWT | 26.4.2, 2.15.1 | OIDC tokens, local verification, tenant from claims | `apps/api/auth.py` |
| 8 | PostgreSQL, psycopg | 17, 3.3.9 | Chunks, FTS, job ledger, checkpoints | `retrieval/store.py` |
| 9 | pgvector | 0.8.6 | HNSW vector search with iterative scans | `retrieval/store.py:90` |
| 10 | PgBouncer | 1.24.1 | Transaction-mode connection pooling | compose `pgbouncer` |
| 11 | Redis | 7.4 | Lua rate limits, tenant cache | `gateway/ratelimit.py`, `gateway/cache.py` |
| 12 | S3, SeaweedFS, boto3 | 4.01, 1.44.12 | Document landing zone, backups | `apps/ingest/tasks.py` |
| 13 | RabbitMQ | 4.2 | Durable job queue with dead-lettering | `apps/ingest/celery_app.py` |
| 14 | Celery | 5.7.0 | Ingest workers with late acks and retries | `apps/ingest/tasks.py` |
| 15 | fastembed | 0.9.1 | CPU embeddings and reranking | `retrieval/embedding.py` |
| 16 | RRF | (technique) | Fusing keyword and vector rankings | `retrieval/fusion.py` |
| 17 | Anthropic SDK | 2.14.0 | Claude calls, tools, caching | `agent/model.py` |
| 18 | LangGraph | 1.2.24 | Agent state machine, checkpoints, HITL | `agent/graph.py`, `agent/runner.py` |
| 19 | MCP SDK | 2.3.0 | Stateless tool server with OAuth | `mcp_server/server.py` |
| 20 | a2a-sdk | 1.3.1 | Signed agent card, task server | `agent_a2a/` |
| 21 | mcp-rbac-gateway | 0.2.0 | Default-deny tool policy, approvals, audit | `sentinel.yaml`, `agent/governance.py` |
| 22 | LiteLLM | 1.110.0 | One endpoint for all models, fallbacks | `gateway/litellm.yaml` |
| 23 | vLLM | 0.34.0 | Self-hosted Llama on a GPU | `serving/` |
| 24 | OpenTelemetry | 1.45.2 / 0.140.0 | Traces with GenAI attributes, PII filter | `apps/api/telemetry.py`, `deploy/compose/otel/` |
| 25 | Langfuse | v4 | LLM trace viewer | compose `llmobs` profile |
| 26 | Prometheus, Grafana, Loki | 3.7.3, 12.2.1, 3.5.7 | Metrics, dashboards, logs | `deploy/compose/` |
| 27 | Locust | 2.47.0 | Load tests and drill traffic | `loadtest/locustfile.py` |
| 28 | Docker, Compose | (profiles) | Image and local stack | `Dockerfile`, `deploy/compose/docker-compose.yml` |
| 29 | GitHub Actions, pip-audit, Trivy | 2.10.1, 0.69.3 | CI gate, evals, supply-chain scans | `.github/workflows/` |
| 30 | Terraform, AWS | 1.13.4, 6.20.0 | The EKS burst environment as code | `deploy/terraform/eks/` |
| 31 | Kubernetes, Helm | EKS 1.34 | Running and templating the app | `deploy/helm/pap/` |
| 32 | Argo CD | chart 9.1.0 | GitOps deploys | `deploy/argocd/application.yaml` |
| 33 | KEDA, metrics-server | 2.18.1, 3.13.0 | Autoscaling on CPU | `templates/scaledobject.yaml` |
| 34 | Chaos Mesh | 2.7.3 | Pod-kill drills | `deploy/chaos/pod-kill.yaml` |
| 35 | PGO, pgBackRest | 5.8.2 | Postgres on Kubernetes, backups, restore drill | `deploy/pgbackrest/` |
| 36 | Eval toolkit | (methods) | Ship or block a change on evidence | `evals/` |

## Check yourself

Answer each out loud before reading the answer. If you hesitate, reread the card.

1. **Why does `/healthz` touch nothing while `/readyz` checks Postgres and Redis?** Liveness failures restart pods; a database blip must not restart healthy pods, only take them out of traffic (card 4).
2. **Why must the tenant come from the token and not a header?** Anyone can send a header; only the issuer can sign a token, so a verified claim is the only trustworthy source (cards 7 and 19).
3. **What breaks if you put PgBouncer in transaction mode and forget `prepare_threshold=None`?** Server-side prepared statements land on connections the client no longer holds, so queries fail, and LangGraph's checkpointer is the first to break (card 10).
4. **Why did a small tenant get recall 0.015, and what fixed it?** HNSW returned the nearest rows overall and the tenant filter removed almost all of them; iterative scans keep searching until enough rows pass (card 9).
5. **Why RRF instead of adding scores?** FTS and cosine scores are on different scales; RRF uses ranks only (card 16).
6. **Poison document vs database blip: what does each do?** Poison is rejected without requeue to the DLQ at once; a blip is retried with jittered backoff (cards 13 and 14).
7. **What does `durability="sync"` cost and buy?** About 2.4 ms per step; it took checkpoint loss under SIGKILL from 8 of 30 runs to 0 of 30 (card 18).
8. **Why is the interrupt in its own node before `act`?** On resume the interrupted node re-runs from the top; inside `act` that would repeat tool calls (card 18).
9. **What stops a forged A2A card?** ES256 only, and only keys from a trusted `jku`; a changed byte breaks the signature, and a new key under the same `kid` is not in the trusted set (card 20).
10. **Why does the cache live in our API and not in LiteLLM?** LiteLLM's cache key has no tenant, so tenants could share answers (cards 11 and 22).
11. **Which vLLM feature fixed TTFT and which fixed TPOT?** Prefix caching cut TTFT at c=32 from 2,962 to 161 ms; EAGLE-3 halved TPOT at c=1 (card 23).
12. **Why gate on a judge only with kappa ≥ 0.6?** Below that, the judge's agreement with humans is too close to chance to block a PR on (card 36).

## Where to go deeper

Read the official docs for the parts named here; they are the sections this project leaned on.

| Tool | Official docs | Sections worth your time |
|---|---|---|
| uv, ruff | docs.astral.sh | Projects and lockfiles; rule list |
| FastAPI | fastapi.tiangolo.com | Dependencies, lifespan events, testing |
| Pydantic | docs.pydantic.dev | Models, validators, settings management |
| PostgreSQL | postgresql.org/docs | Full text search, advisory locks, `set_config` |
| pgvector | github.com/pgvector/pgvector | HNSW, iterative index scans, filtering |
| PgBouncer | pgbouncer.org | Pool modes and the feature table per mode |
| Redis | redis.io/docs | Lua scripting, `EVALSHA`, key expiry |
| RabbitMQ | rabbitmq.com/docs | Quorum queues, dead-lettering, consumer acks |
| Celery | docs.celeryq.dev | Tasks, retries, `acks_late`, routing |
| Claude API | platform.claude.com/docs | Tool use, prompt caching, effort and thinking |
| LangGraph | LangGraph docs (LangChain) | Persistence, durability modes, interrupts |
| MCP | modelcontextprotocol.io | Specification: transports, authorization |
| A2A | a2a-protocol.org | Agent card, tasks, card signing |
| LiteLLM | docs.litellm.ai | Proxy config, routing and fallbacks |
| vLLM | docs.vllm.ai | Automatic prefix caching, speculative decoding |
| OpenTelemetry | opentelemetry.io/docs | Python SDK, Collector processors, GenAI semconv |
| Langfuse | langfuse.com/docs | OpenTelemetry ingestion |
| Prometheus, Grafana | prometheus.io/docs, grafana.com/docs | Metric types, PromQL histograms, provisioning |
| Locust | docs.locust.io | Writing a locustfile, headless runs |
| Terraform | developer.hashicorp.com/terraform | State, AWS provider EKS and IAM resources |
| Kubernetes, Helm | kubernetes.io/docs, helm.sh/docs | Probes, security context, PDB; chart templates |
| Argo CD | argo-cd.readthedocs.io | Automated sync, self-heal, prune |
| KEDA | keda.sh/docs | ScaledObject, scalers |
| Chaos Mesh | chaos-mesh.org/docs | PodChaos, Schedule |
| PGO, pgBackRest | access.crunchydata.com, pgbackrest.org | Backups to S3, restore via `dataSource` |
