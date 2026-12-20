import asyncio
import unittest

from shopiq.agents.price import HARD_CAP_USD, PriceAvailabilityAgent
from shopiq.agents.quality import QualityReviewsAgent
from shopiq.models import Offer, Product, Review, Status
from shopiq.orchestrator import Orchestrator
from shopiq.scope import ToolNotAllowed, ScopedView
from shopiq.sources import SyntheticSource


class FixedSource(SyntheticSource):
    """Returns exactly the offers and reviews given, for blueprint test cases."""

    def __init__(self, offers=None, reviews=None):
        super().__init__(latency=0)
        self._offers = offers or {}
        self._reviews = reviews or {}

    async def get_offers(self, product_id):
        return list(self._offers.get(product_id, []))

    async def get_reviews(self, product_id):
        return list(self._reviews.get(product_id, []))


def product(pid):
    return Product(pid, f"Product {pid}", "B", "thing")


def offer(pid, price, currency="USD", in_stock=True, shipping=2):
    return Offer(pid, "StoreX", price, currency, in_stock, shipping)


class PriceAgentTests(unittest.TestCase):
    def run_price(self, offers, pids):
        agent = PriceAvailabilityAgent(FixedSource(offers=offers))
        return asyncio.run(agent.run("thing", {"candidates": [product(p) for p in pids]}))

    def test_case_4_cap_boundary(self):
        # Blueprint test case 4: exactly 200.00 is in, 200.01 is out.
        result = self.run_price(
            {"at": [offer("at", 200.00)], "over": [offer("over", 200.01)]},
            ["at", "over"],
        )
        self.assertIn("at", result.payload)
        self.assertNotIn("over", result.payload)
        self.assertEqual(result.status, Status.PARTIAL)

    def test_case_5_non_usd_excluded_not_converted(self):
        # Blueprint test case 5: 150 EUR is excluded, not converted.
        result = self.run_price({"eur": [offer("eur", 150.0, currency="EUR")]}, ["eur"])
        self.assertEqual(result.status, Status.NO_DATA)
        self.assertEqual(result.payload, {})
        self.assertTrue(any("EUR offer excluded" in n for n in result.notes))

    def test_out_of_stock_ignored(self):
        result = self.run_price({"x": [offer("x", 50.0, in_stock=False)]}, ["x"])
        self.assertEqual(result.payload, {})

    def test_unknown_shipping_stays_unknown(self):
        result = self.run_price({"x": [offer("x", 50.0, shipping=None)]}, ["x"])
        self.assertIsNone(result.payload["x"].shipping_days)

    def test_only_offer_and_trace(self):
        result = self.run_price({"x": [offer("x", 50.0)]}, ["x"])
        self.assertEqual({s["tool"] for s in result.trace}, {"get_offers"})

    def test_cannot_call_other_tools(self):
        view = ScopedView(SyntheticSource(latency=0), ("get_offers",), trace=[])
        with self.assertRaises(ToolNotAllowed):
            asyncio.run(view.get_reviews("x"))
        with self.assertRaises(ToolNotAllowed):
            asyncio.run(view.checkout("x"))

    def test_default_cap_is_200(self):
        self.assertEqual(HARD_CAP_USD, 200.0)


class QualityAgentTests(unittest.TestCase):
    def run_quality(self, reviews, pids):
        agent = QualityReviewsAgent(FixedSource(reviews=reviews))
        return asyncio.run(agent.run("thing", {"candidates": [product(p) for p in pids]}))

    def test_case_6_no_reviews_is_not_scored(self):
        # Blueprint test case 6: no review data, so no review score is invented.
        result = self.run_quality({}, ["x"])
        self.assertEqual(result.status, Status.NO_DATA)
        self.assertNotIn("x", result.payload)
        self.assertIn("x: no reviews found", result.notes)

    def test_review_for_another_product_is_dropped(self):
        reviews = {"x": [Review("y", 1.0, "wrong product", True)] * 3}
        result = self.run_quality(reviews, ["x"])
        self.assertNotIn("x", result.payload)
        self.assertTrue(any("dropped" in n for n in result.notes))

    def test_summary_for_enough_reviews(self):
        reviews = {"x": [Review("x", 4.0, "", True)] * 3}
        result = self.run_quality(reviews, ["x"])
        self.assertEqual(result.payload["x"]["avg_rating"], 4.0)
        self.assertFalse(result.payload["x"]["low_confidence"])

    def test_only_reviews_tool_is_called(self):
        result = self.run_quality({"x": [Review("x", 4.0, "", True)]}, ["x"])
        self.assertEqual({s["tool"] for s in result.trace}, {"get_reviews"})

    def test_cannot_call_other_tools(self):
        view = ScopedView(SyntheticSource(latency=0), ("get_reviews",), trace=[])
        with self.assertRaises(ToolNotAllowed):
            asyncio.run(view.get_offers("x"))


class CapInOrchestratorTests(unittest.TestCase):
    def test_quality_skipped_when_nothing_passes_cap(self):
        source = FixedSource(
            offers={"syn-1": [offer("syn-1", 230.0)], "syn-2": [offer("syn-2", 250.0)]},
            reviews={"syn-1": [Review("syn-1", 5, "", True)] * 3},
        )
        report = asyncio.run(Orchestrator(source).run("wireless headphones"))
        quality = {r.agent: r for r in report.agent_results}["quality_reviews"]
        self.assertEqual(quality.status, Status.NO_DATA)
        self.assertIn("skipped", quality.notes[0])
        self.assertTrue(all(r.price_best is None for r in report.reports))


if __name__ == "__main__":
    unittest.main()
