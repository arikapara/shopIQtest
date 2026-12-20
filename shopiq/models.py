"""Shared data types passed between the orchestrator and the agents."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    brand: str
    category: str


@dataclass(frozen=True)
class Offer:
    product_id: str
    merchant: str
    price: float
    currency: str
    in_stock: bool
    shipping_days: int | None  # None = unknown; never guessed


@dataclass(frozen=True)
class Review:
    product_id: str
    rating: float  # 1..5
    text: str
    verified: bool


class Status(str, Enum):
    OK = "ok"
    PARTIAL = "partial"  # some items had data, some did not
    NO_DATA = "no_data"
    ERROR = "error"


@dataclass
class AgentResult:
    agent: str
    status: Status
    # Keyed by product id. Only contains what the agent actually found.
    payload: dict[str, Any] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)  # provenance, e.g. "synthetic:offers"
    notes: list[str] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(default_factory=list)  # every tool call the agent made


@dataclass
class ProductReport:
    product: Product
    price_best: Offer | None
    quality: dict[str, Any] | None
    score: float | None  # None when there is not enough data to score
    missing: list[str]  # which dimensions had no data; never filled in


@dataclass
class ShopReport:
    query: str
    reports: list[ProductReport]
    agent_results: list[AgentResult]
    log: list[str] = field(default_factory=list)  # timestamped steps, checks and re-sends
    attempts: dict[str, int] = field(default_factory=dict)  # attempts used per agent
