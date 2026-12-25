"""The AgentCore Runtime side of the comparison (ADR 017): settings, create, usage, delete.

boto3 and not Terraform: the pinned AWS provider (6.20.0) cannot set the platform version, the CPU
architecture, or the A2A port and path. Everything else is in deploy/terraform/agentcore.

usage: python -m scripts.agentcore env|create|usage|delete   (reads the variables below)
"""

from __future__ import annotations

import datetime as dt
import os
import sys
import time
import urllib.parse
from typing import Any

import boto3

NAME = "pap_agent"
# us-east-1 list prices, 2026-12-25, https://aws.amazon.com/bedrock/agentcore/pricing/ (microVM v2)
USD_VCPU_H = {"X86_64": 0.1505, "ARM64": 0.1276}
USD_GB_H = {"X86_64": 0.0199, "ARM64": 0.0169}
ARCH = "X86_64"  # the image CI builds and scans; ARM64 is about 15% cheaper


def agent_env(deps_ip: str, db_password: str, issuer: str, embedder: str) -> dict[str, str]:
    """The agent's settings, the same in both arms."""
    return {
        "PAP_ENV": "ci",  # throwaway card key: nothing in this stack verifies the card
        "PAP_DATABASE_URL": f"postgresql://pap:{db_password}@{deps_ip}:6432/pap",
        "PAP_REDIS_URL": f"redis://{deps_ip}:6379/0",
        "PAP_EMBEDDER": embedder,
        "PAP_LLM_GATEWAY_URL": f"http://{deps_ip}:8010",
        "PAP_LLM_API_KEY": "none",
        "PAP_AGENT_MODEL": "mock-agent",
        # No judge: its daily cap is per process, and on AgentCore a process is one session.
        "PAP_ONLINE_JUDGE_SAMPLE_RATE": "0",
        "PAP_ONLINE_JUDGE_MODEL": "mock-agent",
        "PAP_AGENT_TASK_RETENTION_DAYS": "0",  # no purge loop in every session
        "PAP_RATE_LIMIT_RPM": "1000000",
        "PAP_RATE_LIMIT_TPM": "1000000000",
        "PAP_A2A_BASE_URL": "https://pap-agent.bench",
        "PAP_OIDC_ISSUER": issuer,
        "PAP_OIDC_JWKS_URL": f"{issuer}/.well-known/jwks.json",
    }


def runtime_request(
    image: str, role_arn: str, subnets: list[str], security_group: str, env: dict[str, str]
) -> dict[str, Any]:
    return {
        "agentRuntimeName": NAME,
        "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": image}},
        "roleArn": role_arn,
        "platformVersion": "V2",
        "cpuConfigurations": [{"architecture": ARCH}],
        "networkConfiguration": {
            "networkMode": "VPC",
            "networkModeConfig": {"subnets": subnets, "securityGroups": [security_group]},
        },
        # The service as it is: same port and path as everywhere else.
        "protocolConfiguration": {"serverProtocol": "A2A", "port": 8003, "path": "/a2a/v1"},
        # AgentCore checks the token first, then the service checks it again and takes the tenant.
        "authorizerConfiguration": {
            "customJWTAuthorizer": {
                "discoveryUrl": f"{env['PAP_OIDC_ISSUER']}/.well-known/openid-configuration",
                "allowedAudience": [f"{env['PAP_A2A_BASE_URL']}/a2a/v1"],
                "allowedScopes": ["pap:agent"],
            }
        },
        "requestHeaderConfiguration": {"requestHeaderAllowlist": ["Authorization", "A2A-Version"]},
        # A session bills its memory until it ends, so an idle one ends after a minute, not 15.
        "lifecycleConfiguration": {"idleRuntimeSessionTimeout": 60, "maxLifetime": 3600},
        "environmentVariables": env,
        "tags": {"project": "pap", "burst": "true"},
    }


def invoke_url(region: str, arn: str) -> str:
    host = f"https://bedrock-agentcore.{region}.amazonaws.com"
    return f"{host}/runtimes/{urllib.parse.quote(arn, safe='')}/invocations/"


