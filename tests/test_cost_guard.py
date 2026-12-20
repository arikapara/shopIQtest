import asyncio
import os
import subprocess
import sys
import unittest
from unittest import mock

from shopiq.cost import BudgetExceeded, CreditGuard
from shopiq.orchestrator import Orchestrator
from shopiq.sources import SyntheticSource

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class CountingSource(SyntheticSource):
    def __init__(self):
        super().__init__(latency=0)
        self.calls = []

    async def search_products(self, query, limit=10):
        self.calls.append(("search", query))
        return await super().search_products(query, limit=limit)

    async def get_offers(self, product_id):
        self.calls.append(("offers", product_id))
        return await super().get_offers(product_id)


class CostGuardTests(unittest.TestCase):
    def test_offers_charge_three_credits_each(self):
        guard = CreditGuard(SyntheticSource(latency=0), max_credits=100)
        asyncio.run(guard.get_offers("syn-1"))
        self.assertEqual(guard.spent, 3)

    def test_search_charges_one_credit_per_product_returned(self):
        guard = CreditGuard(SyntheticSource(latency=0), max_credits=100)
        products = asyncio.run(guard.search_products("wireless headphones"))
        self.assertEqual(guard.spent, len(products))  # 2 products, 2 credits

    def test_stops_before_going_over_limit(self):
        src = CountingSource()
        guard = CreditGuard(src, max_credits=5)
        with self.assertRaises(BudgetExceeded):
            asyncio.run(guard.get_offers("syn-1"))  # 3
            asyncio.run(guard.get_offers("syn-2"))  # would make 6 > 5
        self.assertEqual(guard.spent, 3)

    def test_budget_error_is_not_retried(self):
        # "wireless" matches all 4 products: search costs 4, then offers cost 3 each.
        # With 12 allowed: search 4 -> offers 7 -> offers 10 -> third offers would reach 13, so it stops.
        src = CountingSource()
        guard = CreditGuard(src, max_credits=12)
        orch = Orchestrator(guard, sleep=lambda h: asyncio.sleep(0))
        with self.assertRaises(BudgetExceeded):
            asyncio.run(orch.run("wireless"))
        self.assertEqual(sum(1 for c in src.calls if c[0] == "search"), 1)  # not re-sent
        self.assertEqual(sum(1 for c in src.calls if c[0] == "offers"), 2)  # third blocked, not retried

    def test_rejects_zero_limit(self):
        with self.assertRaises(ValueError):
            CreditGuard(SyntheticSource(latency=0), max_credits=0)


class CliTests(unittest.TestCase):
    def run_cli(self, *args, env=None):
        full_env = {k: v for k, v in os.environ.items() if k != "SHOPSAVVY_API_KEY"}
        full_env.update(env or {})
        return subprocess.run(
            [sys.executable, "-m", "shopiq", *args],
            cwd=ROOT, capture_output=True, text=True, env=full_env, timeout=60,
        )

    def test_mock_is_default_and_needs_no_key(self):
        result = self.run_cli("wireless headphones")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ShopIQ report for: wireless headphones", result.stdout)
        self.assertNotIn("LIVE run", result.stdout)

    def test_live_without_key_is_refused(self):
        result = self.run_cli("wireless headphones", "--source", "live")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SHOPSAVVY_API_KEY", result.stderr)


if __name__ == "__main__":
    unittest.main()
