"""Data sources the agents read from.

The agents only talk to the `DataSource` protocol. The bundled
`SyntheticSource` returns fixed fake data so the pipeline runs offline.
Every record it returns is labelled as synthetic, so no output can be
mistaken for real market data. Swap in a real source (store API, scraper,
review feed) by implementing the same methods.
"""

from __future__ import annotations

import asyncio
from typing import Protocol

from shopiq.models import Offer, Product, Review


class DataSource(Protocol):
    name: str

    async def search_products(self, query: str) -> list[Product]: ...
    async def get_offers(self, product_id: str) -> list[Offer]: ...
    async def get_reviews(self, product_id: str) -> list[Review]: ...


_PRODUCTS = [
    Product("syn-1", "Synthetic ANC Headphones A", "Acme", "wireless headphones"),
    Product("syn-2", "Synthetic ANC Headphones B", "Zenith", "wireless headphones"),
    Product("syn-3", "Synthetic Budget Earbuds C", "Nova", "wireless earbuds"),
    Product("syn-4", "Synthetic Sport Earbuds D", "Acme", "wireless earbuds"),
]

_OFFERS = {
    "syn-1": [
        Offer("syn-1", "StoreOne", 249.0, "USD", True, 2),
        Offer("syn-1", "StoreTwo", 229.0, "USD", False, 5),
    ],
    "syn-2": [
        Offer("syn-2", "StoreOne", 199.0, "USD", True, 3),
    ],
    "syn-3": [
        Offer("syn-3", "StoreTwo", 59.0, "USD", True, None),  # shipping unknown
    ],
    "syn-4": [],  # no offers found: agents must report this, not invent one
}

_REVIEWS = {
    "syn-1": [
        Review("syn-1", 5, "Synthetic: great noise cancelling.", True),
        Review("syn-1", 4, "Synthetic: comfortable for long sessions.", True),
        Review("syn-1", 2, "Synthetic: app pairing was flaky.", False),
    ],
    "syn-2": [
        Review("syn-2", 4, "Synthetic: solid sound.", True),
    ],
    "syn-3": [],  # no reviews found
    "syn-4": [
        Review("syn-4", 3, "Synthetic: fits OK, battery average.", True),
        Review("syn-4", 3, "Synthetic: decent for the price.", False),
    ],
}


class SyntheticSource:
    name = "synthetic"

    def __init__(self, latency: float = 0.05):
        self._latency = latency  # simulate network calls for async practice

    async def search_products(self, query: str, limit: int = 10) -> list[Product]:
        await asyncio.sleep(self._latency)
        words = query.lower().split()
        # Every query word must appear in the category, so "headphones" does not pull in earbuds.
        matches = [p for p in _PRODUCTS if all(w in p.category for w in words)]
        return matches[:limit]

    async def get_offers(self, product_id: str) -> list[Offer]:
        await asyncio.sleep(self._latency)
        return list(_OFFERS.get(product_id, []))

    async def get_reviews(self, product_id: str) -> list[Review]:
        await asyncio.sleep(self._latency)
        return list(_REVIEWS.get(product_id, []))
