"""AgentCore comparison (ADR 017): request shape, shared settings, cost guards. No AWS."""

import subprocess
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.exceptions import ParamValidationError
from botocore.validate import validate_parameters

from apps.api.settings import Settings
from scripts.agentcore import agent_env, invoke_url, runtime_request, usd

ROOT = Path(__file__).resolve().parents[2]
ENV = agent_env("10.60.0.5", "pw", "https://b.s3.us-east-1.amazonaws.com", "hash")


def request() -> dict[str, Any]:
    image = "123456789012.dkr.ecr.us-east-1.amazonaws.com/pap-agentcore/agent:abc1234"
    role = "arn:aws:iam::123456789012:role/pap-agentcore-runtime"
    return runtime_request(image, role, ["subnet-0a1b2c3d", "subnet-1a1b2c3d"], "sg-0a1b2c3d", ENV)


def test_request_matches_the_installed_aws_api_model() -> None:
    client = boto3.client("bedrock-agentcore-control", region_name="us-east-1")
    shape = client.meta.service_model.operation_model("CreateAgentRuntime").input_shape
    assert shape is not None
    validate_parameters(request(), shape)
    with pytest.raises(ParamValidationError):  # the check can fail
        validate_parameters(request() | {"platformVersionn": "V2"}, shape)


def test_the_gateway_check_and_the_service_check_accept_the_same_token() -> None:
    s = Settings(_env_file=None, **{k.removeprefix("PAP_").lower(): v for k, v in ENV.items()})  # type: ignore[arg-type]
    jwt = request()["authorizerConfiguration"]["customJWTAuthorizer"]
    assert jwt["allowedAudience"] == [f"{s.a2a_base_url}/a2a/v1"]
    assert jwt["discoveryUrl"].startswith(s.oidc_issuer)
    # Without these the service sees no token, and the A2A SDK assumes protocol 0.3.
    allowed = request()["requestHeaderConfiguration"]["requestHeaderAllowlist"]
    assert set(allowed) == {"Authorization", "A2A-Version"}


def test_url_and_price() -> None:
    url = invoke_url("us-east-1", "arn:aws:bedrock-agentcore:us-east-1:1:runtime/pap_agent-x")
    assert "/runtimes/arn%3Aaws%3Abedrock-agentcore%3Aus-east-1%3A1%3Aruntime%2Fpap_agent-x/" in url
    assert usd(1, 10) == pytest.approx(0.1505 + 0.199)


def test_cost_and_exposure_guards() -> None:
    tf = (ROOT / "deploy/terraform/agentcore/main.tf").read_text()
    assert "aws_nat_gateway" not in tf and 'resource "aws_budgets_budget"' in tf
    assert "shutdown -h +300" in tf and 'shutdown_behavior = "terminate"' in tf
    assert "force_destroy = true" in tf and "force_delete         = true" in tf
    assert '"${aws_s3_bucket.this.arn}/.well-known/*"' in tf  # the only public path
    assert tf.count("ingress {") == 1 and "self        = true" in tf
    assert request()["lifecycleConfiguration"]["idleRuntimeSessionTimeout"] == 60


def test_scripts_parse_and_ask_before_spending() -> None:
    files = ["scripts/agentcore_up.sh", "scripts/agentcore_destroy.sh", "deploy/agentcore/box.sh"]
    for f in files:
        subprocess.run(["bash", "-n", ROOT / f], check=True)  # noqa: S603, S607
    up = ["bash", ROOT / "scripts/agentcore_up.sh"]
    r = subprocess.run(up, env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True)  # noqa: S603
    assert r.returncode == 1 and "BURST_CONFIRM=yes" in r.stderr
