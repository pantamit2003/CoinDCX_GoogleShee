"""
Independent 2H rejection-candle scanner.
Does not depend on confusion-candle detection or modify V1-V6.
Scans the latest completed 2H candle and alerts when:
- bullish rejection is at a valid support level
- bearish rejection is at a valid resistance level
"""

import html
import os
from collections import Counter
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from data.candles_2h import get_candles_2h
from exchange.coindcx import get_active_pairs
from support_resistance import get_support_resistance, classify_price_position
import config


DRY_RUN = os.environ.get("DRY_RUN", "True").strip().lower() in ("1", "true", "yes")
MAX_PAIRS = 400
WORKERS = 10

# Reuse the 2H tracker's established S/R parameters.
SR_LOOKBACK = 50
SR_CLUSTER_TOLERANCE_PCT = 0.5
SR_PROXIMITY_PCT = 0.5
MIN_SR_TOUCHES = 2

# Initial research thresholds; tune only after backtesting.
MIN_WICK_PCT = 50.0
MAX_BODY_PCT = 30.0
MIN_BODY_PCT = 5.0
MAX_OPPOSITE_WICK_PCT = 20.0
CLOSE_EDGE_PCT = 30.0


def _credentials():
    token = os.environ.get("TWO_H_BOT_TOKEN") or getattr(config, "TWO_H_BOT_TOKEN", None)
    chat_id = os.environ.get("TWO_H_CHAT_ID") or getattr(config, "TWO_H_CHAT_ID", None)
    # Fallback to the 2H V1-V6 environment names if present.
    token = token or os.environ.get("V1_V3_BOT_TOKEN") or os.environ.get("V4_V6_BOT_TOKEN")
    chat_id = chat_id or os.environ.get("V1_V3_CHAT_ID") or os.environ.get("V4_V6_CHAT_ID")
    return token, chat_id


def _send_telegram(message):
    token, chat_id = _credentials()
    if not token or not chat_id:
        print("[rejection_2h] Telegram credentials missing")
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        response = requests.post(
            url,
            json={"chat_id": chat_id, "text": message, "parse_mode": "HTML",
                  "disable_web_page_preview": True},
            timeout=15,
        )
        if response.status_code != 200:
            print(f"[rejection_2h] Telegram error {response.status_code}: {response.text[:300]}")
            return False
        return True
    except Exception as exc:
        print(f"[rejection_2h] Telegram exception: {exc}")
        return False


def _pct(value, total):
    return (value / total * 100.0) if total > 0 else 0.0


def classify_rejection(open_, high, low, close):
    """Return (side, metrics) or (None, metrics); candle colour is NOT a rule."""
    o, h, l, c = map(float, (open_, high, low, close))
    candle_range = h - l
    if candle_range <= 0:
        return None, None

    body = abs(c - o)
    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l

    body_pct = _pct(body, candle_range)
    upper_pct = _pct(upper_wick, candle_range)
    lower_pct = _pct(lower_wick, candle_range)
    close_from_low_pct = _pct(c - l, candle_range)
    close_from_high_pct = _pct(h - c, candle_range)

    body_ok = MIN_BODY_PCT <= body_pct <= MAX_BODY_PCT

    bullish = (
        body_ok
        and lower_pct >= MIN_WICK_PCT
        and upper_pct <= MAX_OPPOSITE_WICK_PCT
        and close_from_low_pct >= (100.0 - CLOSE_EDGE_PCT)
    )
    bearish = (
        body_ok
        and upper_pct >= MIN_WICK_PCT
        and lower_pct <= MAX_OPPOSITE_WICK_PCT
        and close_from_high_pct >= (100.0 - CLOSE_EDGE_PCT)
    )

    metrics = {
        "body_pct": body_pct,
        "upper_wick_pct": upper_pct,
        "lower_wick_pct": lower_pct,
        "close_from_low_pct": close_from_low_pct,
        "close_from_high_pct": close_from_high_pct,
    }

    if bullish and not bearish:
        return "BULLISH", metrics
    if bearish and not bullish:
        return "BEARISH", metrics
    return None, metrics


def _level_touch(level, candle_low, candle_high, proximity_pct):
    """True when candle range overlaps the level's +/- proximity band."""
    band = float(proximity_pct) / 100.0
    lower = level * (1.0 - band)
    upper = level * (1.0 + band)
    return candle_high >= lower and candle_low <= upper


def _find_sr_for_rejection(df, side, prev_close, close):
    """
    Apply the same S/R qualification used by the 2H V1-V6 tracker.
    Returns (qualified_level_or_None, raw_classification) so diagnostics
    can show why a rejection candidate did not pass the S/R filter.
    """
    resistance_raw, support_raw = get_support_resistance(
        df,
        lookback=SR_LOOKBACK,
        cluster_tolerance_pct=SR_CLUSTER_TOLERANCE_PCT,
    )

    resistance_levels = [
        (float(level), int(touches))
        for level, touches in resistance_raw
        if int(touches) >= MIN_SR_TOUCHES
    ]
    support_levels = [
        (float(level), int(touches))
        for level, touches in support_raw
        if int(touches) >= MIN_SR_TOUCHES
    ]

    sr_result = classify_price_position(
        float(close),
        float(prev_close),
        resistance_levels,
        support_levels,
        proximity_pct=SR_PROXIMITY_PCT,
    )

    expected_position = (
        "NEAR_SUPPORT" if side == "BULLISH" else "NEAR_RESISTANCE"
    )
    if sr_result["label"] != expected_position or sr_result["level_price"] is None:
        return None, sr_result

    return (
        (
            float(sr_result["level_price"]),
            int(sr_result["touch_count"]),
            sr_result["label"],
        ),
        sr_result,
    )


