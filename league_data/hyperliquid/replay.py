"""Read-only BTC bout replay from the Hyperliquid fill warehouse."""

import argparse
import json
import sqlite3
from collections import Counter
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import groupby
from pathlib import Path
from typing import Literal, cast

from pydantic import BaseModel, Field

_ZERO = Decimal(0)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
type EventKind = Literal["open", "increase", "partial_close", "close"]


@dataclass(frozen=True)
class PositionFill:
    time_ms: int
    tid: str
    before: Decimal
    after: Decimal
    price: Decimal


class BoutEvent(BaseModel):
    kind: EventKind
    time_ms: int
    tid: str
    before: Decimal
    after: Decimal
    price: Decimal
    reversal: bool = False


class Bout(BaseModel):
    direction: Literal["long", "short"]
    opened_at_ms: int | None
    end: Literal["open_at_last_fill", "closed", "gap"] = "open_at_last_fill"
    events: list[BoutEvent] = Field(default_factory=list)


class BoutReplay(BaseModel):
    fill_count: int = 0
    gaps: int = 0
    unordered_fills: int = 0
    bouts: list[Bout] = Field(default_factory=list)


class WalletCoverage(BaseModel):
    wallet: str
    role: str
    fill_count: int
    first_fill_at: datetime | None
    last_fill_at: datetime | None


class InstrumentCoverage(BaseModel):
    symbol: str
    fill_count: int


class ReplayReport(BaseModel):
    coin: str = "BTC"
    wallet_coverage: list[WalletCoverage]
    unresolved_instruments: list[InstrumentCoverage]
    replays: dict[str, BoutReplay]


def _order_batch(
    fills: list[PositionFill], expected: Decimal | None
) -> list[PositionFill] | None:
    if len(fills) == 1:
        return fills
    by_start = {fill.before: fill for fill in fills}
    if len(by_start) != len(fills):
        # shortcut: flag branching batches until the warehouse captures source order.
        return None
    balance = Counter(fill.before for fill in fills)
    balance.subtract(fill.after for fill in fills)
    starts = [position for position, count in balance.items() if count > 0]
    if len(starts) == 1:
        position = starts[0]
    elif not starts and expected is not None:
        position = expected
    else:
        return None
    ordered: list[PositionFill] = []
    while (fill := by_start.pop(position, None)) is not None:
        ordered.append(fill)
        position = fill.after
    return ordered if not by_start else None


def replay_bouts(fills: Iterable[PositionFill]) -> BoutReplay:
    """Reconstruct one wallet's exposure in one perpetual instrument."""
    report = BoutReplay()
    active: Bout | None = None
    expected: Decimal | None = None
    for _, group in groupby(
        sorted(fills, key=lambda fill: fill.time_ms), key=lambda fill: fill.time_ms
    ):
        batch = list(group)
        report.fill_count += len(batch)
        ordered = _order_batch(batch, expected)
        if ordered is None or (expected is not None and ordered[0].before != expected):
            report.gaps += 1
            if active is not None:
                active.end = "gap"
            active = None
        if ordered is None:
            report.unordered_fills += len(batch)
            expected = None
            continue

        for fill in ordered:
            before, after = fill.before, fill.after
            reversal = (before < 0 < after) or (after < 0 < before)
            if before and active is None:
                active = Bout(
                    direction="long" if before > 0 else "short", opened_at_ms=None
                )
                report.bouts.append(active)
            if active is not None and (not after or reversal):
                active.events.append(
                    BoutEvent(
                        kind="close",
                        time_ms=fill.time_ms,
                        tid=fill.tid,
                        before=before,
                        after=_ZERO,
                        price=fill.price,
                        reversal=reversal,
                    )
                )
                active.end = "closed"
                active = None
            if after and (not before or reversal):
                active = Bout(
                    direction="long" if after > 0 else "short",
                    opened_at_ms=fill.time_ms,
                )
                active.events.append(
                    BoutEvent(
                        kind="open",
                        time_ms=fill.time_ms,
                        tid=fill.tid,
                        before=_ZERO,
                        after=after,
                        price=fill.price,
                        reversal=reversal,
                    )
                )
                report.bouts.append(active)
            elif active is not None:
                kind: EventKind = (
                    "increase" if abs(after) > abs(before) else "partial_close"
                )
                active.events.append(
                    BoutEvent(
                        kind=kind,
                        time_ms=fill.time_ms,
                        tid=fill.tid,
                        before=before,
                        after=after,
                        price=fill.price,
                    )
                )
            expected = after

    return report


def _utc(milliseconds: int | None) -> datetime | None:
    return (
        _EPOCH + timedelta(milliseconds=milliseconds)
        if milliseconds is not None
        else None
    )


def load_report(path: Path) -> ReplayReport:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        coverage = cast(
            list[tuple[str, str, int, int | None, int | None]],
            db.execute("""
            SELECT t.wallet, t.role, COUNT(f.tid), MIN(f.time_ms), MAX(f.time_ms)
            FROM traders t LEFT JOIN fills f USING (wallet) GROUP BY t.wallet ORDER BY t.wallet
            """).fetchall(),
        )
        unresolved = cast(
            list[tuple[str, int]],
            db.execute("""
            SELECT coin, COUNT(*) FROM fills f
            WHERE NOT EXISTS (SELECT 1 FROM markets m WHERE m.symbol = f.coin)
            GROUP BY coin ORDER BY COUNT(*) DESC, coin
            """).fetchall(),
        )
        rows = cast(
            list[tuple[str, int, str, str, str, str, str]],
            db.execute("""
            SELECT wallet, time_ms, tid, start_position, size, price, json_extract(payload_json, '$.side')
            FROM fills WHERE coin = 'BTC' ORDER BY wallet, time_ms
            """).fetchall(),
        )

    replays: dict[str, BoutReplay] = {}
    for wallet, group in groupby(rows, key=lambda row: row[0]):
        fills: list[PositionFill] = []
        for _, time_ms, tid, position, size, price, side in group:
            before, amount, fill_price = (
                Decimal(position),
                Decimal(size),
                Decimal(price),
            )
            if (
                side not in {"A", "B"}
                or not before.is_finite()
                or not amount.is_finite()
                or amount <= 0
                or not fill_price.is_finite()
                or fill_price <= 0
            ):
                raise ValueError(f"Invalid BTC position delta for fill {tid}")
            after = before + amount if side == "B" else before - amount
            fills.append(PositionFill(time_ms, tid, before, after, fill_price))
        replays[wallet] = replay_bouts(fills)
    return ReplayReport(
        wallet_coverage=[
            WalletCoverage(
                wallet=wallet,
                role=role,
                fill_count=count,
                first_fill_at=_utc(first),
                last_fill_at=_utc(last),
            )
            for wallet, role, count, first, last in coverage
        ],
        unresolved_instruments=[
            InstrumentCoverage(symbol=coin, fill_count=count)
            for coin, count in unresolved
        ],
        replays=replays,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Report Hyperliquid coverage and replay BTC bouts as JSON."
    )
    parser.add_argument(
        "--database", type=Path, default=Path(".cache/hyperliquid.sqlite3")
    )
    database = cast(Path, parser.parse_args().database)
    print(json.dumps(load_report(database).model_dump(mode="json"), indent=2))


if __name__ == "__main__":
    main()
