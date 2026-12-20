import asyncio
import unittest

from shopiq.agents.quality import QualityReviewsAgent
from shopiq.models import Review, Status
from shopiq.orchestrator import Orchestrator
from shopiq.sources import SyntheticSource


class OrchestratorTests(unittest.TestCase):
    def run_query(self, query, budget=None):
        return asyncio.run(Orchestrator(SyntheticSource(latency=0)).run(query, budget=budget))

    def test_no_match_returns_empty_report(self):
        report = self.run_query("kitchen blender")
        self.assertEqual(report.reports, [])
        self.assertEqual(report.agent_results[0].status, Status.NO_DATA)

    def test_missing_offers_are_not_invented(self):
        report = self.run_query("wireless earbuds")
        by_id = {r.product.id: r for r in report.reports}
        self.assertIsNone(by_id["syn-4"].price_best)
        self.assertIn("price_availability", by_id["syn-4"].missing)

    def test_unknown_shipping_is_kept_as_none(self):
        report = self.run_query("wireless earbuds")
        by_id = {r.product.id: r for r in report.reports}
        self.assertIsNone(by_id["syn-3"].price_best.shipping_days)

    def test_low_review_count_is_flagged(self):
        report = self.run_query("wireless headphones")
        by_id = {r.product.id: r for r in report.reports}
        self.assertTrue(by_id["syn-2"].quality["low_confidence"])

    def test_budget_affects_score(self):
        cheap = self.run_query("wireless headphones", budget=500)
        tight = self.run_query("wireless headphones", budget=250)
        s1 = {r.product.id: r.score for r in cheap.reports}
        s2 = {r.product.id: r.score for r in tight.reports}
        self.assertGreater(s1["syn-2"], s2["syn-2"])

    def test_failing_agent_does_not_sink_report(self):
        class Broken(QualityReviewsAgent):
            async def run(self, query, context):
                raise RuntimeError("feed down")

        async def no_sleep(hours):
            pass

        orch = Orchestrator(SyntheticSource(latency=0), sleep=no_sleep)
        orch.quality = Broken(orch.quality.source)
        report = asyncio.run(orch.run("wireless headphones"))
        statuses = {r.agent: r.status for r in report.agent_results}
        self.assertEqual(statuses["quality_reviews"], Status.ERROR)
        self.assertIn(statuses["price_availability"], (Status.OK, Status.PARTIAL))
        by_id = {r.product.id: r for r in report.reports}
        self.assertIsNotNone(by_id["syn-2"].price_best)  # 199 USD, under the cap

    def test_verified_average_used_when_enough_verified(self):
        reviews = [
            Review("x", 5, "", True), Review("x", 5, "", True), Review("x", 5, "", True),
            Review("x", 1, "", False),
        ]
        summary = QualityReviewsAgent._summarise(reviews)
        self.assertEqual(summary["avg_rating"], 5.0)
        self.assertEqual(summary["verified_share"], 0.75)


if __name__ == "__main__":
    unittest.main()
