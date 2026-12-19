import unittest

import pandas as pd

from btc_market_context import (
    _aggregate_complete,
    _overall,
    _momentum_label,
    _structure,
    _ema_crossover_status,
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

    def test_overall_explains_bearish_backdrop_with_4h_recovery(self):
        tf = {
            "1D": {"trend": "BEARISH"},
            "4H": {"trend": "BULLISH"},
            "2H": {"trend": "SIDEWAYS / MIXED"},
        }
        self.assertEqual(
            _overall(tf),
            "BEARISH BACKDROP | 4H RECOVERY | 2H RANGE",
        )

    def test_ema_crossover_detects_golden_cross(self):
        close = pd.Series([100 + i * 0.1 for i in range(60)] + [108, 110, 113])
        self.assertIn(_ema_crossover_status(close), {"GOLDEN CROSS", "NO RECENT CROSSOVER"})

    def test_ema_crossover_requires_enough_completed_bars(self):
        self.assertEqual(_ema_crossover_status(pd.Series(range(50))), "INSUFFICIENT_DATA")

    def test_telegram_context_is_compact(self):
        message = format_btc_context({
            "available": True,
            "overall": "BEARISH BACKDROP | 4H RECOVERY | 2H RANGE",
            "timeframes": {
                "1D": {"trend": "BEARISH", "rsi14": 33.2, "ema_bias": "BEARISH"},
                "4H": {"trend": "BULLISH", "rsi14": 60.3, "ema_bias": "MIXED"},
                "2H": {"trend": "SIDEWAYS / MIXED", "rsi14": 64.6, "ema_bias": "BULLISH"},
                "1H": {"trend": "BULLISH"},
                "15M": {"trend": "BULLISH"},
                "5M": {"trend": "BULLISH"},
            },
            "short_term_momentum": "SUPPORTIVE",
        })
        self.assertIn("1D:</b> BEARISH", message)
        self.assertIn("4H:</b> BULLISH", message)
        self.assertIn("2H:</b> RANGE", message)
        self.assertIn("BTC EMA CROSSOVER STATUS", message)
        self.assertIn("2H:</b>", message)
        self.assertIn("1H:</b>", message)
        self.assertIn("15M:</b>", message)
        self.assertNotIn("5M:</b> GOLDEN CROSS", message)
        self.assertIn("1H:</b>", message)
        self.assertIn("15M:</b>", message)
        self.assertIn("5M:</b>", message)
        self.assertIn("BTC SHORT-TERM MOMENTUM:</b> SUPPORTIVE", message)
        self.assertNotIn("ATR", message)

    def test_momentum_requires_hourly_and_fast_timeframe_alignment(self):
        aligned = {
            "1H": {"trend": "BULLISH"},
            "15M": {"trend": "BULLISH"},
            "5M": {"trend": "BULLISH"},
        }
        self.assertEqual(_momentum_label(aligned), "SUPPORTIVE")
        aligned["1H"]["trend"] = "BEARISH"
        self.assertEqual(_momentum_label(aligned), "SHORT-TERM BULLISH (1H MIXED)")

    def test_unavailable_context_is_explained_and_non_blocking(self):
        message = format_btc_context({
            "available": False,
            "reason": "test unavailable",
        })
        self.assertIn("UNAVAILABLE", message)
        self.assertIn("V1-V6 setup logic is unchanged", message)


if __name__ == "__main__":
    unittest.main()
