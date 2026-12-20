import asyncio
import unittest

from shopiq.agents.price import PriceAvailabilityAgent
from shopiq.models import Status
from shopiq.orchestrator import MAX_ATTEMPTS, RETRY_GAP_HOURS, Orchestrator
from shopiq.sources import SyntheticSource


class FlakyPriceAgent(PriceAvailabilityAgent):
    """Fails the first `failures` calls with an exception, then works normally."""

    def __init__(self, source, failures):
        super().__init__(source)
        self.failures = failures
        self.calls = 0

    async def run(self, query, context):
        self.calls += 1
        if self.calls <= self.failures:
            raise TimeoutError("price feed timed out")
        return await super().run(query, context)


class LoopTests(unittest.TestCase):
    def make(self, **kwargs):
        slept = []

        async def fake_sleep(hours):
            slept.append(hours)

        orch = Orchestrator(SyntheticSource(latency=0), sleep=fake_sleep, **kwargs)
        return orch, slept

    def test_error_is_resent_and_recovers(self):
        orch, slept = self.make()
        orch.price = FlakyPriceAgent(orch.price.source, failures=1)
        report = asyncio.run(orch.run("wireless headphones"))
        self.assertEqual(report.attempts["price_availability"], 2)
        self.assertEqual(slept, [RETRY_GAP_HOURS])
        self.assertIn({r.agent: r.status for r in report.agent_results}["price_availability"],
                      (Status.OK, Status.PARTIAL))  # syn-1 has no offer under the cap, so PARTIAL

    def test_only_failed_agent_is_resent(self):
        orch, _ = self.make()
        orch.price = FlakyPriceAgent(orch.price.source, failures=1)
        report = asyncio.run(orch.run("wireless headphones"))
        self.assertEqual(report.attempts["product_research"], 1)
        self.assertEqual(report.attempts["quality_reviews"], 1)

    def test_gives_up_after_max_attempts(self):
        orch, slept = self.make()
        orch.price = FlakyPriceAgent(orch.price.source, failures=99)
        report = asyncio.run(orch.run("wireless headphones"))
        self.assertEqual(report.attempts["price_availability"], MAX_ATTEMPTS)
        self.assertEqual(len(slept), MAX_ATTEMPTS - 1)
        self.assertIn("price_availability: failed after 3 attempts", "\n".join(report.log))

    def test_no_data_is_not_resent(self):
        orch, slept = self.make()
        report = asyncio.run(orch.run("kitchen blender"))
        self.assertEqual(report.attempts["product_research"], 1)
        self.assertEqual(slept, [])

    def test_offers_over_cap_are_logged_and_dropped(self):
        orch, _ = self.make()
        report = asyncio.run(orch.run("wireless headphones"))
        text = "\n".join(report.log)
        self.assertIn("syn-2 at 199 is within the 200 cap", text)
        self.assertIn("dates not defined yet", text)


if __name__ == "__main__":
    unittest.main()
