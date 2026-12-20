"""Agent 2: Price and availability. Finds the best qualifying offer per candidate.

Scope (from the approved blueprint):
  - Tools: get_offers only.
  - Sources: ShopSavvy current offers (synthetic for now).
  - Rules: USD only, in stock only, at or below the hard cap (200 USD per item).
  - Never: return an offer above the cap, mark stock without a source,
    treat unknown shipping as zero, or convert currencies.
"""

from __future__ import annotations

import asyncio
from typing import Any

from shopiq.agents.base import Agent
from shopiq.models import AgentResult, Offer, Status
from shopiq.scope import ScopedView

ALLOWED_TOOLS = ("get_offers",)
HARD_CAP_USD = 200.0


class PriceAvailabilityAgent(Agent):
    name = "price_availability"

    def __init__(self, source, cap: float = HARD_CAP_USD):
        super().__init__(source)
        self.cap = cap

    async def run(self, query: str, context: dict[str, Any]) -> AgentResult:
        candidates = context.get("candidates", [])
        if not candidates:
            return self._result(Status.NO_DATA, notes=["no candidates from research"])

        trace: list[dict[str, Any]] = []
        view = ScopedView(self.source, ALLOWED_TOOLS, trace)
        offers_per_product = await asyncio.gather(*(view.get_offers(p.id) for p in candidates))

        payload: dict[str, Offer] = {}
        notes: list[str] = []
        for product, offers in zip(candidates, offers_per_product):
            qualifying = []
            for o in offers:
                if o.product_id != product.id:
                    continue  # never use an offer for a different product
                if o.currency != "USD":
                    notes.append(f"{product.id}: {o.currency} offer excluded (USD only)")
                    continue
                if not o.in_stock or o.price > self.cap:
                    continue
                qualifying.append(o)

            if not qualifying:
                notes.append(
                    f"{product.id}: no offer that is USD, in stock and at or below {self.cap:g} USD"
                )
                continue

            best = min(qualifying, key=lambda o: o.price)
            payload[product.id] = best
            if best.shipping_days is None:
                notes.append(f"{product.id}: shipping time unknown")

        if not payload:
            return self._result(Status.NO_DATA, notes=notes, trace=trace)
        status = Status.OK if len(payload) == len(candidates) else Status.PARTIAL
        return self._result(status, payload=payload, notes=notes, trace=trace)
