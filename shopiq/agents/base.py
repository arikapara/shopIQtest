"""Base class shared by all ShopIQ agents."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from shopiq.models import AgentResult, Status
from shopiq.sources import DataSource


class Agent(ABC):
    name: str = "agent"

    def __init__(self, source: DataSource):
        self.source = source

    @abstractmethod
    async def run(self, query: str, context: dict[str, Any]) -> AgentResult:
        """Do one job and return what was actually found.

        `context` carries outputs of earlier steps (e.g. candidate products).
        Agents must never fill gaps with guessed values.
        """

    def _result(self, status: Status, **kwargs: Any) -> AgentResult:
        return AgentResult(agent=self.name, status=status, sources=[f"{self.source.name}"], **kwargs)
