"""Load the last 30 days of XRP/USD 15-minute candles into xrp_usd_15m.

Request size, chunk boundaries, candle field order, and the upsert statement
match the previous script.
"""

from __future__ import annotations

import logging
import math
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg2
import requests

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.db_config import connect, load_db_config

LOGGER = logging.getLogger("xrp_ingest_30days")

API_URL = "https://api.exchange.coinbase.com/products/XRP-USD/candles"
GRANULARITY = 900  # 15 minutes
DAYS_TO_FETCH = 30
# Coinbase allows a limited number of candles per request.
# 250 candles x 15 minutes = 62.5 hours.
CANDLES_PER_REQUEST = 250
REQUEST_PAUSE_SECONDS = 0.2
REQUEST_TIMEOUT_SECONDS = 30

INSERT_CANDLE = """
    INSERT INTO xrp_usd_15m
    (
        timestamp,
        open,
        high,
        low,
        close,
        volume
    )
    VALUES (%s, %s, %s, %s, %s, %s)
    ON CONFLICT (timestamp)
    DO UPDATE SET
        open = EXCLUDED.open,
        high = EXCLUDED.high,
        low = EXCLUDED.low,
        close = EXCLUDED.close,
        volume = EXCLUDED.volume
"""


def fetch_xrp_data() -> list[list[object]]:
    """Download 30 days of candles in the existing 250-candle chunks."""
    all_candles: list[list[object]] = []
    end_time = datetime.now(timezone.utc)
    start_time = end_time - timedelta(days=DAYS_TO_FETCH)
    chunk_duration = timedelta(seconds=GRANULARITY * CANDLES_PER_REQUEST)
    current_start = start_time
    request_number = 1

    while current_start < end_time:
        current_end = min(current_start + chunk_duration, end_time)
        candles = _request_chunk(request_number, current_start, current_end)
        all_candles.extend(candles)
        current_start = current_end
        request_number += 1
        time.sleep(REQUEST_PAUSE_SECONDS)

    return all_candles


def _request_chunk(
    request_number: int,
    current_start: datetime,
    current_end: datetime,
) -> list[list[object]]:
    LOGGER.info("Request %s: %s → %s", request_number, current_start, current_end)
    response = requests.get(
        API_URL,
        params={
            "granularity": GRANULARITY,
            "start": current_start.isoformat(),
            "end": current_end.isoformat(),
        },
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise ValueError("Coinbase candle response was not a list")
    candles = [_as_candle(item) for item in payload]
    LOGGER.info("  Received %s candles", len(candles))
    return candles


def _as_candle(item: object) -> list[object]:
    if not isinstance(item, (list, tuple)) or len(item) < 6:
        raise ValueError("Coinbase candle must have 6 fields")
    _unix_time(item[0])
    for value in item[1:6]:
        _number(value)
    return list(item)


def _unix_time(value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Candle timestamp is not a number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Candle timestamp is not finite")


def _number(value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Candle price or volume is not a number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Candle price or volume is not finite")


def _unique_candles(data: list[list[object]]) -> list[list[object]]:
    """Keep the last candle for each timestamp, in first-seen order."""
    unique: dict[object, list[object]] = {}
    for candle in data:
        unique[candle[0]] = candle
    return list(unique.values())


def _insert_row(candle: list[object]) -> tuple[object, ...]:
    # Coinbase order is time, low, high, open, close, volume.
    timestamp = datetime.fromtimestamp(candle[0], tz=timezone.utc)
    low = candle[1]
    high = candle[2]
    open_price = candle[3]
    close = candle[4]
    volume = candle[5]
    return (timestamp, open_price, high, low, close, volume)


def save_to_postgres(data: list[list[object]]) -> None:
    """Upsert candles into xrp_usd_15m. No rows are written when data is empty."""
    if not data:
        LOGGER.info("No data received.")
        return

    candles = _unique_candles(data)
    LOGGER.info("Unique candles after removing duplicates: %s", len(candles))
    rows = [_insert_row(candle) for candle in candles]

    conn = connect(load_db_config())
    try:
        with conn.cursor() as cursor:
            cursor.executemany(INSERT_CANDLE, rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    LOGGER.info("Processed %s candles.", len(rows))


def _log_failure(title: str, exc: Exception) -> None:
    LOGGER.error("%s", title)
    LOGGER.error("%s", type(exc).__name__)
    LOGGER.error("%s", exc)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    LOGGER.info("=" * 60)
    LOGGER.info("XRP/USD 15-MINUTE DATA INGESTION")
    LOGGER.info("=" * 60)
    LOGGER.info("Fetching last %s days...", DAYS_TO_FETCH)

    try:
        data = fetch_xrp_data()
        LOGGER.info("Total candles received: %s", len(data))
        save_to_postgres(data)
        LOGGER.info("Data ingestion completed successfully.")
    except requests.RequestException as exc:
        _log_failure("COINBASE API ERROR", exc)
    except (psycopg2.Error, ConnectionError) as exc:
        _log_failure("POSTGRESQL ERROR", exc)
    except Exception as exc:
        _log_failure("UNEXPECTED ERROR", exc)


if __name__ == "__main__":
    main()
