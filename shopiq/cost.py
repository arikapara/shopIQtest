"""Credit guard for live ShopSavvy runs.

Live calls cost money, so every live run has a hard credit limit. The guard
counts credits using ShopSavvy's documented prices and stops the run before
it would go over the limit.

Documented ShopSavvy costs (keyword search and offers at all retailers):
  - Keyword search: 1 credit per product returned. Reserved at worst case: `limit`.
  - Current offers, all retailers: 3 credits per product requested.
  - Reviews: not a ShopSavvy call, so no charge here.

The mock source costs nothing and is never wrapped.
"""

from __future__ import annotations

from typing import Any

DEFAULT_MAX_CREDITS = 30
SEARCH_COST_PER_PRODUCT = 1
OFFERS_COST_PER_PRODUCT = 3


class BudgetExceeded(RuntimeError):
    """Raised when the next call would go over the credit limit. Never retried."""


class CreditGuard:
    def __init__(self, source: Any, max_credits: int = DEFAULT_MAX_CREDITS):
        if max_credits <= 0:
            raise ValueError("max_credits must be greater than 0")
        self._source = source
        self.max_credits = max_credits
        self.spent = 0
        self.name = source.name

    def _check(self, cost: int) -> None:
        if self.spent + cost > self.max_credits:
            raise BudgetExceeded(
                f"next call costs up to {cost} credit(s); {self.spent} spent of {self.max_credits} allowed. "
                "Raise --max-credits to continue."
            )

    # Credits are reserved BEFORE each call and checked and recorded in one step, with no
    # await in between. Otherwise concurrent calls (the price agent runs them together)
    # all pass the check before any of them is charged.

    async def search_products(self, query: str, limit: int = 10):
        reserve = SEARCH_COST_PER_PRODUCT * limit  # worst case
        self._check(reserve)
        self.spent += reserve
        try:
            products = await self._source.search_products(query, limit=limit)
        except Exception:
            raise  # the reservation is kept: a failed call is still counted, conservatively
        self.spent -= reserve - SEARCH_COST_PER_PRODUCT * len(products)  # refund the unused part
        return products

    async def get_offers(self, product_id: str):
        self._check(OFFERS_COST_PER_PRODUCT)
        self.spent += OFFERS_COST_PER_PRODUCT
        return await self._source.get_offers(product_id)

    async def get_reviews(self, product_id: str):
        return await self._source.get_reviews(product_id)  # no ShopSavvy charge
