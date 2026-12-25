"""The agent service end to end (ADR 016): real processes, Postgres, Redis and the mock LLM.

Set PAP_TEST_DATABASE_URL and PAP_TEST_REDIS_URL (the CI job `integration` does).
"""

from __future__ import annotations

import gzip
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from retrieval.embedding import HashEmbedder
from retrieval.pipeline import index_documents
from retrieval.store import PgStore
from retrieval.types import Document
from tests.tokens import ISSUER, PUBLIC_PEM, bearer

DSN = os.environ.get("PAP_TEST_DATABASE_URL")
REDIS = os.environ.get("PAP_TEST_REDIS_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not (DSN and REDIS), reason="needs Postgres and Redis"),
]
ROOT = Path(__file__).resolve().parents[2]
BASE = "http://agent.test"  # what the card and the token audience say, not where we connect
AUD = f"{BASE}/a2a/v1"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait(check: Callable[[], Any], what: str, seconds: float = 40) -> Any:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if got := check():
                return got
        except httpx.TransportError:
            pass
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


class Stack:
    """One mock LLM and any number of agent replicas."""

    def __init__(self, audit_dir: Path, latency_s: float) -> None:
        self.audit_dir = audit_dir
        self.procs: list[subprocess.Popen[bytes]] = []
        self.llm = f"http://127.0.0.1:{free_port()}"
        self._spawn(["gateway.mock_llm:app"], self.llm, {"MOCK_LATENCY_S": str(latency_s)})
        wait(lambda: httpx.get(f"{self.llm}/health").is_success, "mock llm")

    def _spawn(self, app: list[str], url: str, env: dict[str, str]) -> subprocess.Popen[bytes]:
        port = url.rsplit(":", 1)[1]
        p = subprocess.Popen(  # noqa: S603 - fixed argv, our own modules
            [sys.executable, "-m", "uvicorn", *app, "--port", port, "--log-level", "warning"],
            cwd=ROOT,
            env=os.environ | env,
        )
        self.procs.append(p)
        return p

    def replica(self, **env: str) -> tuple[str, subprocess.Popen[bytes]]:
        assert DSN and REDIS
        url = f"http://127.0.0.1:{free_port()}"
        p = self._spawn(
            ["--factory", "apps.agent.main:create_app"],
            url,
            {
                "PAP_ENV": "ci",
                "PAP_DATABASE_URL": DSN,
                "PAP_REDIS_URL": REDIS,
                "PAP_EMBEDDER": "hash",
                "PAP_LLM_GATEWAY_URL": self.llm,
                "PAP_LLM_API_KEY": "none",
                "PAP_AGENT_MODEL": "mock-agent",
                "PAP_ONLINE_JUDGE_MODEL": "mock-agent",
                "PAP_ONLINE_JUDGE_SAMPLE_RATE": "1",
                "PAP_A2A_BASE_URL": BASE,
                "PAP_OIDC_ISSUER": ISSUER,
                "PAP_OIDC_KEY": PUBLIC_PEM,
                "PAP_SENTINEL_AUDIT_DB": str(self.audit_dir / f"{uuid.uuid4()}.db"),
            }
            | env,
        )
        wait(lambda: httpx.get(f"{url}/readyz").is_success, "agent /readyz")
        return url, p

    def llm_calls(self) -> int:
        return int(httpx.get(f"{self.llm}/health").json()["requests"])

    def close(self) -> None:
        for p in self.procs:
            p.terminate()
        for p in self.procs:
            try:
                p.wait(15)
            except subprocess.TimeoutExpired:
                p.kill()


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[Callable[[float], Stack]]:
    made: list[Stack] = []

    def make(latency_s: float = 0.0) -> Stack:
        made.append(Stack(tmp_path, latency_s))
        return made[-1]

    yield make
    for s in made:
        s.close()


@pytest.fixture
def tenant() -> str:
    """A fresh tenant with one document."""
    assert DSN
    name = f"t{uuid.uuid4().hex[:12]}"
    embedder = HashEmbedder()
    store = PgStore(DSN, embedder.dim)
    store.migrate()
    doc = Document(tenant_id=name, doc_id="d1", text="The reactor core runs at 300 C.", title="d1")
    index_documents(store, embedder, [doc])
    return name


