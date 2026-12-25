"""Group scored live runs into failure clusters, from Langfuse.

usage: python -m evals.online.report (--tenant acme | --all-tenants) [--hours 24]
Env: LANGFUSE_HOST (http://localhost:3000), LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY.
Stdlib only, so it runs on any operator machine.

A cluster is a set of failure tags plus the judge's verdict. Spans hold no text (rule 8), so there
is nothing to embed; a cluster therefore says *how* runs fail, not which topic they fail on.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import urllib.parse
import urllib.request
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

RUN_SPAN, EVAL_SPAN = "invoke_agent", "evaluate support"
Fetch = Callable[[dict[str, str]], dict[str, Any]]


@dataclass
class Run:
    run_id: str
    trace_id: str
    tenant: str
    tags: tuple[str, ...]
    label: str = "not judged"

    @property
    def failed(self) -> bool:
        return bool(self.tags) or self.label == "unsupported"


def langfuse_fetch(host: str, public: str, secret: str) -> Fetch:
    if not host.startswith(("http://", "https://")):
        raise ValueError("LANGFUSE_HOST must be an http(s) URL")
    auth = base64.b64encode(f"{public}:{secret}".encode()).decode()

    def fetch(params: dict[str, str]) -> dict[str, Any]:
        url = f"{host.rstrip('/')}/api/public/v2/observations?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={"Authorization": f"Basic {auth}"})  # noqa: S310
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310
            return dict(json.load(r))

    return fetch


def observations(fetch: Fetch, name: str, since: datetime) -> Iterator[dict[str, Any]]:
    params = {
        "name": name,
        "fields": "core,basic,metadata",
        "limit": "1000",
        "fromStartTime": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    while True:
        page = fetch(params)
        yield from page.get("data") or ()
        cursor = (page.get("meta") or {}).get("cursor")
        if not cursor:  # a page may be empty and still have a next one
            return
        params = {**params, "cursor": cursor}


def _attr(o: dict[str, Any], key: str) -> str:
    return str((o.get("metadata") or {}).get(f"attributes.{key}") or "")


def load_runs(fetch: Fetch, since: datetime, tenant: str | None) -> list[Run]:
    runs: dict[str, Run] = {}
    for o in observations(fetch, RUN_SPAN, since):
        rid, who = _attr(o, "pap.run_id"), _attr(o, "pap.tenant_id")
        if rid and tenant in (None, who):  # no run id: the run crashed or was never scored
            tags = tuple(t for t in _attr(o, "pap.quality.tags").split(",") if t)
            runs[rid] = Run(rid, str(o["traceId"]), who, tags)
    for o in observations(fetch, EVAL_SPAN, since):
        run = runs.get(_attr(o, "pap.run_id"))
        label = _attr(o, "gen_ai.evaluation.score.label")
        if run and label and _attr(o, "pap.tenant_id") == run.tenant:
            run.label = label
    return list(runs.values())


def clusters(runs: Iterable[Run]) -> list[tuple[str, list[Run]]]:
    by: dict[str, list[Run]] = defaultdict(list)
    for r in runs:
        if r.failed:
            by[" + ".join([*sorted(r.tags), f"judge: {r.label}"])].append(r)
    return sorted(by.items(), key=lambda kv: (-len(kv[1]), kv[0]))


def to_markdown(runs: list[Run], examples: int = 3) -> str:
    judged = [r for r in runs if r.label in ("supported", "unsupported")]
    bad = sum(r.label == "unsupported" for r in judged)
    lines = [
        f"{len(runs)} runs, {sum(r.failed for r in runs)} flagged; judge: {bad} of "
        f"{len(judged)} unsupported.",
        "",
        "| Cluster | Runs | Share | Example traces |",
        "|---|---|---|---|",
    ]
    for key, rs in clusters(runs):
        ids = ", ".join(r.trace_id for r in rs[:examples])
        lines.append(f"| {key} | {len(rs)} | {len(rs) / len(runs):.0%} | {ids} |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--tenant")
    who.add_argument("--all-tenants", action="store_true", help="operator view")
    ap.add_argument("--hours", type=float, default=24)
    a = ap.parse_args()
    fetch = langfuse_fetch(
        os.environ.get("LANGFUSE_HOST", "http://localhost:3000"),
        os.environ["LANGFUSE_PUBLIC_KEY"],
        os.environ["LANGFUSE_SECRET_KEY"],
    )
    since = datetime.now(UTC) - timedelta(hours=a.hours)
    print(to_markdown(load_runs(fetch, since, a.tenant)))


if __name__ == "__main__":
    main()
