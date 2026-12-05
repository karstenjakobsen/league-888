from dataclasses import dataclass
from typing import Literal

from .source import HyperliquidSource, wallet_address
from .sqlite import HyperliquidStore


@dataclass(frozen=True)
class FillSyncResult:
    pages: int
    rows_received: int
    next_start_ms: int
    status: Literal["window_end", "page_budget", "cursor_stalled"]


def sync_fills(
    source: HyperliquidSource,
    store: HyperliquidStore,
    wallet: str,
    start_ms: int,
    end_ms: int,
    *,
    max_pages: int,
) -> FillSyncResult:
    """Sync an inclusive fill window for a trader already saved in the store."""
    if max_pages < 1 or not 0 <= start_ms <= end_ms < 2**63:
        raise ValueError(
            "Expected a positive page budget and an ordered millisecond window"
        )
    wallet = wallet_address(wallet)
    checkpoint = store.checkpoint(wallet)
    cursor = start_ms if checkpoint is None else checkpoint
    received = 0
    if cursor > end_ms:
        return FillSyncResult(0, 0, cursor, "window_end")

    for pages in range(1, max_pages + 1):
        page = source.fill_page(wallet, cursor, end_ms)
        store.save_fill_page(wallet, page)
        received += len(page.fills)
        if page.reached_end:
            return FillSyncResult(pages, received, page.next_start_ms, "window_end")
        if page.next_start_ms <= cursor:
            return FillSyncResult(pages, received, cursor, "cursor_stalled")
        cursor = page.next_start_ms

    return FillSyncResult(max_pages, received, cursor, "page_budget")
