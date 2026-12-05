import time

import pandas as pd
import requests


BASE_URL = "https://public.coindcx.com/market_data/candlesticks"
SOURCE_RESOLUTION = "60"
FETCH_CHUNK_DAYS = 30


def get_candles_1d(pair="B-BTC_USDT", days=180):
    """
    Fetch CoinDCX futures 1-hour candles and aggregate them into
    complete, UTC-aligned daily candles.

    The API is queried in 30-day chunks so the hourly history needed
    for daily aggregation and the tracker's 96-day lookback is not
    silently truncated by a single large request.

    Returns columns: Time, Open, High, Low, Close, Volume
    """
    required = ["Time", "Open", "High", "Low", "Close", "Volume"]
    now_seconds = int(time.time())
    from_seconds = now_seconds - (int(days) * 24 * 60 * 60)
    chunk_seconds = FETCH_CHUNK_DAYS * 24 * 60 * 60

    frames = []
    cursor = from_seconds

    while cursor < now_seconds:
        chunk_end = min(cursor + chunk_seconds, now_seconds)
        params = {
            "pair": pair,
            "from": cursor,
            "to": chunk_end,
            "resolution": SOURCE_RESOLUTION,
            "pcode": "f",
        }

        response = requests.get(BASE_URL, params=params, timeout=20)
        if response.status_code != 200:
            raise RuntimeError(
                f"CoinDCX 1H candle API Error {response.status_code}: "
                f"{response.text[:500]}"
            )

        payload = response.json()
        if payload.get("s") != "ok":
            raise RuntimeError(
                f"CoinDCX returned unexpected 1H candle response: "
                f"{str(payload)[:500]}"
            )

        data = payload.get("data", [])
        if data:
            chunk_df = pd.DataFrame(data).rename(
                columns={
                    "time": "Time",
                    "open": "Open",
                    "high": "High",
                    "low": "Low",
                    "close": "Close",
                    "volume": "Volume",
                }
            )
            missing = [column for column in required if column not in chunk_df.columns]
            if missing:
                raise RuntimeError(
                    f"1H candle response missing columns: {missing}"
                )
            frames.append(chunk_df[required])

        cursor = chunk_end

    if not frames:
        return pd.DataFrame(columns=required)

    df = pd.concat(frames, ignore_index=True)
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

    # Remove any currently forming hourly candle.
    now_utc = pd.Timestamp.now(tz="UTC")
    df = df[df["Time"] + pd.Timedelta(hours=1) <= now_utc].copy()

    if df.empty:
        return pd.DataFrame(columns=required)

    # Align each daily group to UTC 00:00.
    df["_group"] = df["Time"].dt.floor("D")

    rows = []
    for group_time, group in df.groupby("_group", sort=True):
        group = group.sort_values("Time")

        # A valid daily candle must contain all 24 consecutive hourly bars.
        expected = [
            group_time + pd.Timedelta(hours=hour)
            for hour in range(24)
        ]
        actual = list(group["Time"])

        if actual != expected:
            continue

        first = group.iloc[0]
        last = group.iloc[-1]

        rows.append(
            {
                "Time": group_time,
                "Open": float(first["Open"]),
                "High": float(group["High"].max()),
                "Low": float(group["Low"].min()),
                "Close": float(last["Close"]),
                "Volume": float(group["Volume"].sum()),
            }
        )

    result = pd.DataFrame(rows, columns=required)
    if result.empty:
        return result

    return result.sort_values("Time").reset_index(drop=True)


if __name__ == "__main__":
    sample = get_candles_1d()
    print(f"Complete 1D candles built from 1H data: {len(sample)}")
    if not sample.empty:
        print(sample.tail(3).to_string(index=False))
