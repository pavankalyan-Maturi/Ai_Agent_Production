"""Check the online signals against the human labels before trusting them.

usage: uv run python -m evals.online.calibrate --traj results/agent/trajectories.jsonl
The offline judge (evals/judge.py) sees the gold answer; the online one cannot. This runs the exact
online code (agent.quality) over the recorded runs and scores it against the same 100 human labels.
Needs ANTHROPIC_API_KEY for the judge; without it only the free tags are measured.
"""

from __future__ import annotations

import argparse
import os
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from agent.quality import QualityMonitor, evidence, failure_tags, judge_messages, parse_supported
from evals.judge import kappa_ci, load_labels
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


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--traj", type=Path, default=Path("results/agent/trajectories.jsonl"))
    ap.add_argument("--out", type=Path, default=Path("results/gate/online.md"))
    ap.add_argument("--cache", type=Path, default=Path(".cache"))
    ap.add_argument("--max-usd", type=float, default=0.10)
    a = ap.parse_args()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if not a.traj.exists():
        a.out.write_text("online calibration: NOT MEASURED (no trajectories)\n")
        print(a.out.read_text())
        return

    human = load_labels(LABELS)
    recs = [r for r in load(a.traj) if r["qid"] in human]
    wrong = [not human[r["qid"]] for r in recs]
    states = [as_state(r) for r in recs]
    tags = [failure_tags(s) for s in states]
    rows = {"any free tag": score([bool(t) for t in tags], wrong)}
    for t in sorted({t for ts in tags for t in ts}):
        rows[f"tag {t}"] = score([t in ts for ts in tags], wrong)

    note = "Judge: NOT MEASURED (no ANTHROPIC_API_KEY)."
    if os.environ.get("ANTHROPIC_API_KEY"):
        from agent.model import AnthropicModel, cost_usd
        from evals.agent.run import HAIKU_EXTRA, MODEL, CachedModel, Spend

        spend = Spend(a.max_usd)
        jm = CachedModel(
            AnthropicModel(MODEL, max_tokens=8, extra=HAIKU_EXTRA),
            a.cache / "agent_llm" / f"online-judge-{MODEL}.jsonl",
            spend,
        )
        cap = QualityMonitor().evidence_chars

        def ask(s: dict[str, Any]) -> Any:
            return jm.decide(judge_messages(s["question"], evidence(s, cap), s["answer"]), [])

        with ThreadPoolExecutor(8) as pool:
            ds = list(pool.map(ask, states))
        verdicts = [parse_supported(d.text) for d in ds]
        ok = [i for i, v in enumerate(verdicts) if v is not None]
        w = [wrong[i] for i in ok]
        unsup = [not verdicts[i] for i in ok]
        rows["judge unsupported"] = score(unsup, w)
        rows["judge unsupported or any tag"] = score(
            [u or bool(tags[i]) for u, i in zip(unsup, ok, strict=True)], w
        )
        list_usd = sum(cost_usd(MODEL, d.input_tokens, d.output_tokens) for d in ds)
        misses = [recs[i]["qid"] for i, u in zip(ok, unsup, strict=True) if u != wrong[i]]
        note = (
            f"Judge {MODEL}: {len(ds) - len(ok)} unparsed, ${list_usd / len(ds):.6f} per judged run "
            f"(list price), new spend ${spend.usd:.4f}. Disagrees with the human on: "
            f"{', '.join(misses) or 'none'}."
        )

    lines = [
        f"Online signals vs {len(recs)} human labels ({sum(wrong)} wrong answers).",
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
    lines += ["", note, "", f"Tag counts: {dict(Counter(t for ts in tags for t in ts))}"]
    a.out.write_text("\n".join(lines) + "\n")
    print(a.out.read_text())


if __name__ == "__main__":
    main()
