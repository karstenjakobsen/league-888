import json
import sqlite3
from collections.abc import Iterable
from hashlib import sha256
from pathlib import Path
from typing import cast

from .source import FillPage, Market, Trader

_SCHEMA = """
CREATE TABLE IF NOT EXISTS markets (
    kind TEXT NOT NULL CHECK (kind IN ('spot', 'perp')),
    symbol TEXT NOT NULL,
    base TEXT NOT NULL,
    quote TEXT,
    payload_json TEXT NOT NULL,
    observed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, symbol)
) STRICT;

CREATE TABLE IF NOT EXISTS traders (
    wallet TEXT PRIMARY KEY,
    role TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    observed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;

CREATE TABLE IF NOT EXISTS fills (
    wallet TEXT NOT NULL REFERENCES traders(wallet),
    time_ms INTEGER NOT NULL,
    coin TEXT NOT NULL,
    tid TEXT NOT NULL,
    transaction_hash TEXT NOT NULL,
    price TEXT NOT NULL,
    size TEXT NOT NULL,
    direction TEXT NOT NULL,
    start_position TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    observed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (wallet, time_ms, coin, tid)
) STRICT;

CREATE TABLE IF NOT EXISTS fill_sync_state (
    wallet TEXT PRIMARY KEY REFERENCES traders(wallet),
    next_start_ms INTEGER NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
) STRICT;
"""


class HyperliquidStore:
    """SQLite storage for Hyperliquid mainnet data."""

    def __init__(self, path: str | Path):
        self._db = sqlite3.connect(path)
        try:
            self._db.execute("PRAGMA foreign_keys = ON")
            self._db.executescript(_SCHEMA)
        except sqlite3.Error:
            self._db.close()
            raise

    def close(self) -> None:
        self._db.close()

    def save_markets(self, markets: Iterable[Market]) -> None:
        with self._db:
            self._db.executemany(
                """INSERT INTO markets (kind, symbol, base, quote, payload_json) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(kind, symbol) DO UPDATE SET
                    base = excluded.base, quote = excluded.quote,
                    payload_json = excluded.payload_json, observed_at = CURRENT_TIMESTAMP""",
                (
                    (m.kind, m.symbol, m.base, m.quote, m.metadata.model_dump_json())
                    for m in markets
                ),
            )

    def save_trader(self, trader: Trader) -> None:
        with self._db:
            self._db.execute(
                """INSERT INTO traders (wallet, role, payload_json) VALUES (?, ?, ?)
                ON CONFLICT(wallet) DO UPDATE SET role = excluded.role,
                    payload_json = excluded.payload_json, observed_at = CURRENT_TIMESTAMP""",
                (trader.wallet, trader.profile.role, trader.profile.model_dump_json()),
            )

    def wallets(self) -> list[str]:
        rows = self._db.execute("SELECT wallet FROM traders ORDER BY wallet").fetchall()
        return [wallet for (wallet,) in cast(list[tuple[str]], rows)]

    def checkpoint(self, wallet: str) -> int | None:
        row = self._db.execute(
            "SELECT next_start_ms FROM fill_sync_state WHERE wallet = ?", (wallet,)
        ).fetchone()
        return cast(int, row[0]) if row is not None else None

    def save_fill_page(self, wallet: str, page: FillPage) -> None:
        rows: list[tuple[str, int, str, str, str, str, str, str, str, str, str]] = []
        for fill in page.fills:
            payload = json.dumps(
                fill.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
            )
            rows.append(
                (
                    wallet,
                    fill.time,
                    fill.coin,
                    str(fill.tid),
                    fill.hash,
                    fill.px,
                    fill.sz,
                    fill.dir,
                    fill.startPosition,
                    payload,
                    sha256(payload.encode()).hexdigest(),
                )
            )
        with self._db:
            self._db.executemany(
                """INSERT INTO fills (wallet, time_ms, coin, tid, transaction_hash, price, size,
                    direction, start_position, payload_json, payload_sha256)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(wallet, time_ms, coin, tid) DO UPDATE SET
                    transaction_hash = excluded.transaction_hash, price = excluded.price,
                    size = excluded.size, direction = excluded.direction,
                    start_position = excluded.start_position, payload_json = excluded.payload_json,
                    payload_sha256 = excluded.payload_sha256, observed_at = CURRENT_TIMESTAMP
                WHERE fills.payload_sha256 <> excluded.payload_sha256""",
                rows,
            )
            self._db.execute(
                """INSERT INTO fill_sync_state (wallet, next_start_ms) VALUES (?, ?)
                ON CONFLICT(wallet) DO UPDATE SET next_start_ms = excluded.next_start_ms,
                    updated_at = CURRENT_TIMESTAMP
                WHERE excluded.next_start_ms > fill_sync_state.next_start_ms""",
                (wallet, page.next_start_ms),
            )
