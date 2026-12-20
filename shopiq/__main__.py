"""CLI: choose the data source and the cost.

  python -m shopiq "wireless headphones"                       # mock data, free (default)
  python -m shopiq "wireless headphones" --source live --max-credits 30
                                                               # ShopSavvy, uses your API key and credits

Live mode needs SHOPSAVVY_API_KEY in the environment and is blocked unless
--source live is given. Every live run is capped by --max-credits.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from shopiq.cost import DEFAULT_MAX_CREDITS, BudgetExceeded, CreditGuard
from shopiq.orchestrator import Orchestrator
from shopiq.sources import SyntheticSource
from shopiq.shopsavvy import KEY_ENV, ShopSavvySource


def render(report) -> str:
    lines = [f"ShopIQ report for: {report.query}", ""]
    if not report.reports:
        lines.append("No candidates found.")
    for i, r in enumerate(report.reports, 1):
        offer = r.price_best
        price = f"{offer.price:.2f} {offer.currency} at {offer.merchant}" if offer else "no price data"
        q = r.quality
        quality = f"{q['avg_rating']}/5 from {q['count']} review(s)" if q else "no review data"
        score = f"{r.score:.3f}" if r.score is not None else "n/a"
        lines.append(f"{i}. {r.product.name} [{r.product.brand}] score={score}")
        lines.append(f"     price: {price}")
        lines.append(f"     quality: {quality}")
        if r.missing:
            lines.append(f"     missing: {', '.join(r.missing)}")
    lines.append("")
    lines.append("Agent status:")
    for res in report.agent_results:
        lines.append(f"  {res.agent}: {res.status.value} {('- ' + '; '.join(res.notes)) if res.notes else ''}")
    return "\n".join(lines)


def build_source(mode: str, max_credits: int):
    if mode == "mock":
        return SyntheticSource(), None
    if not os.environ.get(KEY_ENV):
        sys.exit(f"Live mode needs the {KEY_ENV} environment variable. Mock mode needs no key.")
    guard = CreditGuard(ShopSavvySource(), max_credits=max_credits)
    return guard, guard


def main() -> None:
    parser = argparse.ArgumentParser(prog="shopiq", description="ShopIQ shopping search")
    parser.add_argument("query", help="what the shopper wants, e.g. 'wireless headphones'")
    parser.add_argument("--budget", type=float, default=None, help="optional budget used only for scoring")
    parser.add_argument("--cap", type=float, default=200.0, help="hard cap per item in USD (default 200)")
    parser.add_argument("--source", choices=["mock", "live"], default="mock",
                        help="mock = fake data, free (default). live = ShopSavvy, uses credits.")
    parser.add_argument("--max-credits", type=int, default=DEFAULT_MAX_CREDITS,
                        help=f"live mode only: stop before exceeding this many credits (default {DEFAULT_MAX_CREDITS})")
    args = parser.parse_args()

    source, guard = build_source(args.source, args.max_credits)
    if guard:
        print(f"LIVE run: ShopSavvy, limit {guard.max_credits} credits. Searches cost 1 credit per product, "
              f"offers cost 3 per product.")
    try:
        report = asyncio.run(Orchestrator(source, cap=args.cap).run(args.query, budget=args.budget))
    except BudgetExceeded as exc:
        sys.exit(f"Stopped: {exc}")

    print(render(report))
    if guard:
        print(f"\nCredits used: {guard.spent} of {guard.max_credits}")


if __name__ == "__main__":
    main()
