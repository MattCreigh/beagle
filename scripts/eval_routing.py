"""Evaluate Beagle routing against the labelled sets in tests/fixtures/routing_eval/.

usage:
    PYTHONPATH=src eval_routing.py workflows [--with-clef] [--tau-clef T] [--out results.json]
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


def eval_workflows(with_clef: bool, out: Path | None, tau_override: float | None = None) -> None:
    """Score workflow routing per slice and print the tables.

    Args:
        with_clef: Also call Clef and apply the combined routing rule.
        out: Optional path for per-row JSON results.
        tau_override: τ_clef to use instead of config.toml [router].tau_clef.

    """
    from beagle.config.router_settings import load_router_settings
    from beagle.core import router

    rows = _load("workflows.jsonl")
    tau_clef = load_router_settings().tau_clef if tau_override is None else tau_override
    clefs = _clef_all([r["query"] for r in rows]) if with_clef else [None] * len(rows)
    results: list[dict[str, Any]] = []
    for row, clef in zip(rows, clefs, strict=True):
        kw = router.route_query(row["query"])
        rec: dict[str, Any] = {
            **row,
            "kw_workflow": kw.workflow,
            "kw_confidence": kw.confidence,
            "kw_ok": kw.workflow == row["label"],
        }
        if with_clef:
            rec.update(_clef_fields(kw, clef, row["label"], tau_clef))
        results.append(rec)

    by_slice: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in results:
        by_slice[rec["slice"]].append(rec)
        by_slice["ALL"].append(rec)
        low = rec["kw_confidence"] < router.ROUTING_THRESHOLD
        by_slice["kw_low" if low else "kw_high"].append(rec)

    cols = ["kw_ok"] + (["clef_ok", "combined_ok"] if with_clef else [])
    print(f"tau_kw={router.ROUTING_THRESHOLD} tau_clef={tau_clef}")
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


def _clef_all(queries: list[str]) -> list[Any]:
    """Ask Clef about every query, at most 3 in flight (the client's cap)."""
    import asyncio

    from beagle.core import router

    async def run() -> list[Any]:
        return list(await asyncio.gather(*(router.ask_clef(q) for q in queries)))

    return asyncio.run(run())


def _clef_fields(kw: Any, clef: Any, label: str, tau_clef: float) -> dict[str, Any]:
    """Score Clef alone and the routing rule (as if mode were "live")."""
    from beagle.core import router

    called = kw.confidence < router.ROUTING_THRESHOLD
    take_clef = called and clef is not None and clef.confidence >= tau_clef
    combined = clef.chosen if take_clef else kw.workflow
    return {
        "clef_called": called,
        "clef_workflow": clef.chosen if clef else None,
        "clef_confidence": clef.confidence if clef else None,
        "clef_ok": clef is not None and clef.chosen == label,
        "combined_workflow": combined,
        "combined_ok": combined == label,
    }


def eval_tools(k: int) -> None:
    """Score the suggest_tools shortlist: Recall@k on labelled rows.

    For the "none" slice no tool is correct; the script reports how often
    Clef's top tool has probability below 0.5 (Clef unsure), for reference.

    Args:
        k: Shortlist size.

    """
    import asyncio

    from beagle.infrastructure import mcp_beagle_server, mcp_utility_server

    mcp_beagle_server.build_app()
    rows = _load("tools.jsonl")

    async def run() -> list[dict[str, Any]]:
        outs = await asyncio.gather(
            *(mcp_utility_server.suggest_tools(r["query"], k) for r in rows)
        )
        return [json.loads(o) for o in outs]

    outs = asyncio.run(run())
    core = [(r, o) for r, o in zip(rows, outs, strict=True) if r["label"] != "none"]
    none = [(r, o) for r, o in zip(rows, outs, strict=True) if r["label"] == "none"]
    unavailable = sum(o["source"] != "clef" for o in outs)
    hits = [r["label"] in o["tools"] for r, o in core]
    top1 = [bool(o["tools"]) and o["tools"][0] == r["label"] for r, o in core]
    print(f"rows={len(rows)} unavailable={unavailable}")
    if core:
        print(
            f"Recall@{k}={sum(hits) / len(hits):.3f}  "
            f"top1={sum(top1) / len(top1):.3f}  n={len(core)}"
        )
    else:
        print(f"Recall@{k}=  -    top1=  -    n=0")
    unsure = sum(1 for _, o in none if o["tools"] and o["probabilities"][o["tools"][0]] < 0.5)
    print(f"none slice: top tool p<0.5 in {unsure}/{len(none)}")
    misses = Counter(r["label"] for (r, _), h in zip(core, hits, strict=True) if not h)
    print("most-missed tools:", misses.most_common(10))


def main() -> None:
    """Parse arguments and run the chosen evaluation."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    wf = sub.add_parser("workflows")
    wf.add_argument("--with-clef", action="store_true")
    wf.add_argument("--out", type=Path)
    wf.add_argument("--tau-clef", type=float, default=None)
    tl = sub.add_parser("tools")
    tl.add_argument("--k", type=int, default=5)
    args = parser.parse_args()
    if args.cmd == "workflows":
        eval_workflows(args.with_clef, args.out, args.tau_clef)
    else:
        eval_tools(args.k)


if __name__ == "__main__":
    main()