def rpc(url: str, tenant: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    r = httpx.post(
        f"{url}/a2a/v1",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers=bearer(tenant, "pap:agent", aud=AUD) | {"A2A-Version": "1.0"},
        timeout=60,
    )
    r.raise_for_status()
    return dict(r.json())


def send(url: str, tenant: str, text: str, *, task_id: str = "", block: bool = True) -> Any:
    msg = {"messageId": uuid.uuid4().hex, "role": "ROLE_USER", "parts": [{"text": text}]}
    if task_id:
        msg["taskId"] = task_id
    params = {"message": msg, "configuration": {"returnImmediately": not block}}
    return rpc(url, tenant, "SendMessage", params)


def metric(url: str, line: str) -> float:
    rows = httpx.get(f"{url}/metrics").text.splitlines()
    return next((float(r.rsplit(" ", 1)[1]) for r in rows if r.startswith(line)), 0.0)


def rows(sql: str, *args: Any) -> list[Any]:
    assert DSN
    with psycopg.connect(DSN, prepare_threshold=None) as c:
        return c.execute(sql, args).fetchall()  # type: ignore[arg-type]


@pytest.fixture
def otlp() -> Iterator[tuple[str, list[bytes]]]:
    """A trace collector that keeps the raw export bodies."""
    got: list[bytes] = []

    class Sink(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            zipped = self.headers.get("Content-Encoding") == "gzip"
            got.append(gzip.decompress(body) if zipped else body)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Sink)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", got
    server.shutdown()


def test_a_question_is_answered_scored_and_visible_to_every_replica(
    stack: Callable[..., Stack], tenant: str, otlp: tuple[str, list[bytes]]
) -> None:
    st = stack()
    a, proc = st.replica(PAP_OTEL_EXPORTER_OTLP_ENDPOINT=otlp[0])
    b, _ = st.replica()
    task = send(a, tenant, "how hot is the reactor core? canary-91c")["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert "300 C" in task["artifacts"][0]["parts"][0]["text"]
    assert "[d1]" in task["artifacts"][0]["parts"][0]["text"]

    wait(lambda: metric(a, 'pap_online_judge_total{label="supported"}') == 1, "the live verdict")
    assert metric(a, 'pap_agent_runs_total{status="done"}') == 1

    # The other replica serves the task to its owner only.
    got = rpc(b, tenant, "GetTask", {"id": task["id"]})
    assert got["result"]["artifacts"] == task["artifacts"]
    assert "error" in rpc(b, "globex", "GetTask", {"id": task["id"]})

    # At rest: the answer, but neither the caller's text nor the transcript.
    [(row,)] = rows("SELECT row_to_json(t)::text FROM a2a_tasks t WHERE id = %s", task["id"])
    assert "300 C" in row and "canary" not in row
    thread = f"{tenant}:a2a-{task['id']}"
    wait(
        lambda: not rows("SELECT 1 FROM checkpoints WHERE thread_id = %s", thread),
        "the finished run's checkpoints to be deleted",
    )

    # Spans are flushed on shutdown: the run and its verdict are there, nobody's text is.
    proc.terminate()
    proc.wait(20)
    spans = b"".join(otlp[1])
    assert b"invoke_agent" in spans and b"evaluate support" in spans and tenant.encode() in spans
    assert b"canary" not in spans and b"300 C" not in spans


def test_a_killed_replica_loses_no_run(stack: Callable[..., Stack], tenant: str) -> None:
    st = stack(1.0)
    a, proc = st.replica()
    b, _ = st.replica()
    task_id = send(a, tenant, "how hot is the reactor core?", block=False)["result"]["task"]["id"]
    thread = f"{tenant}:a2a-{task_id}"
    # Kill it during the second model call: planning and the search are done and paid for.
    wait(lambda: st.llm_calls() == 2, "the second model call")
    assert rows("SELECT 1 FROM checkpoints WHERE thread_id = %s", thread)
    proc.send_signal(signal.SIGKILL)
    proc.wait(10)

    stuck = rpc(b, tenant, "GetTask", {"id": task_id})["result"]
    assert stuck["status"]["state"] == "TASK_STATE_WORKING"
    task = send(b, tenant, "continue", task_id=task_id)["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert "300 C" in task["artifacts"][0]["parts"][0]["text"]
    # plan + the killed answer call + the answer again (+ the judge): the plan was not repeated.
    wait(lambda: metric(b, 'pap_online_judge_total{label="supported"}') == 1, "the live verdict")
    assert st.llm_calls() == 4


def test_shutdown_finishes_the_open_run_and_its_verdict(
    stack: Callable[..., Stack], tenant: str
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    st = stack(0.5)
    url, proc = st.replica()
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(send, url, tenant, "how hot is the reactor core?")
        wait(lambda: st.llm_calls() == 1, "the first model call")
        proc.terminate()  # what Kubernetes sends first
        task = answer.result(30)["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    proc.wait(20)
    assert st.llm_calls() == 3  # plan, answer and the judge, which had not started at SIGTERM


def test_busy_and_rate_limited_runs_fail_fast_with_a_reason(
    stack: Callable[..., Stack], tenant: str
) -> None:
    st = stack(0.5)
    busy, _ = st.replica(PAP_AGENT_MAX_CONCURRENT="1")
    send(busy, tenant, "how hot is the reactor core?", block=False)
    refused = send(busy, tenant, "and now?")["result"]["task"]
    assert refused["status"]["state"] == "TASK_STATE_FAILED"
    assert "busy" in refused["status"]["message"]["parts"][0]["text"]

    limited, _ = st.replica(PAP_RATE_LIMIT_TPM="10")
    other = f"{tenant}x"  # its own bucket
    task = send(limited, other, "anything")["result"]["task"]
    assert "rate limit tpm" in task["status"]["message"]["parts"][0]["text"]


def open_sockets(pid: int) -> int:
    """Established TCP connections of one process (Linux)."""
    links = [os.readlink(f) for f in Path(f"/proc/{pid}/fd").iterdir() if f.is_symlink()]
    mine = {x[8:-1] for x in links if x.startswith("socket:[")}
    lines = [
        row.split()
        for table in Path(f"/proc/{pid}/net").glob("tcp*")  # tcp6 only where IPv6 is on
        for row in table.read_text().splitlines()[1:]
    ]
    return sum(f[3] == "01" and f[9] in mine for f in lines)


def test_ready_to_be_snapshotted_and_busy_while_a_run_is_open(
    stack: Callable[..., Stack], tenant: str
) -> None:
    """AgentCore freezes the process once /ping answers, and a restored socket is dead (ADR 017)."""
    s = stack(1.0)
    # /readyz (used to wait) opens and closes its own connections.
    url, p = s.replica(PAP_AGENT_TASK_RETENTION_DAYS="0")
    wait(lambda: open_sockets(p.pid) == 0, "no open socket after startup", 5)

    assert httpx.get(f"{url}/ping").json() == {"status": "Healthy"}
    send(url, tenant, "How hot is the reactor core?", block=False)
    wait(lambda: httpx.get(f"{url}/ping").json() == {"status": "HealthyBusy"}, "busy", 5)
    wait(lambda: httpx.get(f"{url}/ping").json() == {"status": "Healthy"}, "idle again", 15)
