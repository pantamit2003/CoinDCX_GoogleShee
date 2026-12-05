import time
import pandas as pd
import requests

BASE_URL = "https://public.coindcx.com/market_data/candlesticks"


def get_candles_1d(pair="B-BTC_USDT", days=180):
    """Fetch fully closed UTC-aligned CoinDCX futures daily candles."""
    now_seconds = int(time.time())
    from_seconds = now_seconds - (days * 24 * 60 * 60)
    params = {
        "pair": pair,
        "from": from_seconds,
        "to": now_seconds,
        "resolution": "1D",
        "pcode": "f",
    }
    response = requests.get(BASE_URL, params=params, timeout=20)
    if response.status_code != 200:
        raise RuntimeError(
            f"CoinDCX 1D candle API Error {response.status_code}: {response.text[:500]}"
        )
    payload = response.json()
    if payload.get("s") != "ok":
        raise RuntimeError(f"CoinDCX returned unexpected 1D response: {str(payload)[:500]}")
    data = payload.get("data", [])
    if not data:
        return pd.DataFrame(columns=["Time", "Open", "High", "Low", "Close", "Volume"])
    df = pd.DataFrame(data).rename(columns={
        "time": "Time", "open": "Open", "high": "High",
        "low": "Low", "close": "Close", "volume": "Volume",
    })
    required = ["Time", "Open", "High", "Low", "Close", "Volume"]
    missing = [c for c in required if c not in df.columns]
    if missing:
        raise RuntimeError(f"1D candle response missing columns: {missing}")
    df["Time"] = pd.to_datetime(df["Time"], unit="ms", utc=True)
    for column in ["Open", "High", "Low", "Close", "Volume"]:
        df[column] = pd.to_numeric(df[column], errors="coerce")
    df = (df.dropna(subset=required).sort_values("Time")
          .drop_duplicates(subset=["Time"], keep="last").reset_index(drop=True))
    if df.empty:
        return pd.DataFrame(columns=required)
    # Exclude the currently forming daily candle.
    now_utc = pd.Timestamp.now(tz="UTC")
    df = df[df["Time"] + pd.Timedelta(days=1) <= now_utc].copy()
    return df.reset_index(drop=True)


if __name__ == "__main__":
    sample = get_candles_1d()
    print(f"Daily candles fetched: {len(sample)}")
    if not sample.empty:
        print(sample.tail(3).to_string(index=False))
