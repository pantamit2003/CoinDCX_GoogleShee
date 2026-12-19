"""Read-only BTC market context for the 2H V1-V6 setup scanner.

This module is informational only: it does not qualify, reject, or alter
any V1-V6 setup. All analysis uses completed UTC-aligned candles.
"""

from __future__ import annotations

import math
import time
from typing import Any

import pandas as pd
import requests

from data.candles_2h import get_candles_2h


BTC_PAIR = "B-BTC_USDT"
BTC_HISTORY_DAYS = 120
BTC_INTRADAY_HISTORY_DAYS = {"1H": 30, "15M": 7, "5M": 3}
CANDLE_URL = "https://public.coindcx.com/market_data/candlesticks"
PIVOT_LEFT = 3
PIVOT_RIGHT = 3


def _empty_context(reason: str) -> dict[str, Any]:
    return {
        "available": False,
        "reason": reason,
        "timeframes": {},
        "overall": "UNAVAILABLE",
        "as_of": None,
    }



def _fetch_btc_intraday(label: str) -> pd.DataFrame:
    """Fetch completed BTC candles for 1H/15M/5M context only."""
    resolution = {"1H": "60", "15M": "15", "5M": "5"}[label]
    days = BTC_INTRADAY_HISTORY_DAYS[label]
    now_seconds = int(time.time())
    params = {
        "pair": BTC_PAIR,
        "from": now_seconds - days * 24 * 60 * 60,
        "to": now_seconds,
        "resolution": resolution,
        "pcode": "f",
    }
    response = requests.get(CANDLE_URL, params=params, timeout=20)
    if response.status_code != 200:
        raise RuntimeError(f"CoinDCX {label} candle API Error {response.status_code}: {response.text[:300]}")
    payload = response.json()
    if payload.get("s") != "ok":
        raise RuntimeError(f"CoinDCX {label} unexpected response: {str(payload)[:300]}")
    data = payload.get("data", [])
    columns = ["Time", "Open", "High", "Low", "Close", "Volume"]
    if not data:
        return pd.DataFrame(columns=columns)
    df = pd.DataFrame(data).rename(columns={
        "time": "Time", "open": "Open", "high": "High",
        "low": "Low", "close": "Close", "volume": "Volume",
    })
    if any(col not in df.columns for col in columns):
        raise RuntimeError(f"CoinDCX {label} response missing candle fields")
    df = df[columns].copy()
    df["Time"] = pd.to_datetime(df["Time"], unit="ms", utc=True, errors="coerce")
    for col in columns[1:]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=columns).sort_values("Time").drop_duplicates("Time", keep="last").reset_index(drop=True)
    interval = {"1H": 60, "15M": 15, "5M": 5}[label]
    now = pd.Timestamp.now(tz="UTC")
    df = df[df["Time"] + pd.Timedelta(minutes=interval) <= now]
    return df.reset_index(drop=True)


def _normalise_2h(df: pd.DataFrame) -> pd.DataFrame:
    required = ["Time", "Open", "High", "Low", "Close", "Volume"]
    if df is None or df.empty or any(c not in df.columns for c in required):
        return pd.DataFrame(columns=required)

    out = df[required].copy()
    out["Time"] = pd.to_datetime(out["Time"], utc=True, errors="coerce")
    for col in required[1:]:
        out[col] = pd.to_numeric(out[col], errors="coerce")
    out = out.dropna(subset=required).sort_values("Time")
    out = out.drop_duplicates("Time", keep="last").reset_index(drop=True)

    # Defensive guard: never analyse a still-forming 2H candle.
    now = pd.Timestamp.now(tz="UTC")
    out = out[out["Time"] + pd.Timedelta(hours=2) <= now].copy()
    return out.reset_index(drop=True)


def _aggregate_complete(df: pd.DataFrame, hours: int) -> pd.DataFrame:
    """Aggregate complete, UTC-aligned 2H candles into 4H or 1D bars."""
    if df.empty or hours % 2:
        return pd.DataFrame(columns=["Time", "Open", "High", "Low", "Close", "Volume"])

    bars_per_group = hours // 2
    work = df.copy()
    work["_group"] = work["Time"].dt.floor(f"{hours}h")
    rows = []

    for group_time, group in work.groupby("_group", sort=True):
        group = group.sort_values("Time")
        expected = [
            group_time + pd.Timedelta(hours=2 * i)
            for i in range(bars_per_group)
        ]
        if list(group["Time"]) != expected:
            continue
        rows.append({
            "Time": group_time,
            "Open": float(group.iloc[0]["Open"]),
            "High": float(group["High"].max()),
            "Low": float(group["Low"].min()),
            "Close": float(group.iloc[-1]["Close"]),
            "Volume": float(group["Volume"].sum()),
        })

    return pd.DataFrame(rows, columns=["Time", "Open", "High", "Low", "Close", "Volume"])


