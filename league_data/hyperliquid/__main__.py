import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from time import time_ns

from league_api import HyperliquidClient
from league_api.http import APIError

from . import HyperliquidSource, HyperliquidStore, sync_fills
from .source import wallet_address

_DAY_MS = 86_400_000


class _Args(argparse.Namespace):
    database: Path
    days: int
    pages: int
    wallets: list[str]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Import public Hyperliquid mainnet data into SQLite."
    )
    parser.add_argument(
        "--database", type=Path, default=Path(".cache/hyperliquid.sqlite3")
    )
    parser.add_argument(
        "--days", type=int, default=7, help="Initial history window for new wallets"
    )
    parser.add_argument(
        "--pages", type=int, default=2, help="Maximum fill pages per wallet per run"
    )
    parser.add_argument(
        "wallets",
        nargs="*",
        type=wallet_address,
        help="Wallets to sync instead of the saved sample",
    )
    args = parser.parse_args(namespace=_Args())
    end_ms = time_ns() // 1_000_000
    start_ms = end_ms - args.days * _DAY_MS
    if not 0 <= start_ms < end_ms or args.pages < 1:
        parser.error(
            "--days must specify a window after the Unix epoch and --pages must be positive"
        )

    try:
        args.database.parent.mkdir(parents=True, exist_ok=True)
        with (
            HyperliquidClient() as client,
            closing(HyperliquidStore(args.database)) as store,
        ):
            source = HyperliquidSource(client)
            markets = source.markets()
            store.save_markets(markets)
            wallets = (
                args.wallets
                or store.wallets()
                or source.discover_wallets(("BTC", "ETH"), 3)
            )
            print(f"{args.database}: {len(markets)} market entries")
            for wallet in dict.fromkeys(wallets):
                store.save_trader(source.trader(wallet))
                result = sync_fills(
                    source, store, wallet, start_ms, end_ms, max_pages=args.pages
                )
                print(
                    f"{wallet[:10]}…: {result.rows_received} fill rows across {result.pages} pages ({result.status})"
                )
    except (APIError, OSError, sqlite3.Error, ValueError) as exc:
        print(f"Hyperliquid import failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
