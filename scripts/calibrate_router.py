"""Fit τ_clef from an eval_routing.py --with-clef results file.

usage: PYTHONPATH=src calibrate_router.py RESULTS.json

Uses only rows where the keyword confidence is below τ_kw and Clef answered
(the rows where the routing rule can choose Clef). Prints a reliability
table of Clef confidence against observed accuracy, then the lowest
threshold in {0.00, 0.05, ..., 0.95} with the best combined accuracy on
those rows. Clef's confidence measures concentration, not correctness, so
the threshold comes from this table, never from the raw value.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


def fit_tau(rows: list[dict[str, Any]]) -> tuple[float, float]:
    """Choose τ_clef on the low-confidence rows.

    Args:
        rows: Low-confidence rows where Clef answered.

    Returns:
        (threshold, combined accuracy at that threshold). Ties go to the
        lower threshold.

    """
    best_tau, best_acc = 0.0, -1.0
    for step in range(20):
        tau = step / 20
        correct = sum((r["clef_ok"] if r["clef_confidence"] >= tau else r["kw_ok"]) for r in rows)
        acc = correct / len(rows)
        if acc > best_acc:
            best_tau, best_acc = tau, acc
    return best_tau, best_acc


def main() -> None:
    """Print the reliability table and the fitted threshold."""
    from beagle.core import router

    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    results = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    rows = [
        r
        for r in results
        if r["kw_confidence"] < router.ROUTING_THRESHOLD and r["clef_workflow"] is not None
    ]
    if not rows:
        raise SystemExit("no low-confidence rows with a Clef answer")
    print(f"tau_kw={router.ROUTING_THRESHOLD} rows={len(rows)}")
    print("confidence bucket    n   clef_acc   kw_acc")
    for lo in range(10):
        bucket = [
            r
            for r in rows
            if lo / 10 <= r["clef_confidence"] < (lo + 1) / 10
            or (lo == 9 and r["clef_confidence"] == 1.0)
        ]
        if bucket:
            clef_acc = sum(r["clef_ok"] for r in bucket) / len(bucket)
            kw_acc = sum(r["kw_ok"] for r in bucket) / len(bucket)
            print(
                f"  [{lo / 10:.1f}, {(lo + 1) / 10:.1f})  {len(bucket):>5}   {clef_acc:6.3f}   {kw_acc:6.3f}"
            )
    tau, acc = fit_tau(rows)
    print(f"tau_clef={tau:.2f} combined_acc_low={acc:.3f}")


if __name__ == "__main__":
    main()
