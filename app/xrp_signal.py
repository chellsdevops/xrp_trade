"""Indicate BUY, SELL, and HOLD for each XRP/USD 15-minute bar.

BUY: close is above the Ichimoku cloud and the MACD line is above the signal.
SELL: close is below the cloud and the MACD line is below the signal.
HOLD: price is inside the cloud, or the cloud and MACD disagree.

The buy stop is Senkou Span A. The sell stop is Senkou Span B.
Missing cloud or MACD values stay HOLD, matching the SQL comparisons.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.db_config import DbConfig, connect, load_db_config

LOGGER = logging.getLogger("xrp_signal")

BUY = "BUY"
SELL = "SELL"
HOLD = "HOLD"

SIGNAL_QUERY = """
    WITH scored AS (
        SELECT
            p.timestamp,
            p.open,
            p.high,
            p.low,
            p.close,
            i.senkou_a,
            i.senkou_b,
            i.macd_line,
            i.macd_signal,
            GREATEST(i.senkou_a, i.senkou_b) AS cloud_top,
            LEAST(i.senkou_a, i.senkou_b) AS cloud_bottom,
            (p.close > GREATEST(i.senkou_a, i.senkou_b)) AS is_above_cloud,
            (p.close < LEAST(i.senkou_a, i.senkou_b)) AS is_below_cloud,
            (i.macd_line > i.macd_signal) AS is_macd_buy,
            (i.macd_line < i.macd_signal) AS is_macd_sell
        FROM xrp_usd_15m AS p
        INNER JOIN xrp_indicators_15m AS i
            ON p.timestamp = i.timestamp
    )
    SELECT
        timestamp,
        open,
        high,
        low,
        close,
        senkou_a,
        senkou_b,
        macd_line,
        macd_signal,
        cloud_top,
        cloud_bottom,
        CASE
            WHEN is_above_cloud AND is_macd_buy THEN 'BUY'
            WHEN is_below_cloud AND is_macd_sell THEN 'SELL'
            ELSE 'HOLD'
        END AS trading_signal,
        CASE
            WHEN is_above_cloud AND is_macd_buy THEN senkou_a
            WHEN is_below_cloud AND is_macd_sell THEN senkou_b
            ELSE NULL
        END AS stop_loss
    FROM scored
    ORDER BY timestamp ASC
"""

CREATE_SIGNAL_TABLE = """
    CREATE TABLE IF NOT EXISTS xrp_signals_15m (
        timestamp TIMESTAMP PRIMARY KEY,
        open NUMERIC,
        high NUMERIC,
        low NUMERIC,
        close NUMERIC,
        senkou_a NUMERIC,
        senkou_b NUMERIC,
        macd_line NUMERIC,
        macd_signal NUMERIC,
        cloud_top NUMERIC,
        cloud_bottom NUMERIC,
        trading_signal VARCHAR(8) NOT NULL,
        stop_loss NUMERIC,
        CONSTRAINT fk_xrp_signal_timestamp
            FOREIGN KEY (timestamp)
            REFERENCES xrp_usd_15m (timestamp)
            ON DELETE CASCADE
    )
"""

INSERT_SIGNAL = """
    INSERT INTO xrp_signals_15m (
        timestamp,
        open,
        high,
        low,
        close,
        senkou_a,
        senkou_b,
        macd_line,
        macd_signal,
        cloud_top,
        cloud_bottom,
        trading_signal,
        stop_loss
    )
    VALUES (
        %s, %s, %s, %s, %s,
        %s, %s, %s, %s, %s,
        %s, %s, %s
    )
    ON CONFLICT (timestamp)
    DO UPDATE SET
        open = EXCLUDED.open,
        high = EXCLUDED.high,
        low = EXCLUDED.low,
        close = EXCLUDED.close,
        senkou_a = EXCLUDED.senkou_a,
        senkou_b = EXCLUDED.senkou_b,
        macd_line = EXCLUDED.macd_line,
        macd_signal = EXCLUDED.macd_signal,
        cloud_top = EXCLUDED.cloud_top,
        cloud_bottom = EXCLUDED.cloud_bottom,
        trading_signal = EXCLUDED.trading_signal,
        stop_loss = EXCLUDED.stop_loss
