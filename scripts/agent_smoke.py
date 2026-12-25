"""Client half of scripts/agent_smoke.sh; runs inside the compose network."""

from __future__ import annotations

import os
import sys
import time
import uuid
from typing import Any

import boto3
import httpx
from a2a.types import AgentCard
from google.protobuf.json_format import ParseDict

from agent_a2a.card import JWKS_PATH, RPC_PATH, verifier_from_jwks
from apps.api.settings import get_settings

API, AGENT = "http://api:8000", "http://agent:8003"
BUCKET = "smoke"
FACT = "The standby pump at site Kestrel is rated for 47 litres per minute."


def rpc(method: str, params: dict[str, Any], token: str) -> httpx.Response:
    return httpx.post(
        AGENT + RPC_PATH,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={"Authorization": f"Bearer {token}", "A2A-Version": "1.0"},
        timeout=60,
    )


def ask(token: str) -> dict[str, Any]:
    text = "What is the standby pump at Kestrel rated for?"
    msg = {"messageId": uuid.uuid4().hex, "role": "ROLE_USER", "parts": [{"text": text}]}
    r = rpc("SendMessage", {"message": msg}, token)
    assert r.status_code == 200, (r.status_code, r.text[:300])
    return dict(r.json()["result"]["task"])


def ingest(token: str) -> None:
    s = get_settings()
    assert s.s3_access_key_id and s.s3_secret_access_key
    s3 = boto3.client(
        "s3",
        endpoint_url=s.s3_endpoint_url,
        region_name=s.s3_region,
        aws_access_key_id=s.s3_access_key_id.get_secret_value(),
        aws_secret_access_key=s.s3_secret_access_key.get_secret_value(),
    )
    s3.create_bucket(Bucket=BUCKET)
    s3.put_object(Bucket=BUCKET, Key="pump.txt", Body=FACT.encode())
    r = httpx.post(
        f"{API}/v1/ingest",
        json={"bucket": BUCKET, "key": "pump.txt"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 202, (r.status_code, r.text[:300])


def answer(task: dict[str, Any]) -> str:
    assert task["status"]["state"] == "TASK_STATE_COMPLETED", task["status"]
    return str(task["artifacts"][0]["parts"][0]["text"])


def main() -> None:
    api_token, agent_token = os.environ["API_TOKEN"], os.environ["AGENT_TOKEN"]
    if sys.argv[1] == "get":
        got = rpc("GetTask", {"id": os.environ["TASK_ID"]}, agent_token).json()["result"]
        assert "47 litres" in answer(got)
        print("TASK_SURVIVED_RESTART=1")
        return

    card = ParseDict(httpx.get(f"{AGENT}/.well-known/agent-card.json").json(), AgentCard())
    jku = f"http://localhost:8003{JWKS_PATH}"
    verifier_from_jwks(httpx.get(AGENT + JWKS_PATH).json(), trusted_jku=jku)(card)
    # The api's own token is not enough: its audience is the api.
    assert rpc("SendMessage", {}, api_token).status_code == 401

    ingest(api_token)
    for _ in range(30):  # ingestion is asynchronous
        task = ask(agent_token)
        if "47 litres" in answer(task):
            break
        time.sleep(1)
    assert f"[s3://{BUCKET}/pump.txt]" in answer(task), answer(task)
    print(f"ANSWER={answer(task)}\nTASK_ID={task['id']}")


if __name__ == "__main__":
    main()
