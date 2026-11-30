import time
import threading
from datetime import datetime, timezone

import pandas as pd
import requests


BASE_URL = "https://public.coindcx.com/market_data/candlesticks"
_NO_DATA_DEBUG_COUNT = 0
_NO_DATA_DEBUG_LOCK = threading.Lock()


def get_candles_2h(pair="B-BTC_USDT", days=10):
    """
    Fetch CoinDCX futures 1-hour candles and aggregate them into
    complete, UTC-aligned 2-hour candles.

    Returns columns: Time, Open, High, Low, Close, Volume
    """
    now_seconds = int(time.time())
    from_seconds = now_seconds - (days * 24 * 60 * 60)

    params = {
        "pair": pair,
        "from": from_seconds,
        "to": now_seconds,
        "resolution": "60",
        "pcode": "f",
    }

    response = requests.get(BASE_URL, params=params, timeout=20)
    if response.status_code != 200:
        raise RuntimeError(
            f"CoinDCX 1h candle API Error {response.status_code}: "
            f"{response.text[:500]}"
        )

    payload = response.json()

    # CoinDCX uses s=no_data for valid requests/pairs with no candles
    # in the requested interval. Treat this as an empty result, not an
    # API failure; the scanner will safely skip that pair.
    if payload.get("s") == "no_data":
        global _NO_DATA_DEBUG_COUNT
        with _NO_DATA_DEBUG_LOCK:
            if _NO_DATA_DEBUG_COUNT < 5:
                _NO_DATA_DEBUG_COUNT += 1
                print(
                    f"[candles_2h] CoinDCX no_data diagnostic "
                    f"pair={pair} params={params} payload={payload}"
                )
        return pd.DataFrame(
            columns=["Time", "Open", "High", "Low", "Close", "Volume"]
        )

    if payload.get("s") != "ok":
        raise RuntimeError(
            f"CoinDCX returned unexpected candle response: "
            f"{str(payload)[:500]}"
        )

    data = payload.get("data", [])
    if not data:
        return pd.DataFrame(
            columns=["Time", "Open", "High", "Low", "Close", "Volume"]
        )

    df = pd.DataFrame(data).rename(
        columns={
            "time": "Time",
            "open": "Open",
            "high": "High",
            "low": "Low",
            "close": "Close",
            "volume": "Volume",
        }
    )

    required = ["Time", "Open", "High", "Low", "Close", "Volume"]
    missing = [column for column in required if column not in df.columns]
    if missing:
        raise RuntimeError(f"Candle response missing columns: {missing}")

    # CoinDCX returns candle open time in milliseconds.
    df["Time"] = pd.to_datetime(df["Time"], unit="ms", utc=True)
    for column in ["Open", "High", "Low", "Close", "Volume"]:
        df[column] = pd.to_numeric(df[column], errors="coerce")

    df = (
        df.dropna(subset=required)
        .sort_values("Time")
        .drop_duplicates(subset=["Time"], keep="last")
        .reset_index(drop=True)
    )

    if df.empty:
        return pd.DataFrame(columns=required)

    # Remove a currently forming hourly candle.
    now_utc = pd.Timestamp.now(tz="UTC")
    last_hour_open = df["Time"].iloc[-1]
    if last_hour_open + pd.Timedelta(hours=1) > now_utc:
        df = df.iloc[:-1].copy()

    if df.empty:
        return pd.DataFrame(columns=required)

    # Align groups to UTC 00:00, 02:00, 04:00, etc.
    df["_group"] = df["Time"].dt.floor("2h")

    rows = []
    for group_time, group in df.groupby("_group", sort=True):
        group = group.sort_values("Time")

        # Keep only complete pairs of hourly candles exactly at
