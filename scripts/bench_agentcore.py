"""Load client for the AgentCore comparison (ADR 017). Run by deploy/agentcore/box.sh.

keys  write a signing key and the public issuer documents to /w (AgentCore fetches the issuer's
      discovery document over HTTPS, so it is served from S3)
seed  index 200 synthetic documents
run   the same questions to every --arm name=url. An arm named agentcore* also gets a session
      header: AgentCore starts one microVM per session.

The mock model takes a fixed time per call and a run makes two calls. "added" is the rest.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from apps.api.settings import get_settings
from retrieval.embedding import FastEmbedEmbedder, HashEmbedder
from retrieval.pipeline import index_documents
from retrieval.store import PgStore
from retrieval.types import Document

W = Path(os.environ.get("PAP_WORK", "/w"))
AUDIENCE = "https://pap-agent.bench/a2a/v1"  # PAP_A2A_BASE_URL + /a2a/v1 in both arms
SESSION = "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"
TENANT = "bench"
DOCS = 200


def keys(issuer: str) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    (W / "key.pem").touch(mode=0o600)
    (W / "key.pem").write_bytes(pem)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk |= {"kid": "bench", "alg": "RS256", "use": "sig"}
    public = W / "public" / ".well-known"
    public.mkdir(parents=True, exist_ok=True)
    (public / "jwks.json").write_text(json.dumps({"keys": [jwk]}))
    config = {
        "issuer": issuer,
        "jwks_uri": f"{issuer}/.well-known/jwks.json",
        # Required by OIDC discovery. Nothing serves them: the client signs its own tokens.
        "authorization_endpoint": f"{issuer}/authorize",
        "token_endpoint": f"{issuer}/token",
        "response_types_supported": ["code"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
    }
    (public / "openid-configuration").write_text(json.dumps(config))


def seed() -> None:
    s = get_settings()
    embedder = HashEmbedder() if s.embedder == "hash" else FastEmbedEmbedder()
    store = PgStore(str(s.database_url), embedder.dim)
    store.migrate()
    docs = [Document(TENANT, f"d{i}", f"Pump {i} is rated for {i} litres.") for i in range(DOCS)]
    index_documents(store, embedder, docs)
    print(f"SEEDED={DOCS}")


def token(issuer: str) -> str:
    now = int(time.time())
    claims = {
        "iss": issuer,
        "aud": AUDIENCE,
        "sub": "bench-client",
        "tenant_id": TENANT,
        "scope": "pap:agent",
        "iat": now,
        "exp": now + 3600,
    }
    pem = (W / "key.pem").read_text()
    return jwt.encode(claims, pem, algorithm="RS256", headers={"kid": "bench"})


def ask(http: httpx.Client, url: str, bearer: str, session: str | None) -> tuple[float, str]:
    """One run. Returns its latency and "" or a short reason for failure."""
    i = uuid.uuid4().int % DOCS
    # A new question each time, or the decision cache would answer.
    text = f"What is pump {i} rated for? {uuid.uuid4()}"
    msg = {"messageId": uuid.uuid4().hex, "role": "ROLE_USER", "parts": [{"text": text}]}
    body = {"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": msg}}
    headers = {"Authorization": f"Bearer {bearer}", "A2A-Version": "1.0", "Accept": "*/*"}
    if session:
        headers[SESSION] = session
    start = time.perf_counter()
    try:
        for attempt in range(6):
            r = http.post(url, json=body, headers=headers)
            if r.status_code != 409:  # AgentCore: the session is still starting, retry
                break
            time.sleep(0.05 * 2**attempt)
        took = time.perf_counter() - start
        if r.status_code != 200:
            return took, f"http {r.status_code} {r.text[:160]}"
        got: dict[str, Any] = r.json()
        if "error" in got:
            return took, f"rpc {str(got['error'])[:160]}"
        state = got["result"]["task"]["status"]["state"]
        return took, "" if state == "TASK_STATE_COMPLETED" else state
    except httpx.HTTPError as e:
        return time.perf_counter() - start, type(e).__name__


def measure(
    url: str, bearer: str, sessions: list[str | None], per_worker: int, model_s: float
) -> dict[str, Any]:
    """One worker per entry of `sessions`, each sending `per_worker` runs one after another."""
    with httpx.Client(timeout=120, limits=httpx.Limits(max_connections=len(sessions))) as http:

        def work(session: str | None) -> list[tuple[float, str]]:
            return [ask(http, url, bearer, session) for _ in range(per_worker)]

        start = time.perf_counter()
        with ThreadPoolExecutor(len(sessions)) as pool:
            runs = [x for got in pool.map(work, sessions) for x in got]
        wall = time.perf_counter() - start
    good = sorted((t - model_s) * 1000 for t, err in runs if not err)
    out: dict[str, Any] = {"runs": len(runs), "ok": len(good), "runs_per_s": len(runs) / wall}
    if good:
        out["added_ms_p50"] = statistics.median(good)
        out["added_ms_p95"] = good[max(0, -(-95 * len(good) // 100) - 1)]
        out["added_ms_max"] = good[-1]
    if errors := Counter(err for _, err in runs if err):
        out["errors"] = dict(errors.most_common(5))
    return {k: round(v, 1) if isinstance(v, float) else v for k, v in out.items()}


def new_session() -> str:
    return f"bench-{uuid.uuid4()}"  # AgentCore wants at least 33 characters


def run(arms: dict[str, str], issuer: str, model_s: float, n: int, cold: int) -> None:
    bearer = token(issuer)
    total: Counter[str] = Counter()

    def report(arm: str, case: str, got: dict[str, Any]) -> None:
        total[arm] += int(got["runs"])
        print(json.dumps({"arm": arm, "case": case} | got), flush=True)

    for arm, url in arms.items():
        first = measure(url, bearer, [new_session()], 1, model_s)
        report(arm, "smoke", first)
        if not first["ok"]:
            raise SystemExit(f"FAIL: {arm} does not answer, nothing else was run")
    for arm, url in arms.items():
        if arm.startswith("agentcore"):
            one_by_one = [measure(url, bearer, [new_session()], 1, model_s) for _ in range(cold)]
            ms = sorted(m["added_ms_p50"] for m in one_by_one if m["ok"])
            got = {"runs": cold, "ok": len(ms)}
            if ms:
                got |= {"added_ms_p50": round(statistics.median(ms), 1), "added_ms_max": ms[-1]}
            report(arm, "new session each run", got)
            burst: list[str | None] = [new_session() for _ in range(16)]
            report(arm, "16 new sessions at once", measure(url, bearer, burst, 1, model_s))
    for c in (1, 8, 16):
        for arm, url in arms.items():
            sessions: list[str | None] = [new_session() for _ in range(c)]
            measure(url, bearer, sessions, 1, model_s)  # start the sessions, not reported
            total[arm] += c
            got = measure(url, bearer, sessions, max(1, n // c), model_s)
            report(arm, f"warm, {c} at once", got)
    print(json.dumps({"total_runs": dict(total)}))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keys")
    sub.add_parser("seed")
    r = sub.add_parser("run")
    r.add_argument("--arm", action="append", required=True, metavar="NAME=URL")
    r.add_argument("--model-s", type=float, default=0.4, help="model time in one run")
    r.add_argument("-n", type=int, default=160, help="warm runs per case")
    r.add_argument("--cold", type=int, default=20)
    a = ap.parse_args()
    if a.cmd == "keys":
        keys(os.environ["ISSUER"])
    elif a.cmd == "seed":
        seed()
    else:
        arms = dict(x.split("=", 1) for x in a.arm)
        run(arms, os.environ["ISSUER"], a.model_s, a.n, a.cold)


if __name__ == "__main__":
    main()
