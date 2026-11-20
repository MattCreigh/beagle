"""Evaluate Beagle routing against the labelled sets in tests/fixtures/routing_eval/.

usage:
    eval_routing.py workflows [--with-clef] [--out results.json]
    eval_routing.py tools [--k 5]

``workflows`` scores the keyword router (and, with ``--with-clef``, Clef and
the combined routing rule) per slice, prints a keyword confusion matrix and
an exact two-sided McNemar test. ``tools`` scores the suggest_tools shortlist.
Exit 0 on a completed run, 2 when a fixture is missing.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "routing_eval"


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p value from the discordant pair counts.

    Args:
        b: Pairs where only the first system is correct.
        c: Pairs where only the second system is correct.

    Returns:
        The p value; 1.0 when there are no discordant pairs.

    """
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2**n
    return min(1.0, 2 * tail)


def _load(name: str) -> list[dict[str, str]]:
    path = FIXTURES / name
    if not path.is_file():
        print(f"missing fixture: {path}", file=sys.stderr)
        raise SystemExit(2)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _acc(rows: list[dict[str, Any]], key: str) -> str:
    if not rows:
        return "   -  "
    return f"{sum(r[key] for r in rows) / len(rows):6.3f}"


def eval_workflows(with_clef: bool, out: Path | None) -> None:
    """Score workflow routing per slice and print the tables.

    Args:
        with_clef: Also call Clef and apply the combined routing rule.
        out: Optional path for per-row JSON results.

    """
    from beagle.core import router

    rows = _load("workflows.jsonl")
    results: list[dict[str, Any]] = []
    for row in rows:
        kw = router.route_query(row["query"])
        rec: dict[str, Any] = {
            **row,
            "kw_workflow": kw.workflow,
            "kw_confidence": kw.confidence,
            "kw_ok": kw.workflow == row["label"],
        }
        if with_clef:
            rec.update(_clef_fields(row["query"], kw))
        results.append(rec)

    by_slice: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in results:
        by_slice[rec["slice"]].append(rec)
        by_slice["ALL"].append(rec)
        low = rec["kw_confidence"] < router.ROUTING_THRESHOLD
        by_slice["kw_low" if low else "kw_high"].append(rec)

    cols = ["kw_ok"] + (["clef_ok", "combined_ok"] if with_clef else [])
    print(f"tau_kw={router.ROUTING_THRESHOLD}")
    print(f"{'slice':<12}{'n':>5}  " + "  ".join(f"{c:>11}" for c in cols))
    for name in ("core", "no_match", "confusable", "kw_low", "kw_high", "ALL"):
        recs = by_slice.get(name, [])
        print(f"{name:<12}{len(recs):>5}  " + "  ".join(f"{_acc(recs, c):>11}" for c in cols))

    confusion = Counter((r["label"], r["kw_workflow"]) for r in results if not r["kw_ok"])
    print("\nkeyword misroutes (label -> chosen), top 15:")
    for (label, chosen), n in confusion.most_common(15):
        print(f"  {n:>3}  {label} -> {chosen}")

    if with_clef:
        b = sum(1 for r in results if r["kw_ok"] and not r["combined_ok"])
        c = sum(1 for r in results if not r["kw_ok"] and r["combined_ok"])
        print(f"\nMcNemar keyword vs combined: b={b} c={c} p={mcnemar_exact(b, c):.4g}")
        failed = sum(1 for r in results if r["clef_workflow"] is None and r["clef_called"])
        print(f"clef calls={sum(r['clef_called'] for r in results)} failed={failed}")

    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(results, indent=1), encoding="utf-8")
        print(f"\nwrote {out}")


def _clef_fields(_query: str, _kw: Any) -> dict[str, Any]:
    raise SystemExit("needs WP-7")


def eval_tools(_k: int) -> None:
    """Score the suggest_tools shortlist (Recall@k).

    Args:
        _k: Shortlist size.

    """
    raise SystemExit("needs WP-9")


def main() -> None:
    """Parse arguments and run the chosen evaluation."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    wf = sub.add_parser("workflows")
    wf.add_argument("--with-clef", action="store_true")
    wf.add_argument("--out", type=Path)
    tl = sub.add_parser("tools")
    tl.add_argument("--k", type=int, default=5)
    args = parser.parse_args()
    if args.cmd == "workflows":
        eval_workflows(args.with_clef, args.out)
    else:
        eval_tools(args.k)


if __name__ == "__main__":
    main()
