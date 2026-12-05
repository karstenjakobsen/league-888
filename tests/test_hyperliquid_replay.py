from decimal import Decimal
from unittest import TestCase

from league_data.hyperliquid.replay import PositionFill, replay_bouts


def _fill(time_ms: int, tid: str, before: int, after: int) -> PositionFill:
    return PositionFill(
        time_ms, tid, Decimal(before), Decimal(after), Decimal("123.45")
    )


class ReplayTests(TestCase):
    def test_orders_shared_timestamp_and_splits_reversal(self) -> None:
        replay = replay_bouts(
            [
                _fill(1, "90", 2, 1),
                _fill(1, "10", 1, -3),
                _fill(1, "99", 0, 2),
                _fill(2, "3", -3, 0),
            ]
        )
        long, short = replay.bouts

        self.assertEqual(replay.gaps, 0)
        self.assertEqual(long.opened_at_ms, 1)
        self.assertEqual(
            [event.kind for event in long.events], ["open", "partial_close", "close"]
        )
        self.assertEqual([event.kind for event in short.events], ["open", "close"])
        close, open_ = long.events[-1], short.events[0]
        self.assertEqual(
            (close.tid, close.after, open_.tid, open_.before), ("10", 0, "10", 0)
        )
        self.assertTrue(close.reversal and open_.reversal)
        self.assertEqual(open_.price, Decimal("123.45"))

    def test_preserves_unknown_openings_and_reports_discontinuities(self) -> None:
        replay = replay_bouts(
            [_fill(1, "1", 4, 3), _fill(2, "2", 2, 0), _fill(3, "3", 0, -1)]
        )
        earlier, after_gap, active = replay.bouts

        self.assertEqual(replay.gaps, 1)
        self.assertIsNone(earlier.opened_at_ms)
        self.assertEqual(earlier.end, "gap")
        self.assertIsNone(after_gap.opened_at_ms)
        self.assertEqual(after_gap.end, "closed")
        self.assertEqual(active.opened_at_ms, 3)
        self.assertEqual(active.end, "open_at_last_fill")
