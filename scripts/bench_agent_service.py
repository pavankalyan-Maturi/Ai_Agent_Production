"""Latency and throughput the agent service adds around the model, on one process.

usage: PAP_TEST_DATABASE_URL=... PAP_TEST_REDIS_URL=... \
       python -m scripts.bench_agent_service [-n 160] [--latency 0.2]
The mock model takes a fixed time per call and a run makes two calls, so the rest of a run's time
is ours: auth, A2A, checkpoints, search, governance and guardrails.
"""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from retrieval.embedding import HashEmbedder
from retrieval.pipeline import index_documents
from retrieval.store import PgStore
from retrieval.types import Document
from tests.a2a.test_service_integration import DSN, Stack, send


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", type=int, default=160)
    ap.add_argument("--latency", type=float, default=0.2)
    a = ap.parse_args()
    assert DSN
    tenant = f"bench{uuid.uuid4().hex[:8]}"
    embedder = HashEmbedder()
    store = PgStore(DSN, embedder.dim)
    store.migrate()
    docs = [Document(tenant, f"d{i}", f"Pump {i} is rated for {i} litres.") for i in range(200)]
    index_documents(store, embedder, docs)

    with tempfile.TemporaryDirectory() as tmp:
        stack = Stack(Path(tmp), a.latency)
        try:
            url, _ = stack.replica(
                PAP_RATE_LIMIT_RPM="1000000",
                PAP_RATE_LIMIT_TPM="1000000000",
                PAP_ONLINE_JUDGE_SAMPLE_RATE="0.1",
            )

            def one(i: int) -> float:
                start = time.perf_counter()
                # A new question each time, or the decision cache would answer.
                r = send(url, tenant, f"What is pump {i % 200} rated for? {uuid.uuid4()}")
                assert r["result"]["task"]["status"]["state"] == "TASK_STATE_COMPLETED", r
                return time.perf_counter() - start

            one(0)
            for c in (1, 8, 16):
                n = max(20, a.n if c > 1 else a.n // 4)
                start = time.perf_counter()
                with ThreadPoolExecutor(c) as pool:
                    took = sorted(pool.map(one, range(n)))
                wall = time.perf_counter() - start
                ms = [round((t - 2 * a.latency) * 1000, 1) for t in took]
                print(
                    json.dumps(
                        {
                            "concurrency": c,
                            "runs": n,
                            "added_ms_p50": round(statistics.median(ms), 1),
                            "added_ms_p95": ms[int(0.95 * n) - 1],
                            "runs_per_s": round(n / wall, 1),
                        }
                    )
                )
        finally:
            stack.close()


if __name__ == "__main__":
    main()
