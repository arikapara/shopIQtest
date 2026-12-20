import asyncio
import os
import unittest
from unittest import mock

from shopiq.shopsavvy import BASE_URL, ShopSavvySource


def fake_fetch(responses):
    """Returns canned JSON per URL substring, and records the URLs it was asked for."""
    calls = []

    def fetch(url):
        calls.append(url)
        for key, payload in responses.items():
            if key in url:
                return payload
        raise AssertionError(f"unexpected URL {url}")

    fetch.calls = calls
    return fetch


class ShopSavvyTests(unittest.TestCase):
    def test_key_required_from_environment(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError) as ctx:
                ShopSavvySource()
        self.assertIn("SHOPSAVVY_API_KEY", str(ctx.exception))

    def test_search_reads_plain_array_and_envelope(self):
        for payload in (
            [{"id": "611247373064", "name": "Headphones A", "brand": "Acme"}],
            {"success": True, "data": [{"id": "611247373064", "name": "Headphones A", "brand": "Acme"}], "meta": {}},
        ):
            src = ShopSavvySource(api_key="test", fetch=fake_fetch({"products/search": payload}))
            products = asyncio.run(src.search_products("wireless headphones"))
            self.assertEqual([p.id for p in products], ["611247373064"])
            self.assertEqual(products[0].name, "Headphones A")

    def test_search_url_has_query_and_limit(self):
        fetch = fake_fetch({"products/search": []})
        asyncio.run(ShopSavvySource(api_key="test", fetch=fetch).search_products("iphone 15 pro", limit=5))
        self.assertTrue(fetch.calls[0].startswith(f"{BASE_URL}/products/search?"))
        self.assertIn("q=iphone+15+pro", fetch.calls[0])
        self.assertIn("limit=5", fetch.calls[0])

    def test_offers_map_availability_and_keep_shipping_unknown(self):
        payload = [{"id": "p1", "offers": [
            {"price": 199, "retailer": "StoreOne", "availability": "in", "timestamp": "2026-12-20T10:00:00Z"},
            {"price": 150, "retailer": "StoreTwo", "availability": "out"},
            {"price": 120, "retailer": "StoreThree"},  # availability omitted: unknown, so not in stock
        ]}]
        src = ShopSavvySource(api_key="test", fetch=fake_fetch({"products/offers": payload}))
        offers = asyncio.run(src.get_offers("p1"))
        by_merchant = {o.merchant: o for o in offers}
        self.assertTrue(by_merchant["StoreOne"].in_stock)
        self.assertFalse(by_merchant["StoreTwo"].in_stock)
        self.assertFalse(by_merchant["StoreThree"].in_stock)
        self.assertTrue(all(o.shipping_days is None for o in offers))
        self.assertTrue(all(o.currency == "USD" for o in offers))

    def test_offers_ignore_other_products(self):
        payload = [{"id": "other", "offers": [{"price": 1, "retailer": "X", "availability": "in"}]}]
        src = ShopSavvySource(api_key="test", fetch=fake_fetch({"products/offers": payload}))
        self.assertEqual(asyncio.run(src.get_offers("p1")), [])

    def test_reviews_are_not_provided(self):
        src = ShopSavvySource(api_key="test", fetch=fake_fetch({}))
        self.assertEqual(asyncio.run(src.get_reviews("p1")), [])


if __name__ == "__main__":
    unittest.main()
