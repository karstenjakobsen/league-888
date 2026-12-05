"""Pydantic models for persisted Hyperliquid rows."""

from sqlite3 import Row
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict


class _SQLiteRow(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    @classmethod
    def from_row(cls, row: Row) -> Self:
        return cls.model_validate(dict(row))


class MarketRow(_SQLiteRow):
    kind: Literal["spot", "perp"]
    symbol: str
    base: str
    quote: str | None
    payload_json: str
    observed_at: str


class TraderRow(_SQLiteRow):
    wallet: str
    role: str
    payload_json: str
    observed_at: str


class FillRow(_SQLiteRow):
    wallet: str
    time_ms: int
    coin: str
    tid: str
    transaction_hash: str
    price: str
    size: str
    direction: str
    start_position: str
    payload_json: str
    payload_sha256: str
    observed_at: str


class FillSyncStateRow(_SQLiteRow):
    wallet: str
    next_start_ms: int
    updated_at: str
