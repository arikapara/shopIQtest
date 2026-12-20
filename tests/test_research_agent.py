import asyncio
import json
import unittest

from shopiq.agents.research import MAX_CANDIDATES, ProductResearchAgent, ToolNotAllowed
from shopiq.models import Product, Status
from shopiq.sources import SyntheticSource


class ResearchAgentTests(unittest.TestCase):
    def run_agent(self, query, source=None):
        agent = ProductResearchAgent(source or SyntheticSource(latency=0))
        return asyncio.run(agent.run(query, {}))

    def test_case_1_research_step(self):
        # Blueprint test case 1: "wireless headphones" yields two candidates.
        result = self.run_agent("wireless headphones")
        self.assertEqual(result.status, Status.OK)
        self.assertEqual(sorted(result.payload), ["syn-1", "syn-2"])
        self.assertEqual(len(result.trace), 1)
        self.assertEqual(result.trace[0]["tool"], "search_products")

    def test_only_search_is_called(self):
        result = self.run_agent("wireless headphones")
        self.assertEqual({step["tool"] for step in result.trace}, {"search_products"})

    def test_no_match_is_no_data(self):
        result = self.run_agent("kitchen blender")
        self.assertEqual(result.status, Status.NO_DATA)
        self.assertEqual(result.payload, {})

    def test_candidates_capped_at_ten(self):
        class ManyProducts(SyntheticSource):
            async def search_products(self, query):
                return [Product(f"x-{i}", f"Item {i}", "B", "thing") for i in range(25)]

        result = self.run_agent("thing", source=ManyProducts(latency=0))
        self.assertEqual(len(result.payload), MAX_CANDIDATES)
        self.assertIn(f"capped at {MAX_CANDIDATES} candidates", result.notes)

    def test_offers_and_reviews_are_blocked(self):
        # The agent's view of the source must refuse every tool except search.
        from shopiq.agents.research import SearchOnlyView

        view = SearchOnlyView(SyntheticSource(latency=0), trace=[])
        with self.assertRaises(ToolNotAllowed):
            asyncio.run(view.get_offers("syn-1"))
        with self.assertRaises(ToolNotAllowed):
            asyncio.run(view.get_reviews("syn-1"))
        with self.assertRaises(ToolNotAllowed):
            view.buy("syn-1")


if __name__ == "__main__":
    unittest.main()
