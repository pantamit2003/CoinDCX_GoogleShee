import unittest

import pandas as pd

from btc_market_context import (
    _aggregate_complete,
    _overall,
    _structure,
    format_btc_context,
)


class BTCMarketContextTests(unittest.TestCase):
    def test_aggregate_requires_complete_groups(self):
        times = pd.to_datetime([
            "2026-01-01T00:00:00Z",
            "2026-01-01T02:00:00Z",
            "2026-01-01T06:00:00Z",
        ], utc=True)
        frame = pd.DataFrame({
            "Time": times,
            "Open": [10, 11, 13],
            "High": [12, 14, 15],
            "Low": [9, 10, 12],
            "Close": [11, 13, 14],
            "Volume": [100, 200, 300],
        })
        result = _aggregate_complete(frame, 4)
        self.assertEqual(len(result), 1)
        self.assertEqual(result.iloc[0]["Open"], 10)
        self.assertEqual(result.iloc[0]["Close"], 13)
        self.assertEqual(result.iloc[0]["Volume"], 300)

    def test_structure_identifies_higher_highs_and_lows(self):
        # Distinct confirmed pivots: highs rise and lows rise.
        highs = [5, 6, 7, 10, 8, 7, 9, 10, 11, 12, 10, 9, 11, 10, 9]
        lows = [8, 7, 6, 5, 6, 2, 6, 7, 8, 9, 7, 4, 8, 7, 6]
        frame = pd.DataFrame({"High": highs, "Low": lows})
        self.assertEqual(_structure(frame), "BULLISH (HH + HL)")

    def test_overall_detects_recovery_against_daily_trend(self):
        tf = {
            "1D": {"trend": "BEARISH"},
            "4H": {"trend": "BEARISH"},
            "2H": {"trend": "BULLISH"},
        }
        self.assertEqual(
            _overall(tf),
            "SHORT-TERM RECOVERY IN BEARISH TREND",
        )

    def test_unavailable_context_is_explained_and_non_blocking(self):
        message = format_btc_context({
            "available": False,
            "reason": "test unavailable",
        })
        self.assertIn("UNAVAILABLE", message)
        self.assertIn("V1-V6 setup logic is unchanged", message)


if __name__ == "__main__":
    unittest.main()
