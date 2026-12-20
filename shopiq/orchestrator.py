"""Orchestrator (the Loop): runs one request through the three agents, checks results,
and re-sends a failed agent on its own.

Flow (from the approved blueprint):
    research  ──►  price_availability  ──►  quality_reviews (passing products only)  ──►  merge + notify

Retry rules:
  - Only an agent that returns ERROR is re-sent. OK, PARTIAL and NO_DATA are not retried,
    because a retry would return the same gap.
  - Re-sends only that agent. Research is not re-run; its candidates are reused.
  - At most MAX_ATTEMPTS per agent: the first attempt plus 2 re-sends.
  - RETRY_GAP_HOURS between attempts.

Checks on each result:
  - Price: any offer above the cap is dropped; the product is not passed to quality.
  - Dates: not defined yet. The log says so instead of guessing.
"""

from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

from shopiq.agents.price import HARD_CAP_USD, PriceAvailabilityAgent
from shopiq.agents.quality import QualityReviewsAgent
from shopiq.agents.research import ProductResearchAgent
from shopiq.cost import BudgetExceeded
from shopiq.models import AgentResult, ProductReport, ShopReport, Status
from shopiq.sources import DataSource

# Weights for the final score. Dimensions with no data are dropped and the
# rest are re-normalised, so a missing value never counts as a good or bad one.
WEIGHTS = {"price": 0.4, "quality": 0.4, "availability": 0.2}

MAX_ATTEMPTS = 3  # first attempt + 2 re-sends
RETRY_GAP_HOURS = 3

Sleep = Callable[[float], Awaitable[None]]
Notify = Callable[[ShopReport], None]


async def _real_sleep(hours: float) -> None:
    await asyncio.sleep(hours * 3600)


class Orchestrator:
    def __init__(
        self,
        source: DataSource,
        cap: float = HARD_CAP_USD,
        sleep: Sleep | None = None,
        notify: Notify | None = None,
    ):
        self.cap = cap
        self.research = ProductResearchAgent(source)
        self.price = PriceAvailabilityAgent(source, cap=cap)
        self.quality = QualityReviewsAgent(source)
        self._sleep = sleep or _real_sleep
        self._notify = notify

    async def run(self, query: str, budget: float | None = None) -> ShopReport:
        log: list[str] = []
        attempts: dict[str, int] = {}
        elapsed = 0.0

        def say(msg: str) -> None:
            log.append(f"t+{elapsed:g}h  {msg}")

        async def call(agent, ctx: dict[str, Any]) -> AgentResult:
            nonlocal elapsed
            result: AgentResult | None = None
            for attempt in range(1, MAX_ATTEMPTS + 1):
                attempts[agent.name] = attempt
                say(f"{agent.name}: attempt {attempt}")
                result = await self._safe(agent, query, ctx)
                if result.status != Status.ERROR:
                    say(f"{agent.name}: {result.status.value}")
                    return result
                say(f"{agent.name}: error ({'; '.join(result.notes) or 'no detail'})")
                if attempt < MAX_ATTEMPTS:
                    elapsed += RETRY_GAP_HOURS
                    await self._sleep(RETRY_GAP_HOURS)
                    say(f"{agent.name}: re-sending after {RETRY_GAP_HOURS}h")
            say(f"{agent.name}: failed after {MAX_ATTEMPTS} attempts")
            return result  # type: ignore[return-value]

        results: list[AgentResult] = []

        # Step 1: research. Everything else depends on its candidates.
        research = await call(self.research, {})
        results.append(research)
        candidates = list(research.payload.values())
        if not candidates:
            say("stop: no candidates to check")
            return self._finish(query, [], results, log, attempts)

        # Step 2: price for every candidate.
        price = await call(self.price, {"candidates": candidates})
        results.append(price)

        # Check: price cap. Products with no offer at or below the cap do not go on to quality.
        passing = []
        for p in candidates:
            offer = price.payload.get(p.id)
            if offer is None:
                say(f"check: {p.id} has no qualifying offer, not sent to quality")
            elif offer.price > self.cap:
                say(f"check: {p.id} at {offer.price:g} is above the {self.cap:g} cap, dropped")
            else:
                say(f"check: {p.id} at {offer.price:g} is within the {self.cap:g} cap")
                passing.append(p)
        say("check: dates not defined yet, skipped")

        # Step 3: quality only for products that passed the cap.
        if passing:
            quality = await call(self.quality, {"candidates": passing})
        else:
            quality = AgentResult(
                agent=self.quality.name,
                status=Status.NO_DATA,
                notes=["skipped: no product passed the price cap"],
            )
            say("quality_reviews: skipped, no product passed the cap")
        results.append(quality)

        return self._finish(query, candidates, [research, price, quality], log, attempts,
                            price=price, quality=quality, budget=budget)

    def _finish(self, query, candidates, results, log, attempts, price=None, quality=None, budget=None):
        reports = []
        if candidates:
            reports = [self._merge(p, price, quality, budget, self.cap) for p in candidates]
            reports.sort(key=lambda r: (r.score is None, -(r.score or 0)))
        report = ShopReport(query=query, reports=reports, agent_results=results,
                            log=log, attempts=attempts)
        if self._notify:
            self._notify(report)
            log.append("notify: sent")
        else:
            log.append("notify: app notification not connected, not sent")
        return report

    @staticmethod
    async def _safe(agent, query: str, ctx: dict[str, Any]) -> AgentResult:
        """One failing agent must not sink the whole report."""
        try:
            return await agent.run(query, ctx)
        except BudgetExceeded:
            raise  # a spending limit is not a transient error: never retry it
        except Exception as exc:  # noqa: BLE001 - we report, not hide, the error
            return AgentResult(agent=agent.name, status=Status.ERROR, notes=[repr(exc)])

    @staticmethod
    def _merge(product, price, quality, budget, cap) -> ProductReport:
        best_offer = price.payload.get(product.id) if price else None
        # Second cap check: the price agent and the loop should already enforce it.
        if best_offer is not None and best_offer.price > cap:
            best_offer = None
        q = quality.payload.get(product.id) if (quality and best_offer is not None) else None

        missing = []
        if best_offer is None:
            missing.append("price_availability")
        elif q is None:
            missing.append("quality_reviews")

        parts: dict[str, float] = {}
        if best_offer is not None:
            if budget:
                parts["price"] = max(0.0, min(1.0, 1 - best_offer.price / budget))
            parts["availability"] = 1.0 if best_offer.shipping_days is not None else 0.5
        if q is not None:
            parts["quality"] = (q["avg_rating"] - 1) / 4  # map 1..5 onto 0..1

        score = None
        if parts:
            total_w = sum(WEIGHTS[k] for k in parts)
            score = round(sum(WEIGHTS[k] * v for k, v in parts.items()) / total_w, 3)

        return ProductReport(product=product, price_best=best_offer, quality=q, score=score, missing=missing)
