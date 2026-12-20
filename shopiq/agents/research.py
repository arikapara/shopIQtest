"""Agent 1: Product research. Turns the shopper's description into candidate products.

Scope (from the approved blueprint):
  - Tools: search_products only.
  - Sources: the product source (ShopSavvy once connected; synthetic for now).
  - Never: buy, book, log in, filter by price, invent products, or return more than 10 candidates.
"""

from __future__ import annotations

from typing import Any

from shopiq.agents.base import Agent
from shopiq.models import AgentResult, Status
from shopiq.sources import DataSource

ALLOWED_TOOLS = ("search_products",)
MAX_CANDIDATES = 10


class ToolNotAllowed(PermissionError):
    pass


class SearchOnlyView:
    """Exposes only the tools the research agent is allowed to call.

    Anything else on the source (offers, reviews, purchase, login) raises
    ToolNotAllowed, so the agent cannot reach it even by accident.
    """

    def __init__(self, source: DataSource, trace: list[dict[str, Any]]):
        self._source = source
        self._trace = trace
        self.name = source.name

    async def search_products(self, query: str):
        products = await self._source.search_products(query)
        self._trace.append({
            "step": len(self._trace) + 1,
            "tool": "search_products",
            "args": {"query": query},
            "returned": len(products),
            "ids": [p.id for p in products],
        })
        return products

    def __getattr__(self, attr: str):
        raise ToolNotAllowed(f"research agent may not call '{attr}'")


class ProductResearchAgent(Agent):
    name = "product_research"

    async def run(self, query: str, context: dict[str, Any]) -> AgentResult:
        trace: list[dict[str, Any]] = []
        view = SearchOnlyView(self.source, trace)

        products = await view.search_products(query)
        if not products:
            return self._result(
                Status.NO_DATA,
                notes=[f"no products matched '{query}'"],
                trace=trace,
            )

        capped = products[:MAX_CANDIDATES]
        notes = [f"{len(products)} match(es), {len(capped)} kept"]
        if len(products) > MAX_CANDIDATES:
            notes.append(f"capped at {MAX_CANDIDATES} candidates")

        return self._result(
            Status.OK,
            payload={p.id: p for p in capped},
            notes=notes,
            trace=trace,
        )
