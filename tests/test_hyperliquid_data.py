import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import httpx
from pydantic import JsonValue

from league_api import HyperliquidClient
from league_api.http import AuthenticationError
from league_data.hyperliquid import (
    FillRow,
    FillSyncStateRow,
    HyperliquidSource,
    HyperliquidStore,
    MarketRow,
    TraderRow,
    sync_fills,
)
from league_data.hyperliquid.source import Fill, FillPage, Trader, TraderRole

_WALLET = "0x" + "a" * 40


def _fill(time_ms: int, trade_id: int) -> dict[str, JsonValue]:
    return {
        "coin": "BTC",
        "time": time_ms,
        "tid": trade_id,
        "hash": "same-transaction",
        "px": "12.30",
        "sz": "0.01",
        "side": "B",
        "dir": "Open Long",
        "startPosition": "0.0",
        "closedPnl": "0.0",
        "fee": "0.03",
        "feeToken": "USDC",
        "vendorExtra": "preserve me",
    }


class HyperliquidDataTests(TestCase):
    def test_fill_page_rolls_back_if_its_checkpoint_cannot_be_saved(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "test.sqlite3"
            with (
                closing(HyperliquidStore(path)) as store,
                closing(sqlite3.connect(path)) as db,
            ):
                store.save_trader(Trader(_WALLET, TraderRole(role="user")))
                db.execute("""
                    CREATE TRIGGER reject_checkpoint BEFORE INSERT ON fill_sync_state
                    BEGIN SELECT RAISE(ABORT, 'checkpoint rejected'); END
                    """)
                page = FillPage([Fill.model_validate(_fill(10, 1))], 10, True)
                with self.assertRaises(sqlite3.IntegrityError):
                    store.save_fill_page(_WALLET, page)
                self.assertIsNone(store.checkpoint(_WALLET))
                self.assertEqual(
                    db.execute("SELECT count(*) FROM fills").fetchone(), (0,)
                )

    def test_import_resumes_after_failure_and_deduplicates_an_inclusive_page(
        self,
    ) -> None:
        wallet = "0x" + "A" * 40
        starts: list[int] = []
        large_id = 2**64 - 1

        def send(request: httpx.Request) -> httpx.Response:
            payload: dict[str, JsonValue] = json.loads(request.content)
            match payload["type"]:
                case "meta":
                    return httpx.Response(200, json={"universe": [{"name": "BTC"}]})
                case "spotMeta":
                    return httpx.Response(
                        200,
                        json={
                            "tokens": [
                                {"name": "HYPE", "index": 150},
                                {"name": "USDC", "index": 0},
                            ],
                            "universe": [{"name": "@107", "tokens": [150, 0]}],
                        },
                    )
                case "recentTrades":
                    return httpx.Response(
                        200, json=[{"users": [wallet, "0x" + "0" * 40]}]
                    )
                case "userRole":
                    self.assertEqual(payload["user"], _WALLET)
                    return httpx.Response(200, json={"role": "user"})
                case _:
                    pass
            self.assertEqual(payload["type"], "userFillsByTime")
            self.assertIs(payload["aggregateByTime"], False)
            start = payload["startTime"]
            assert isinstance(start, int)
            starts.append(start)
            if start == 10:
                return httpx.Response(
                    200, json=[_fill(10, 1), _fill(10, 2), _fill(11, large_id)]
                )
            if starts == [10, 11]:
                return httpx.Response(401)
            rows = [_fill(11, large_id), _fill(12, 3)] if start == 11 else []
            return httpx.Response(200, json=rows)

        with (
            TemporaryDirectory() as directory,
            HyperliquidClient(transport=httpx.MockTransport(send)) as client,
            patch("league_data.hyperliquid.source._PAGE_LIMIT", 3),
        ):
            path = Path(directory) / "test.sqlite3"
            source = HyperliquidSource(client)
            with closing(HyperliquidStore(path)) as store:
                store.save_markets(source.markets())
                self.assertEqual(source.discover_wallets(("BTC",), 3), [_WALLET])
                store.save_trader(source.trader(wallet))
                with self.assertRaises(AuthenticationError):
                    sync_fills(source, store, wallet, 10, 20, max_pages=2)
            with closing(HyperliquidStore(path)) as store:
                self.assertEqual(store.checkpoint(_WALLET), 11)
                resumed = sync_fills(source, store, wallet, 10, 20, max_pages=2)
                self.assertEqual(resumed.status, "window_end")
                self.assertEqual(store.checkpoint(_WALLET), 20)
                sync_fills(source, store, wallet, 10, 20, max_pages=2)
            with closing(sqlite3.connect(path)) as db:
                self.assertEqual(
                    db.execute("SELECT COUNT(*) FROM fills").fetchone(), (4,)
                )
                db.row_factory = sqlite3.Row
                spot = MarketRow.from_row(
                    db.execute("SELECT * FROM markets WHERE kind = 'spot'").fetchone()
                )
                self.assertEqual(
                    (spot.symbol, spot.base, spot.quote), ("@107", "HYPE", "USDC")
                )
                trader = TraderRow.from_row(
                    db.execute("SELECT * FROM traders").fetchone()
                )
                self.assertEqual((trader.wallet, trader.role), (_WALLET, "user"))
                fill = FillRow.from_row(
                    db.execute(
                        "SELECT * FROM fills WHERE tid = ?", (str(large_id),)
                    ).fetchone()
                )
                self.assertEqual(
                    (fill.tid, fill.price, len(fill.payload_sha256)),
                    (str(large_id), "12.30", 64),
                )
                self.assertEqual(
                    json.loads(fill.payload_json)["vendorExtra"], "preserve me"
                )
                checkpoint = FillSyncStateRow.from_row(
                    db.execute("SELECT * FROM fill_sync_state").fetchone()
                )
                self.assertEqual(
                    (checkpoint.wallet, checkpoint.next_start_ms), (_WALLET, 20)
                )
        self.assertEqual(starts, [10, 11, 11, 20])
