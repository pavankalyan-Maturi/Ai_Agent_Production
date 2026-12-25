"""Pick the drift alert rule by simulation: false alarms against detection delay.

usage: uv run python -m evals.online.drift
The alert looks at a rolling window again and again, so a "95%" bound fires far more often than 5%
of the time. This measures how often, instead of trusting the nominal level. The chosen rule is
the one written in deploy/compose/prometheus/rules/quality.yml.
"""

from __future__ import annotations

import argparse
import math
from typing import Any

import numpy as np

MIN_N = 30


def wilson_lower(bad: Any, n: Any, z: float) -> Any:
    """Lower confidence bound of the rate bad/n. Same formula as the PromQL rule."""
    p = bad / n
    mid = p + z * z / (2 * n)
    half = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (mid - half) / (1 + z * z / n)


def first_alarm(x: np.ndarray, base: float, window: int, rule: str, z: float) -> np.ndarray:
    """Judged runs until the first alarm, per simulated stream (row). inf = never."""
    c = np.pad(np.cumsum(x, axis=1), ((0, 0), (1, 0)))
    end = np.arange(MIN_N, x.shape[1] + 1)
    start = np.maximum(0, end - window)
    bad, n = c[:, end] - c[:, start], (end - start).astype(float)
    fire = bad / n > base + 0.10 if rule == "margin" else wilson_lower(bad, n, z) > base
    return np.where(fire.any(axis=1), end[fire.argmax(axis=1)], math.inf)


def simulate(base: float, shifted: float, window: int, streams: int = 2000, seed: int = 0) -> list:
    """Healthy: any alarm within 1000 judged runs is false. Shifted: a full healthy window first."""
    rng = np.random.default_rng(seed)
    healthy = rng.random((streams, 1000)) < base
    before = rng.random((streams, window)) < base
    after = rng.random((streams, 1000)) < shifted
    rows = []
    for rule, z in (("margin", 0.0), ("wilson", 1.96), ("wilson", 2.58), ("wilson", 3.29)):
        false = np.isfinite(first_alarm(healthy, base, window, rule, z)).mean()
        # Alarms inside the healthy prefix are not detections; drop those streams.
        t = first_alarm(np.hstack([before, after]), base, window, rule, z) - window
        t = t[t > 0]
        rows.append(
            {
                "rule": "rate > base + 0.10" if rule == "margin" else f"Wilson z={z}",
                "false_alarm_per_1000": round(float(false), 3),
                "delay_p50": float(np.median(t)),
                "delay_p90": float(np.quantile(t, 0.9, method="higher")),
            }
        )
    return rows


def observed(wrong: float, recall: float, false_flag: float) -> float:
    """Rate a noisy judge reports when `wrong` of the answers really are wrong."""
    return wrong * recall + (1 - wrong) * false_flag


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wrong", type=float, default=0.227, help="true wrong-answer rate, healthy")
    ap.add_argument("--recall", type=float, default=0.409, help="judge recall (RESULTS Phase 9)")
    ap.add_argument("--false-flag", type=float, default=0.107, help="judge false-flag rate")
    ap.add_argument("--window", type=int, default=200)
    a = ap.parse_args()
    # First the judge as measured, then a perfect one, to show what its noise costs.
    for name, rec, ff in (("measured", a.recall, a.false_flag), ("perfect", 1.0, 0.0)):
        base = observed(a.wrong, rec, ff)
        for factor in (2, 3):
            bad = min(1.0, factor * a.wrong)
            print(
                f"\n{name} judge, wrong answers {a.wrong:.0%} -> {bad:.0%}: it reports "
                f"{base:.3f} -> {observed(bad, rec, ff):.3f}, window {a.window}\n"
            )
            print("| Rule | P(false alarm in 1000 healthy) | Delay p50 | Delay p90 |")
            print("|---|---|---|---|")
            for r in simulate(base, observed(bad, rec, ff), a.window):
                print("| " + " | ".join(str(v) for v in r.values()) + " |")


if __name__ == "__main__":
    main()