"""

REQUIRED_COLUMNS = (
    "timestamp",
    "open",
    "high",
    "low",
    "close",
    "senkou_a",
    "senkou_b",
    "macd_line",
    "macd_signal",
    "cloud_top",
    "cloud_bottom",
    "trading_signal",
    "stop_loss",
)


def load_signals(config: DbConfig) -> pd.DataFrame:
    """Return one classified bar per timestamp, oldest first."""
    conn = connect(config)
    try:
        frame = pd.read_sql_query(SIGNAL_QUERY, conn)
    finally:
        conn.close()
    missing = [column for column in REQUIRED_COLUMNS if column not in frame.columns]
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(missing)}")
    return frame


def save_signals(frame: pd.DataFrame, config: DbConfig) -> None:
    """Upsert the classified bars into xrp_signals_15m."""
    rows = [_signal_row(record) for record in frame.itertuples(index=False, name=None)]
    conn = connect(config)
    try:
        with conn.cursor() as cursor:
            cursor.execute(CREATE_SIGNAL_TABLE)
            if rows:
                cursor.executemany(INSERT_SIGNAL, rows)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    LOGGER.info("Saved %s signal rows to xrp_signals_15m.", len(rows))


def _signal_row(record: tuple[object, ...]) -> tuple[object, ...]:
    timestamp = record[0]
    if isinstance(timestamp, pd.Timestamp):
        timestamp = timestamp.to_pydatetime()
    signal = str(record[11])
    if signal not in {BUY, SELL, HOLD}:
        raise ValueError(f"Unexpected trading signal: {signal}")
    numbers = tuple(_db_number(value) for value in record[1:11])
    return (timestamp, *numbers, signal, _db_number(record[12]))


def _db_number(value: object) -> float | None:
    if pd.isna(value):
        return None
    return float(value)  # type: ignore[arg-type]


def log_signal_summary(frame: pd.DataFrame) -> None:
    """Log bar counts and the latest signal. Prices are not secrets."""
    if frame.empty:
        LOGGER.info("No joined XRP candles and indicators were found.")
        return

    counts = frame["trading_signal"].value_counts()
    LOGGER.info(
        "Signals: BUY=%s SELL=%s HOLD=%s",
        int(counts.get(BUY, 0)),
        int(counts.get(SELL, 0)),
        int(counts.get(HOLD, 0)),
    )
    latest = frame.iloc[-1]
    stop = latest["stop_loss"]
    stop_text = "none" if pd.isna(stop) else stop
    LOGGER.info(
        "Latest %s close=%s signal=%s stop_loss=%s",
        latest["timestamp"],
        latest["close"],
        latest["trading_signal"],
        stop_text,
    )


def build_signal_chart(frame: pd.DataFrame) -> go.Figure:
    """Build a candlestick chart with the cloud and buy/sell marks."""
    fig = go.Figure()
    fig.add_trace(
        go.Candlestick(
            x=frame["timestamp"],
            open=frame["open"],
            high=frame["high"],
            low=frame["low"],
            close=frame["close"],
            name="XRP/USD",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=frame["timestamp"],
            y=frame["senkou_a"],
            mode="lines",
            line={"width": 0},
            showlegend=False,
            hoverinfo="skip",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=frame["timestamp"],
            y=frame["senkou_b"],
            mode="lines",
            fill="tonexty",
            fillcolor="rgba(100, 100, 100, 0.20)",
            line={"width": 0},
            name="Ichimoku Cloud",
        )
    )
    _add_signal_markers(fig, frame)
    fig.update_layout(
        title="XRP/USD 15-Minute Signal",
        xaxis_title="Time",
        yaxis_title="Price (USD)",
        xaxis_rangeslider_visible=False,
        height=800,
        hovermode="x unified",
    )
    return fig


def create_signal_chart(frame: pd.DataFrame) -> None:
    """Open a candlestick chart with the cloud and buy/sell marks."""
    build_signal_chart(frame).show()


def _add_signal_markers(fig: go.Figure, frame: pd.DataFrame) -> None:
    buys = frame[frame["trading_signal"] == BUY]
    sells = frame[frame["trading_signal"] == SELL]
    fig.add_trace(
        go.Scatter(
            x=buys["timestamp"],
            y=buys["close"],
            mode="markers",
            name="BUY",
            marker={"symbol": "triangle-up", "size": 8, "color": "#2ca02c"},
        )
    )
    fig.add_trace(
        go.Scatter(
            x=sells["timestamp"],
            y=sells["close"],
            mode="markers",
            name="SELL",
            marker={"symbol": "triangle-down", "size": 8, "color": "#d62728"},
        )
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    LOGGER.info("Connecting to PostgreSQL...")
    config = load_db_config()
    frame = load_signals(config)
    log_signal_summary(frame)
    if frame.empty:
        return
    save_signals(frame, config)
    LOGGER.info("Creating signal chart...")
    create_signal_chart(frame)


if __name__ == "__main__":
    main()