def _rsi(close: pd.Series, period: int = 14) -> float | None:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    loss = -delta.clip(upper=0).ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    if gain.empty or pd.isna(gain.iloc[-1]) or pd.isna(loss.iloc[-1]):
        return None
    if loss.iloc[-1] == 0:
        return 100.0 if gain.iloc[-1] > 0 else 50.0
    rs = gain.iloc[-1] / loss.iloc[-1]
    return round(float(100 - (100 / (1 + rs))), 1)


def _atr_pct(df: pd.DataFrame, period: int = 14) -> float | None:
    prev_close = df["Close"].shift(1)
    tr = pd.concat([
        df["High"] - df["Low"],
        (df["High"] - prev_close).abs(),
        (df["Low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    if atr.empty or pd.isna(atr.iloc[-1]) or not df["Close"].iloc[-1]:
        return None
    return round(float(atr.iloc[-1] / df["Close"].iloc[-1] * 100), 3)


def _confirmed_pivots(values: pd.Series, left: int, right: int, is_high: bool) -> list[tuple[int, float]]:
    found = []
    arr = values.tolist()
    for i in range(left, len(arr) - right):
        window = arr[i - left:i + right + 1]
        current = arr[i]
        if is_high and current == max(window) and window.count(current) == 1:
            found.append((i, float(current)))
        elif not is_high and current == min(window) and window.count(current) == 1:
            found.append((i, float(current)))
    return found


def _structure(df: pd.DataFrame) -> str:
    if len(df) < PIVOT_LEFT + PIVOT_RIGHT + 8:
        return "INSUFFICIENT_DATA"
    highs = _confirmed_pivots(df["High"], PIVOT_LEFT, PIVOT_RIGHT, True)
    lows = _confirmed_pivots(df["Low"], PIVOT_LEFT, PIVOT_RIGHT, False)
    if len(highs) < 2 or len(lows) < 2:
        return "INSUFFICIENT_SWINGS"

    prev_high, last_high = highs[-2][1], highs[-1][1]
    prev_low, last_low = lows[-2][1], lows[-1][1]
    if last_high > prev_high and last_low > prev_low:
        return "BULLISH (HH + HL)"
    if last_high < prev_high and last_low < prev_low:
        return "BEARISH (LH + LL)"
    return "MIXED / RANGE"


def _ema_crossover_status(close: pd.Series) -> str:
    """Return crossover on the latest completed candle, not just alignment."""
    if len(close) < 51:
        return "INSUFFICIENT_DATA"
    ema20 = close.ewm(span=20, adjust=False, min_periods=20).mean()
    ema50 = close.ewm(span=50, adjust=False, min_periods=50).mean()
    previous_20, current_20 = ema20.iloc[-2], ema20.iloc[-1]
    previous_50, current_50 = ema50.iloc[-2], ema50.iloc[-1]
    if pd.isna(previous_20) or pd.isna(previous_50) or pd.isna(current_20) or pd.isna(current_50):
        return "INSUFFICIENT_DATA"
    if previous_20 <= previous_50 and current_20 > current_50:
        return "GOLDEN CROSS"
    if previous_20 >= previous_50 and current_20 < current_50:
        return "DEATH CROSS"
    return "NO RECENT CROSSOVER"


def _analyse_timeframe(df: pd.DataFrame, label: str) -> dict[str, Any]:
    if df is None or len(df) < 25:
        return {"trend": "INSUFFICIENT_DATA", "structure": "INSUFFICIENT_DATA"}

    close = df["Close"]
    ema20 = close.ewm(span=20, adjust=False, min_periods=20).mean().iloc[-1]
    ema50 = close.ewm(span=50, adjust=False, min_periods=50).mean().iloc[-1] if len(df) >= 50 else None
    ema200 = close.ewm(span=200, adjust=False, min_periods=200).mean().iloc[-1] if len(df) >= 200 else None
    last_close = float(close.iloc[-1])
    rsi = _rsi(close)
    structure = _structure(df)

    # Keep the exact confirmed pivots used by the structure classifier
    # available for 1H diagnostics. These values are informational only.
    swing_highs = _confirmed_pivots(
        df["High"], PIVOT_LEFT, PIVOT_RIGHT, True
    )
    swing_lows = _confirmed_pivots(
        df["Low"], PIVOT_LEFT, PIVOT_RIGHT, False
    )
    previous_swing_high = swing_highs[-2][1] if len(swing_highs) >= 2 else None
    latest_swing_high = swing_highs[-1][1] if swing_highs else None
    previous_swing_low = swing_lows[-2][1] if len(swing_lows) >= 2 else None
    latest_swing_low = swing_lows[-1][1] if swing_lows else None

    if structure.startswith("BULLISH"):
        trend = "BULLISH"
    elif structure.startswith("BEARISH"):
        trend = "BEARISH"
    elif structure.startswith("MIXED"):
        trend = "SIDEWAYS / MIXED"
    else:
        trend = "INSUFFICIENT_DATA"

    ema_bias = "N/A"
    if ema50 is not None:
        ema_bias = "BULLISH" if last_close > ema20 and ema20 > ema50 else (
            "BEARISH" if last_close < ema20 and ema20 < ema50 else "MIXED"
        )

    vol_avg = df["Volume"].rolling(20, min_periods=20).mean().iloc[-1]
    rvol = (
        round(float(df["Volume"].iloc[-1] / vol_avg), 2)
        if pd.notna(vol_avg) and vol_avg > 0 else None
    )

    return {
        "trend": trend,
        "structure": structure,
        "ema_bias": ema_bias,
        "rsi14": rsi,
        "rvol20": rvol,
        "atr14_pct": _atr_pct(df),
        "close": round(last_close, 8),
        "candle_time": df["Time"].iloc[-1].isoformat(),
        "bars": int(len(df)),
        "ema200_available": ema200 is not None,
        "previous_swing_high": previous_swing_high,
        "latest_swing_high": latest_swing_high,
        "previous_swing_low": previous_swing_low,
        "latest_swing_low": latest_swing_low,
        "ema20": round(float(ema20), 8) if pd.notna(ema20) else None,
        "ema50": round(float(ema50), 8) if ema50 is not None and pd.notna(ema50) else None,
        "ema_crossover": _ema_crossover_status(close),
    }


def _overall(tf: dict[str, dict[str, Any]]) -> str:
    daily = tf.get("1D", {}).get("trend")
    four = tf.get("4H", {}).get("trend")
    two = tf.get("2H", {}).get("trend")

    valid = {"BULLISH", "BEARISH", "SIDEWAYS / MIXED"}
    if any(x not in valid for x in (daily, four, two)):
        return "INSUFFICIENT DATA"

    if daily == four == two == "BULLISH":
        return "STRONG BULLISH ALIGNMENT"
    if daily == four == two == "BEARISH":
        return "STRONG BEARISH ALIGNMENT"

    if daily == "BEARISH" and four == "BEARISH" and two == "BULLISH":
        return "SHORT-TERM RECOVERY IN BEARISH TREND"

    if daily == "BEARISH" and four == "BULLISH":
        if two == "SIDEWAYS / MIXED":
            return "BEARISH BACKDROP | 4H RECOVERY | 2H RANGE"
        if two == "BULLISH":
            return "BEARISH BACKDROP | 4H/2H RECOVERY"
        return "BEARISH BACKDROP | 4H RECOVERY FADING"

    if daily == "BULLISH" and four == "BEARISH":
        if two == "SIDEWAYS / MIXED":
            return "BULLISH BACKDROP | 4H PULLBACK | 2H RANGE"
        if two == "BEARISH":
            return "BULLISH BACKDROP | 4H/2H PULLBACK"
        return "BULLISH BACKDROP | 4H PULLBACK FADING"

    if "SIDEWAYS / MIXED" in (daily, four, two):
        return "MIXED / RANGE CONDITIONS"
    return "TIMEFRAME CONFLICT"


def _momentum_label(timeframes: dict[str, dict[str, Any]]) -> str:
    fast = [timeframes.get("15M", {}).get("trend"), timeframes.get("5M", {}).get("trend")]
    hour = timeframes.get("1H", {}).get("trend")
    if fast == ["BULLISH", "BULLISH"] and hour == "BULLISH":
        return "SUPPORTIVE"
    if fast == ["BEARISH", "BEARISH"] and hour == "BEARISH":
        return "HEADWIND"
    if fast == ["BULLISH", "BULLISH"]:
        return "SHORT-TERM BULLISH (1H MIXED)"
    if fast == ["BEARISH", "BEARISH"]:
        return "SHORT-TERM BEARISH (1H MIXED)"
    return "MIXED / CONFLICTING"


def get_btc_market_context(days: int = BTC_HISTORY_DAYS) -> dict[str, Any]:
    """Fetch BTC multi-timeframe context; informational only for V1-V6."""
    try:
        raw = get_candles_2h(pair=BTC_PAIR, days=days)
        two_h = _normalise_2h(raw)
        if len(two_h) < 40:
            return _empty_context(f"Only {len(two_h)} completed BTC 2H candles available; need at least 40.")
        four_h = _aggregate_complete(two_h, 4)
        one_d = _aggregate_complete(two_h, 24)
        timeframes = {
            "1D": _analyse_timeframe(one_d, "1D"),
            "4H": _analyse_timeframe(four_h, "4H"),
            "2H": _analyse_timeframe(two_h, "2H"),
        }
        for label in ("1H", "15M", "5M"):
            timeframes[label] = _analyse_timeframe(_fetch_btc_intraday(label), label)

        # 1H diagnostic log: explains why the displayed structure is
        # BULLISH, BEARISH, or RANGE. Never used to alter V1-V6 signals.
        one_h = timeframes["1H"]
        print("\n========== BTC 1H STRUCTURE DEBUG ==========")
        print(f"Previous Swing High: {one_h.get('previous_swing_high')}")
        print(f"Latest Swing High:   {one_h.get('latest_swing_high')}")
        print(f"Previous Swing Low:  {one_h.get('previous_swing_low')}")
        print(f"Latest Swing Low:    {one_h.get('latest_swing_low')}")
        print(f"EMA 20:              {one_h.get('ema20')}")
        print(f"EMA 50:              {one_h.get('ema50')}")
        print(f"RSI 14:              {one_h.get('rsi14')}")
        print(f"Structure:           {one_h.get('structure')}")
        print(f"EMA Bias:            {one_h.get('ema_bias')}")
        print(f"Final Trend:         {one_h.get('trend')}")
        print("===========================================\n")

        return {
            "available": True,
            "reason": None,
            "pair": BTC_PAIR,
            "overall": _overall(timeframes),
            "timeframes": timeframes,
            "short_term_momentum": _momentum_label(timeframes),
            "as_of": two_h["Time"].iloc[-1].isoformat(),
        }
    except Exception as exc:
        return _empty_context(f"{type(exc).__name__}: {exc}")


def format_btc_context(context: dict[str, Any] | None) -> str:
    """Readable multi-timeframe BTC context for Telegram."""
    import html

    if not context or not context.get("available"):
        reason = context.get("reason", "BTC context unavailable") if context else "BTC context unavailable"
        return (
            "\n\n━━━━━━━━━━━━━━━━━━\n"
            "₿ <b>BTC MARKET CONTEXT</b>\n"
            "⚪ <b>Status:</b> DATA UNAVAILABLE\n"
            f"<i>{html.escape(str(reason))}</i>\n"
            "<i>Informational only — V1-V6 setup logic is unchanged.</i>\n"
            "━━━━━━━━━━━━━━━━━━"
        )

    tf = context.get("timeframes", {})
    icons = {
        "BULLISH": "🟢",
        "BEARISH": "🔴",
        "SIDEWAYS / MIXED": "🟡",
        "INSUFFICIENT_DATA": "⚪",
        "INSUFFICIENT_SWINGS": "⚪",
    }

    def _trend_label(value: Any) -> str:
        value = str(value or "N/A")
        return "RANGE" if value == "SIDEWAYS / MIXED" else value

    def _structure_label(value: Any) -> str:
        value = str(value or "N/A")
        return value.replace("BULLISH (", "").replace("BEARISH (", "").replace(")", "")

    def _number(value: Any, digits: int = 1) -> str:
        if value is None:
            return "N/A"
        try:
            return f"{float(value):.{digits}f}"
        except (TypeError, ValueError):
            return "N/A"

    lines = [
        "\n\n━━━━━━━━━━━━━━━━━━",
        "₿ <b>BTC MARKET CONTEXT</b>",
    ]

    for label in ("1D", "4H", "2H", "1H", "15M", "5M"):
        data = tf.get(label, {})
        trend = str(data.get("trend", "N/A"))
        ema = str(data.get("ema_bias", "N/A"))
        structure = _structure_label(data.get("structure"))
        rsi = _number(data.get("rsi14"))
        icon = icons.get(trend, "⚪")

        lines.append(
            f"{icon} <b>{label}:</b> {html.escape(_trend_label(trend))}"
            f" | EMA {html.escape(ema)}"
        )
        lines.append(
            f"   └ Structure: {html.escape(structure)}"
            f" | RSI: {rsi}"
        )

    lines.extend([
        "",
        "━━━━━━━━━━━━━━━━━━",
        "📊 <b>BTC EMA CROSSOVER STATUS</b>",
    ])
    for label in ("2H", "1H", "15M"):
        data = tf.get(label, {})
        status = str(data.get("ema_crossover", "INSUFFICIENT_DATA"))
        cross_icon = "🟢" if status == "GOLDEN CROSS" else ("🔴" if status == "DEATH CROSS" else "⚪")
        lines.append(f"{cross_icon} <b>{label}:</b> {html.escape(status)}")

    lines.extend([
        "",
        f"📊 <b>BTC OVERALL:</b> {html.escape(str(context.get('overall', 'N/A')))}",
        "",
        f"⚡ <b>SHORT-TERM MOMENTUM:</b> {html.escape(str(context.get('short_term_momentum', 'N/A')))}",
        "",
        "⚠️ <i>BTC context is informational only. It does not filter or change V1-V6 signals.</i>",
        "━━━━━━━━━━━━━━━━━━",
    ])
    return "\n".join(lines)
