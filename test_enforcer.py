"""Unit tests for the core logic of Ruthless Risk Enforcer.

These cover the pure, I/O-free :class:`RiskEnforcer` and the JSON persistence
layer (using a temporary file so a real ``data.json`` is never touched).

Run from the project root with::

    python -m unittest discover -s tests
"""

import os
import tempfile
import unittest

from ruthless_risk_enforcer import RiskEnforcer, Trade, TradeStore


def make_trade(date, pnl, result="WIN", pair="BTC/USDT"):
    """Small factory to keep the tests readable."""
    return Trade(date=date, pair=pair, result=result, pnl_percent=pnl)


class RiskEnforcerTests(unittest.TestCase):
    def setUp(self):
        self.enforcer = RiskEnforcer(max_trades=3, target_min=7.0, target_max=10.0)

    def test_empty_month_is_open(self):
        status = self.enforcer.evaluate("2026-06", [])
        self.assertFalse(status.is_locked)
        self.assertEqual(status.trades_used, 0)
        self.assertEqual(status.trades_remaining, 3)
        self.assertEqual(status.cumulative_pnl, 0.0)

    def test_trade_limit_locks_month(self):
        trades = [
            make_trade("2026-06-01", 1.0),
            make_trade("2026-06-05", 1.0),
            make_trade("2026-06-09", 1.0),
        ]
        status = self.enforcer.evaluate("2026-06", trades)
        self.assertTrue(status.trade_limit_reached)
        self.assertTrue(status.is_locked)
        self.assertEqual(status.trades_remaining, 0)

    def test_profit_target_locks_month(self):
        # A single 7.5% trade is enough to hit the lower band and lock.
        status = self.enforcer.evaluate("2026-06", [make_trade("2026-06-01", 7.5)])
        self.assertTrue(status.profit_target_reached)
        self.assertTrue(status.is_locked)
        self.assertFalse(status.trade_limit_reached)

    def test_exactly_at_target_lower_bound_locks(self):
        # 7.0% exactly should count as "reached" (inclusive lower bound).
        status = self.enforcer.evaluate("2026-06", [make_trade("2026-06-01", 7.0)])
        self.assertTrue(status.profit_target_reached)

    def test_below_target_not_locked(self):
        trades = [make_trade("2026-06-01", 3.0), make_trade("2026-06-02", 2.0)]
        status = self.enforcer.evaluate("2026-06", trades)
        self.assertFalse(status.is_locked)
        self.assertEqual(status.cumulative_pnl, 5.0)

    def test_ceiling_exceeded_flag(self):
        status = self.enforcer.evaluate("2026-06", [make_trade("2026-06-01", 12.0)])
        self.assertTrue(status.profit_ceiling_exceeded)
        self.assertTrue(status.profit_target_reached)

    def test_at_ceiling_is_not_exceeded(self):
        # Exactly 10% is the top of the band, not "exceeded".
        status = self.enforcer.evaluate("2026-06", [make_trade("2026-06-01", 10.0)])
        self.assertFalse(status.profit_ceiling_exceeded)
        self.assertTrue(status.profit_target_reached)

    def test_losing_month_locks_only_on_trade_count(self):
        trades = [
            make_trade("2026-06-01", -2.0, result="LOSS"),
            make_trade("2026-06-02", -1.0, result="LOSS"),
            make_trade("2026-06-03", -1.0, result="LOSS"),
        ]
        status = self.enforcer.evaluate("2026-06", trades)
        self.assertTrue(status.trade_limit_reached)
        self.assertFalse(status.profit_target_reached)
        self.assertEqual(status.cumulative_pnl, -4.0)


class TradeStoreTests(unittest.TestCase):
    def setUp(self):
        # Reserve a unique temp path, then delete it so we start with no file.
        fd, self.path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        os.remove(self.path)

    def tearDown(self):
        for p in (self.path, self.path + ".tmp"):
            if os.path.exists(p):
                os.remove(p)

    def test_missing_file_starts_empty(self):
        store = TradeStore(self.path)
        self.assertEqual(store.all_trades(), [])

    def test_save_and_reload_roundtrip(self):
        store = TradeStore(self.path)
        store.add_trade(make_trade("2026-06-01", 3.0))
        store.add_trade(make_trade("2026-07-01", -1.0, result="LOSS"))
        store.save()

        reloaded = TradeStore(self.path)
        self.assertEqual(len(reloaded.all_trades()), 2)
        self.assertEqual(len(reloaded.trades_for_month("2026-06")), 1)
        self.assertEqual(len(reloaded.trades_for_month("2026-07")), 1)

    def test_corrupt_file_is_tolerated(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{ this is not valid json ")
        store = TradeStore(self.path)  # must not raise
        self.assertEqual(store.all_trades(), [])

    def test_malformed_record_is_skipped(self):
        # One good record, one missing required fields -> only the good one loads.
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(
                '{"trades": ['
                '{"date": "2026-06-01", "pair": "ETH/USDT", '
                '"result": "WIN", "pnl_percent": 4.0},'
                '{"pair": "missing-everything-else"}'
                "]}"
            )
        store = TradeStore(self.path)
        self.assertEqual(len(store.all_trades()), 1)


if __name__ == "__main__":
    unittest.main()