def usd(vcpu_hours: float, gb_hours: float, arch: str = ARCH) -> float:
    return vcpu_hours * USD_VCPU_H[arch] + gb_hours * USD_GB_H[arch]


def find(control: Any) -> str | None:
    pages = control.get_paginator("list_agent_runtimes").paginate()
    ids = (
        r["agentRuntimeId"]
        for p in pages
        for r in p["agentRuntimes"]
        if r["agentRuntimeName"] == NAME
    )
    return next(ids, None)


def create(region: str, request: dict[str, Any]) -> str:
    control = boto3.client("bedrock-agentcore-control", region_name=region)
    if (rid := find(control)) is None:
        rid = str(control.create_agent_runtime(**request)["agentRuntimeId"])
    deadline = time.monotonic() + 1200  # V2 builds a snapshot before the runtime is ready
    while True:
        got = control.get_agent_runtime(agentRuntimeId=rid)
        if got["status"] == "READY":
            return str(got["agentRuntimeArn"])
        if got["status"].endswith("FAILED") or time.monotonic() > deadline:
            raise SystemExit(f"runtime is {got['status']}: {got.get('failureReason', 'timed out')}")
        time.sleep(10)


def usage(region: str, hours: int = 24) -> dict[str, float]:
    """vCPU-hours and GB-hours of the last day. CloudWatch lags: rerun until it is flat."""
    cw = boto3.client("cloudwatch", region_name=region)
    end = dt.datetime.now(dt.UTC)
    out = {}
    for metric in ("CPUUsed-vCPUHours", "MemoryUsed-GBHours"):
        # The dimension set is not documented in full, so take what is published for our agent.
        found = cw.list_metrics(Namespace="AWS/Bedrock-AgentCore", MetricName=metric)["Metrics"]
        ours = [m for m in found if any(NAME in d["Value"] for d in m["Dimensions"])]
        print(metric, [m["Dimensions"] for m in ours])
        sums = []
        for m in ours:
            points = cw.get_metric_statistics(
                Namespace="AWS/Bedrock-AgentCore",
                MetricName=metric,
                Dimensions=m["Dimensions"],
                StartTime=end - dt.timedelta(hours=hours),
                EndTime=end,
                Period=3600,
                Statistics=["Sum"],
            )["Datapoints"]
            sums.append(sum(p["Sum"] for p in points))
        out[metric] = max(sums, default=0.0)  # the sets overlap: the widest one has it all
    return out


def delete(region: str) -> None:
    control = boto3.client("bedrock-agentcore-control", region_name=region)
    rid = find(control)
    if rid is not None:
        control.delete_agent_runtime(agentRuntimeId=rid)
        deadline = time.monotonic() + 900  # sessions drain first
        while find(control) is not None:
            if time.monotonic() > deadline:
                raise SystemExit("the runtime is still being deleted: run this again")
            time.sleep(10)
    logs = boto3.client("logs", region_name=region)
    prefix = f"/aws/bedrock-agentcore/runtimes/{NAME}"
    for g in logs.describe_log_groups(logGroupNamePrefix=prefix)["logGroups"]:
        logs.delete_log_group(logGroupName=g["logGroupName"])


def main() -> None:
    e = os.environ
    region, cmd = e.get("AWS_REGION", "us-east-1"), sys.argv[1]
    if cmd in ("env", "create"):
        embedder = e.get("EMBEDDER", "fastembed")
        env = agent_env(e["DEPS_IP"], e["DB_PASSWORD"], e["ISSUER"], embedder)
        if cmd == "env":
            print("\n".join(f"{k}={v}" for k, v in env.items()))
            return
        subnets = e["SUBNETS"].split(",")
        request = runtime_request(e["IMAGE"], e["ROLE_ARN"], subnets, e["SECURITY_GROUP"], env)
        print(invoke_url(region, create(region, request)))
    elif cmd == "usage":
        got = usage(region)
        cost = usd(got["CPUUsed-vCPUHours"], got["MemoryUsed-GBHours"])
        print(got, f"USD={cost:.4f}")
    elif cmd == "delete":
        delete(region)
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