def _fmt(value, digits=6):
    try:
        return html.escape(f"{float(value):.{digits}g}")
    except (TypeError, ValueError):
        return "N/A"


def _build_message(pair, candle_time, side, level, touches, row, metrics):
    direction = "BULLISH REJECTION — SUPPORT" if side == "BULLISH" else "BEARISH REJECTION — RESISTANCE"
    time_value = candle_time
    try:
        time_value = (candle_time + __import__('pandas').Timedelta(hours=2)).tz_convert("Asia/Kolkata").strftime("%Y-%m-%d %H:%M IST")
    except Exception:
        time_value = str(candle_time)

    return (
        f"🕯️ <b>2H {direction}</b>\\n"
        f"<b>Pair:</b> {html.escape(str(pair))}\\n"
        f"<b>Candle close time:</b> {html.escape(time_value)}\\n\\n"
        f"<b>Open / High:</b> {_fmt(row['Open'])} / {_fmt(row['High'])}\\n"
        f"<b>Low / Close:</b> {_fmt(row['Low'])} / {_fmt(row['Close'])}\\n"
        f"<b>S/R level:</b> {_fmt(level)} | <b>Touches:</b> {touches}\\n\\n"
        f"<b>Body:</b> {metrics['body_pct']:.1f}%\\n"
        f"<b>Upper wick:</b> {metrics['upper_wick_pct']:.1f}%\\n"
        f"<b>Lower wick:</b> {metrics['lower_wick_pct']:.1f}%\\n"
        f"<i>Independent rejection setup; confusion candle is not required. "
        f"Colour is not a filter. Setup alert only, not a trade instruction.</i>"
    )


def _scan_pair(pair):
    """Scan one pair and always return a diagnostic status."""
    try:
        df = get_candles_2h(pair=pair, days=30)
        if df is None or df.empty:
            return {"status": "no_data", "pair": pair}

        if len(df) < SR_LOOKBACK + 2:
            return {
                "status": "insufficient_history",
                "pair": pair,
                "candle_count": len(df),
            }

        # get_candles_2h returns only complete UTC-aligned 2H candles.
        row = df.iloc[-1]
        side, metrics = classify_rejection(
            row["Open"], row["High"], row["Low"], row["Close"]
        )
        if not side:
            return {"status": "no_rejection", "pair": pair}

        prev_close = float(df.iloc[-2]["Close"])
        sr, sr_result = _find_sr_for_rejection(
            df, side, prev_close, float(row["Close"])
        )
        if not sr:
            return {
                "status": "sr_rejected",
                "pair": pair,
                "side": side,
                "sr_label": sr_result.get("label", "UNKNOWN"),
            }

        level, touches, sr_position = sr
        return {
            "status": "matched",
            "pair": pair,
            "row": row,
            "side": side,
            "level": level,
            "touches": touches,
            "sr_position": sr_position,
            "metrics": metrics,
        }
    except Exception as exc:
        return {"status": "error", "pair": pair, "error": str(exc)}


def run_scan():
    print(f"[rejection_2h] Started {datetime.now(timezone.utc).isoformat()} UTC | DRY_RUN={DRY_RUN}")
    pairs = get_active_pairs()
    if MAX_PAIRS:
        pairs = pairs[:MAX_PAIRS]
    print(f"[rejection_2h] Scanning {len(pairs)} active pairs")

    results = []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(_scan_pair, pair): pair for pair in pairs}
        for future in as_completed(futures):
            results.append(future.result())

    counts = Counter(item["status"] for item in results)
    rejection_sides = Counter(
        item["side"] for item in results if item["status"] in ("sr_rejected", "matched")
    )
    sr_labels = Counter(
        item["sr_label"] for item in results if item["status"] == "sr_rejected"
    )
    found = [item for item in results if item["status"] == "matched"]

    valid_candles = (
        counts["no_rejection"]
        + counts["sr_rejected"]
        + counts["matched"]
    )

    print("[rejection_2h] Diagnostic summary")
    print(f"[rejection_2h] Pairs processed: {len(results)}")
    print(f"[rejection_2h] Valid 2H history (>= {SR_LOOKBACK + 2} candles): {valid_candles}")
    print(f"[rejection_2h] No candle data: {counts['no_data']}")
    print(f"[rejection_2h] Insufficient history: {counts['insufficient_history']}")
    print(f"[rejection_2h] Candle data/errors: {counts['error']}")
    print(f"[rejection_2h] No rejection candle: {counts['no_rejection']}")
    print(f"[rejection_2h] Rejection candidates: {counts['sr_rejected'] + counts['matched']}")
    print(f"[rejection_2h] Bullish candidates: {rejection_sides['BULLISH']}")
    print(f"[rejection_2h] Bearish candidates: {rejection_sides['BEARISH']}")
    print(f"[rejection_2h] Failed S/R filter: {counts['sr_rejected']}")
    for label, total in sorted(sr_labels.items()):
        print(f"[rejection_2h]   S/R classification {label}: {total}")
    print(f"[rejection_2h] Passed S/R filter: {len(found)}")
    print(f"[rejection_2h] Found {len(found)} rejection setup(s)")

    error_samples = [item for item in results if item["status"] == "error"][:5]
    for item in error_samples:
        print(f"[rejection_2h] Error sample {item['pair']}: {item['error']}")

    for item in sorted(found, key=lambda x: x["pair"]):
        message = _build_message(
            item["pair"], item["row"]["Time"], item["side"],
            item["level"], item["touches"], item["row"], item["metrics"],
        )
        if DRY_RUN:
            print("\\n[DRY_RUN] " + message.replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", ""))
        elif _send_telegram(message):
            print(f"[rejection_2h] Alert sent: {item['pair']} {item['side']}")


if __name__ == "__main__":
    run_scan()
