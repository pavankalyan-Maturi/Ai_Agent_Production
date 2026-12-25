"""Check the online signals against graders that see the gold answer, before trusting them.

usage: uv run python -m evals.online.calibrate --traj results/agent/trajectories.jsonl
This runs the exact online code (agent.quality) over the recorded runs. Two references:
- the offline judge (evals/judge.py), which sees the gold answer and matched a human at kappa 0.827;
- the human labels, only where the agent gave the very answer that was labelled. A re-sampled agent
  gives new answers, and a label for the old answer says nothing about the new one.
Needs ANTHROPIC_API_KEY. The offline verdicts are cached by the gate step that runs just before.
"""

from __future__ import annotations

import argparse
import csv
import os
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from agent.quality import (
    JUDGE_MAX_TOKENS,
    QualityMonitor,
    evidence,
    failure_tags,
    judge_messages,
    parse_supported,
)
from evals.judge import judge, kappa_ci, load_labels
from evals.trajectory import load

LABELS = Path("evals/labels/hotpot_correctness.csv")


def as_state(rec: dict[str, Any]) -> dict[str, Any]:
    """Rebuild what the monitor saw. outcome.answer is cut at 200 chars, so prefer the message."""
    o = rec["outcome"]
    last = rec["messages"][-1] if rec["messages"] else {}
    full = last.get("content") if last.get("role") == "assistant" else None
    return {
        "question": rec["question"],
        "messages": rec["messages"],
        "answer": full or o["answer"],
        "status": o["status"],
        "stop_reason": "final" if o["status"] == "done" else "budget",
    }


def score(flagged: Sequence[bool], wrong: Sequence[bool]) -> dict[str, Any]:
    """How well a flag finds wrong answers."""
    tp = sum(f and w for f, w in zip(flagged, wrong, strict=True))
    k, lo, hi = kappa_ci(wrong, flagged)
    return {
        "flagged": sum(flagged),
        "precision": round(tp / max(1, sum(flagged)), 3),
        "recall": round(tp / max(1, sum(wrong)), 3),
        "kappa": [round(k, 3), round(lo, 3), round(hi, 3)],
    }


def labelled_answers(path: Path) -> dict[str, str]:
    with path.open(newline="") as f:
        return {r["qid"]: r["answer"] for r in csv.DictReader(f)}


def table(title: str, rows: dict[str, dict[str, Any]]) -> list[str]:
    lines = [
        "",
        title,
        "",
        "| Signal | Flagged | Precision | Recall | Kappa [95% CI] |",
        "|---|---|---|---|---|",
    ]
    for name, r in rows.items():
        k = r["kappa"]
        lines.append(
            f"| {name} | {r['flagged']} | {r['precision']} | {r['recall']} | "
            f"{k[0]} [{k[1]}, {k[2]}] |"
        )
    return lines


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--traj", type=Path, default=Path("results/agent/trajectories.jsonl"))
    ap.add_argument("--out", type=Path, default=Path("results/gate/online.md"))
    ap.add_argument("--cache", type=Path, default=Path(".cache"))
    ap.add_argument("--max-usd", type=float, default=0.10)
    a = ap.parse_args()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if not a.traj.exists() or not os.environ.get("ANTHROPIC_API_KEY"):
        a.out.write_text("online calibration: NOT MEASURED (no trajectories or no API key)\n")
        print(a.out.read_text())
        return

    from agent.model import AnthropicModel, cost_usd
    from evals.agent.run import HAIKU_EXTRA, MODEL, CachedModel, Spend

    spend = Spend(a.max_usd)

    def cached(prefix: str, max_tokens: int) -> CachedModel:
        inner = AnthropicModel(MODEL, max_tokens=max_tokens, extra=HAIKU_EXTRA)
        return CachedModel(inner, a.cache / "agent_llm" / f"{prefix}-{MODEL}.jsonl", spend)

    recs = load(a.traj)
    offline = judge(cached("judge", 8), recs)
    states = [as_state(r) for r in recs]
    tags = [failure_tags(s) for s in states]
    online, cap = cached("online-judge", JUDGE_MAX_TOKENS), QualityMonitor().evidence_chars

    def ask(s: dict[str, Any]) -> Any:
        msgs = judge_messages(s["question"], evidence(s, cap), s["answer"])
        return online.decide(msgs, [])

    with ThreadPoolExecutor(8) as pool:
        ds = list(pool.map(ask, states))
    verdicts = [parse_supported(d.text) for d in ds]
    signals = {
        "judge unsupported": [v is False for v in verdicts],
        "any free tag": [bool(t) for t in tags],
        "judge or any tag": [v is False or bool(t) for v, t in zip(verdicts, tags, strict=True)],
    }

    def against(ref: list[bool | None]) -> tuple[int, int, dict[str, dict[str, Any]]]:
        """Runs with both a reference and an online verdict; ref is True for a wrong answer."""
        ids = [i for i, w in enumerate(ref) if w is not None and verdicts[i] is not None]
        wrong = [bool(ref[i]) for i in ids]
        rows = {n: score([f[i] for i in ids], wrong) for n, f in signals.items()} if ids else {}
        return len(ids), sum(wrong), rows

    off: list[bool | None] = [None if (v := offline[r["qid"]]) is None else not v for r in recs]
    human, old = load_labels(LABELS), labelled_answers(LABELS)
    hum: list[bool | None] = [
        not human[r["qid"]]
        if r["qid"] in human and old[r["qid"]].strip() == r["outcome"]["answer"].strip()
        else None
        for r in recs
    ]
    n, w, rows = against(off)
    lines = table(
        f"Against the offline judge that sees the gold answer: {n} runs, {w} wrong.", rows
    )
    n, w, rows = against(hum)
    lines += table(f"Against human labels of the identical answer: {n} runs, {w} wrong.", rows)
    usd = sum(cost_usd(MODEL, d.input_tokens, d.output_tokens) for d in ds) / len(ds)
    lines += [
        "",
        f"{verdicts.count(None)} of {len(ds)} verdicts unparsed. ${usd:.6f} per judged run (list "
        f"price), new spend ${spend.usd:.4f}. Tags: {dict(Counter(t for ts in tags for t in ts))}",
        "",
    ]
    # Public dataset, so text may be printed here; the live path never does this.
    for r, d, v, o in zip(recs, ds, verdicts, off, strict=True):
        if v is None or (o is not None and (v is False) != o):
            why = " ".join(d.text.split())[:300]
            lines.append(f"- {r['qid']} online={v} offline_wrong={o}: {why}")
    a.out.write_text("\n".join(lines) + "\n")
    print(a.out.read_text())


if __name__ == "__main__":
    main()
