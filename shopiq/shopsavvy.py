"""ShopSavvy data source for ShopIQ.

Reads the API key from the environment (SHOPSAVVY_API_KEY). The key is never
written to code, logs or error messages, and it is sent only in the
Authorization header.

Endpoints (from ShopSavvy's documentation):
  - Keyword search:    GET /v1/products/search?q=...&limit=...
  - Current offers:    GET /v1/products/offers?ids=...   (up to 100 ids, USD only)

Known gaps, handled on purpose:
  - Shipping time is not documented, so shipping_days is always None ("unknown").
  - Offer availability is "in", "out" or omitted. Omitted means unknown, and is
    treated as NOT in stock.
  - The documentation shows two response shapes (a plain array, and a
    {"success", "data", "meta"} envelope). Both are accepted.
  - Field names for search results are not confirmed in the documentation. They
    are read defensively and must be checked on the first live run.
  - ShopSavvy does not provide reviews. get_reviews returns [] so the quality
    agent reports "no reviews found" until a review source is connected.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from shopiq.models import Offer, Product, Review

BASE_URL = "https://api.shopsavvy.com/v1"
KEY_ENV = "SHOPSAVVY_API_KEY"


def _unwrap(payload: Any) -> list[Any]:
    """Accept either a plain array or the {"success", "data", "meta"} envelope."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        return payload["data"]
    return []


def _default_fetch(key: str) -> Callable[[str], Any]:
    def fetch(url: str) -> Any:
        req = Request(url, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
        try:
            with urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            # Report the status only. The URL and headers are not included.
            raise RuntimeError(f"ShopSavvy returned HTTP {exc.code}") from None
    return fetch


class ShopSavvySource:
    name = "shopsavvy"

    def __init__(self, api_key: str | None = None, fetch: Callable[[str], Any] | None = None):
        key = api_key if api_key is not None else os.environ.get(KEY_ENV)
        if fetch is None and not key:
            raise RuntimeError(f"Set the {KEY_ENV} environment variable to use ShopSavvy.")
        self._fetch = fetch or _default_fetch(key)

    async def search_products(self, query: str, limit: int = 10) -> list[Product]:
        url = f"{BASE_URL}/products/search?{urlencode({'q': query, 'limit': limit})}"
        items = _unwrap(await asyncio.to_thread(self._fetch, url))
        products = []
        for item in items[:limit]:
            pid = item.get("id") or item.get("identifier")
            if not pid:
                continue  # no identifier means no offers can be looked up
            products.append(Product(
                id=str(pid),
                name=str(item.get("name") or item.get("title") or pid),
                brand=str(item.get("brand") or "unknown"),
                category=query.lower(),
            ))
        return products

    async def get_offers(self, product_id: str) -> list[Offer]:
        url = f"{BASE_URL}/products/offers?{urlencode({'ids': product_id})}"
        items = _unwrap(await asyncio.to_thread(self._fetch, url))
        offers: list[Offer] = []
        for product in items:
            if str(product.get("id", product_id)) != product_id:
                continue  # never take offers that belong to another product
            for o in product.get("offers", []):
                price = o.get("price")
                if not isinstance(price, (int, float)):
                    continue
                offers.append(Offer(
                    product_id=product_id,
                    merchant=str(o.get("retailer") or "unknown"),
                    price=float(price),
                    currency="USD",  # ShopSavvy documents USD offers only
                    in_stock=o.get("availability") == "in",  # omitted = unknown = not in stock
                    shipping_days=None,  # not documented, so never guessed
                ))
        return offers

    async def get_reviews(self, product_id: str) -> list[Review]:
        # ShopSavvy has no reviews. A review source must be added for the quality agent.
        return []


if __name__ == "__main__":
    # Smoke test to run on your own machine: python -m shopiq.shopsavvy "wireless headphones"
    import sys

    async def main() -> None:
        from shopiq.cost import CreditGuard

        src = CreditGuard(ShopSavvySource(), max_credits=15)  # smoke test is capped at 15 credits
        query = " ".join(sys.argv[1:]) or "wireless headphones"
        products = await src.search_products(query)
        print(f"{len(products)} product(s) for '{query}'")
        for p in products[:5]:
            offers = await src.get_offers(p.id)
            best = min((o.price for o in offers if o.in_stock), default=None)
            print(f"  {p.id}  {p.name}  offers={len(offers)}  best in-stock={best}")

    asyncio.run(main())
