"""Agent 3: Quality and reviews. Summarises buyer reviews for products that passed the cap.

Scope (from the approved blueprint):
  - Tools: get_reviews only.
  - Sources: Oxylabs product reviews (synthetic for now).
  - Input: only products that passed the price cap (the orchestrator filters them).
  - Never: score a product with no review data, use reviews belonging to a different product.
"""

from __future__ import annotations

import asyncio
from typing import Any

from shopiq.agents.base import Agent
from shopiq.models import AgentResult, Review, Status
from shopiq.scope import ScopedView

ALLOWED_TOOLS = ("get_reviews",)
MIN_REVIEWS = 3  # below this the average is too thin to trust


class QualityReviewsAgent(Agent):
    name = "quality_reviews"

    async def run(self, query: str, context: dict[str, Any]) -> AgentResult:
        candidates = context.get("candidates", [])
        if not candidates:
            return self._result(Status.NO_DATA, notes=["no candidates from price check"])

        trace: list[dict[str, Any]] = []
        view = ScopedView(self.source, ALLOWED_TOOLS, trace)
        reviews_per_product = await asyncio.gather(*(view.get_reviews(p.id) for p in candidates))

        payload: dict[str, dict[str, Any]] = {}
        notes: list[str] = []
        for product, reviews in zip(candidates, reviews_per_product):
            own = []
            for r in reviews:
                if r.product_id != product.id:
                    notes.append(f"{product.id}: review for another product dropped")
                    continue
                own.append(r)

            if not own:
                notes.append(f"{product.id}: no reviews found")
                continue
            payload[product.id] = self._summarise(own)
            if len(own) < MIN_REVIEWS:
                notes.append(f"{product.id}: only {len(own)} review(s), low confidence")

        if not payload:
            return self._result(Status.NO_DATA, notes=notes, trace=trace)
        status = Status.OK if len(payload) == len(candidates) else Status.PARTIAL
        return self._result(status, payload=payload, notes=notes, trace=trace)

    @staticmethod
    def _summarise(reviews: list[Review]) -> dict[str, Any]:
        verified = [r for r in reviews if r.verified]
        avg_all = sum(r.rating for r in reviews) / len(reviews)
        # Prefer verified buyers when there are enough of them.
        avg = (
            sum(r.rating for r in verified) / len(verified)
            if len(verified) >= MIN_REVIEWS
            else avg_all
        )
        return {
            "avg_rating": round(avg, 2),
            "count": len(reviews),
            "verified_share": round(len(verified) / len(reviews), 2),
            "low_confidence": len(reviews) < MIN_REVIEWS,
        }
