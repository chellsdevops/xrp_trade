"""XRP/USD 15-minute Ichimoku and MACD calculator.

Loads candles from xrp_usd_15m, writes xrp_indicators_15m, and opens the
existing Ichimoku and MACD charts. Indicator periods, shifts, and chart
settings match the previous script.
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

LOGGER = logging.getLogger("xrp_ichimoku_macd")

# Existing Ichimoku and MACD settings. Do not change these independently.
TENKAN_PERIOD = 9
KIJUN_PERIOD = 26
SENKOU_B_PERIOD = 52
DISPLACEMENT = 26
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9

CANDLE_COLUMNS = ("timestamp", "open", "high", "low", "close", "volume")
INDICATOR_COLUMNS = (
    "tenkan",
    "kijun",
    "senkou_a",
    "senkou_b",
    "chikou",
    "macd_line",
    "macd_signal",
    "macd_histogram",
)

CANDLE_QUERY = """
    SELECT
        timestamp,
        open,
        high,
        low,
        close,
        volume
    FROM xrp_usd_15m
    ORDER BY timestamp ASC;
"""

CREATE_INDICATOR_TABLE = """
    CREATE TABLE IF NOT EXISTS xrp_indicators_15m (
        timestamp TIMESTAMP PRIMARY KEY,

        tenkan NUMERIC,
        kijun NUMERIC,
        senkou_a NUMERIC,
        senkou_b NUMERIC,
        chikou NUMERIC,

        macd_line NUMERIC,
        macd_signal NUMERIC,
        macd_histogram NUMERIC,

        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

        CONSTRAINT fk_xrp_timestamp
            FOREIGN KEY (timestamp)
            REFERENCES xrp_usd_15m(timestamp)
            ON DELETE CASCADE
    );
"""

INSERT_INDICATORS = """
    INSERT INTO xrp_indicators_15m (
        timestamp,
        tenkan,
        kijun,
        senkou_a,
        senkou_b,
        chikou,
        macd_line,
        macd_signal,
        macd_histogram
    )
    VALUES (
        %s, %s, %s, %s, %s,
        %s, %s, %s, %s
    )
    ON CONFLICT (timestamp)
    DO UPDATE SET
        tenkan = EXCLUDED.tenkan,
        kijun = EXCLUDED.kijun,
        senkou_a = EXCLUDED.senkou_a,
        senkou_b = EXCLUDED.senkou_b,
        chikou = EXCLUDED.chikou,
        macd_line = EXCLUDED.macd_line,
        macd_signal = EXCLUDED.macd_signal,
        macd_histogram = EXCLUDED.macd_histogram;
"""


def load_xrp_data(config: DbConfig) -> pd.DataFrame:
    """Return xrp_usd_15m candles ordered by timestamp."""
    conn = connect(config)
    try:
        frame = pd.read_sql_query(CANDLE_QUERY, conn)
    finally:
        conn.close()
    _require_columns(frame, CANDLE_COLUMNS)
    return frame


def _require_columns(frame: pd.DataFrame, columns: tuple[str, ...]) -> None:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(missing)}")


def _midpoint(high: pd.Series, low: pd.Series, window: int) -> pd.Series:
    return (high.rolling(window=window).max() + low.rolling(window=window).min()) / 2


def calculate_ichimoku(df: pd.DataFrame) -> pd.DataFrame:
    """Add Ichimoku columns using the existing 9/26/52 formulas and shifts."""
    df["tenkan"] = _midpoint(df["high"], df["low"], TENKAN_PERIOD)
    df["kijun"] = _midpoint(df["high"], df["low"], KIJUN_PERIOD)
    df["senkou_a"] = (df["tenkan"] + df["kijun"]) / 2
    df["senkou_b"] = _midpoint(df["high"], df["low"], SENKOU_B_PERIOD)
    df["chikou"] = df["close"]

    # Cloud is plotted 26 periods ahead; chikou is plotted 26 periods back.
    df["senkou_a"] = df["senkou_a"].shift(DISPLACEMENT)
    df["senkou_b"] = df["senkou_b"].shift(DISPLACEMENT)
    df["chikou"] = df["chikou"].shift(-DISPLACEMENT)
    return df


def calculate_macd(df: pd.DataFrame) -> pd.DataFrame:
    """Add MACD line, signal, and histogram using 12, 26, and 9 period EMAs."""
    ema_fast = df["close"].ewm(span=MACD_FAST, adjust=False).mean()
    ema_slow = df["close"].ewm(span=MACD_SLOW, adjust=False).mean()

    df["macd_line"] = ema_fast - ema_slow
    df["macd_signal"] = df["macd_line"].ewm(span=MACD_SIGNAL, adjust=False).mean()
    df["macd_histogram"] = df["macd_line"] - df["macd_signal"]
    return df


def _db_float(value: object) -> float:
    """Convert a cell to a Python float without changing NaN or the number."""
    if pd.isna(value):
        return float("nan")
    return float(value)  # type: ignore[arg-type]


def _db_timestamp(value: object) -> object:
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    return value


def _indicator_rows(df: pd.DataFrame) -> list[tuple[object, ...]]:
    """Build insert parameters in the existing column order.

    psycopg2 does not quote numpy.float64 as a numeric literal, so values are
    converted to Python floats first. The numbers themselves are unchanged.
    """
    _require_columns(df, ("timestamp",) + INDICATOR_COLUMNS)
    selected = df.loc[:, ["timestamp", *INDICATOR_COLUMNS]]
    rows: list[tuple[object, ...]] = []
    for record in selected.itertuples(index=False, name=None):
        rows.append(
            (
                _db_timestamp(record[0]),
                *(_db_float(value) for value in record[1:]),
            )
        )
    return rows


def save_indicators_to_postgres(df: pd.DataFrame, config: DbConfig) -> None:
    """Create xrp_indicators_15m if needed and upsert one row per candle."""
    rows = _indicator_rows(df)
    conn = connect(config)
    try:
        with conn.cursor() as cursor:
            cursor.execute(CREATE_INDICATOR_TABLE)
            cursor.executemany(INSERT_INDICATORS, rows)
        conn.commit()
        LOGGER.info("Saved %s indicator records to xrp_indicators_15m.", len(rows))
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _add_candles(fig: go.Figure, df: pd.DataFrame) -> None:
    fig.add_trace(
        go.Candlestick(
            x=df["timestamp"],
            open=df["open"],
            high=df["high"],
            low=df["low"],
            close=df["close"],
            name="XRP/USD",
        )
    )


def _add_ichimoku_lines(fig: go.Figure, df: pd.DataFrame) -> None:
    for column, name in (
        ("tenkan", "Tenkan-sen"),
        ("kijun", "Kijun-sen"),
        ("senkou_a", "Senkou Span A"),
        ("senkou_b", "Senkou Span B"),
    ):
        fig.add_trace(
            go.Scatter(
                x=df["timestamp"],
                y=df[column],
                mode="lines",
                name=name,
                line={"width": 1},
            )
        )


def _add_cloud(fig: go.Figure, df: pd.DataFrame) -> None:
    # The hidden Senkou A trace must stay immediately before the filled trace.
    fig.add_trace(
        go.Scatter(
            x=df["timestamp"],
            y=df["senkou_a"],
            mode="lines",
            line={"width": 0},
            showlegend=False,
        )
    )
    fig.add_trace(
        go.Scatter(
            x=df["timestamp"],
            y=df["senkou_b"],
            mode="lines",
            fill="tonexty",
            fillcolor="rgba(100, 100, 100, 0.20)",
            line={"width": 0},
            name="Ichimoku Cloud",
        )
    )


def _add_chikou(fig: go.Figure, df: pd.DataFrame) -> None:
    fig.add_trace(
        go.Scatter(
            x=df["timestamp"],
            y=df["chikou"],
            mode="lines",
            name="Chikou Span",
            line={"width": 1, "dash": "dot"},
        )
    )


def create_chart(df: pd.DataFrame) -> None:
    """Open the existing Ichimoku candlestick chart."""
    fig = go.Figure()
    _add_candles(fig, df)
    _add_ichimoku_lines(fig, df)
    _add_cloud(fig, df)
    _add_chikou(fig, df)
    fig.update_layout(
        title="XRP/USD 15-Minute Ichimoku Cloud",
        xaxis_title="Time",
        yaxis_title="Price (USD)",
        xaxis_rangeslider_visible=False,
        height=800,
        hovermode="x unified",
    )
    fig.show()


def create_macd_chart(df: pd.DataFrame) -> None:
    """Open the existing MACD chart."""
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=df["timestamp"],
            y=df["macd_line"],
            mode="lines",
            name="MACD",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=df["timestamp"],
            y=df["macd_signal"],
            mode="lines",
            name="Signal",
        )
    )
    fig.add_trace(
        go.Bar(
            x=df["timestamp"],
            y=df["macd_histogram"],
            name="Histogram",
        )
    )
    fig.update_layout(
        title="XRP/USD 15-Minute MACD",
        xaxis_title="Time",
        yaxis_title="MACD",
        xaxis_rangeslider_visible=False,
        height=500,
        hovermode="x unified",
    )
    fig.show()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    LOGGER.info("Connecting to PostgreSQL...")
    config = load_db_config()
    frame = load_xrp_data(config)
    LOGGER.info("Loaded %s XRP candles", len(frame))

    if frame.empty:
        LOGGER.info("No XRP data found in xrp_usd_15m table.")
        return

    LOGGER.info("Calculating Ichimoku...")
    frame = calculate_ichimoku(frame)
    LOGGER.info("Calculating MACD...")
    frame = calculate_macd(frame)
    LOGGER.info("Saving indicators...")
    save_indicators_to_postgres(frame, config)
    LOGGER.info("Creating chart...")
    create_chart(frame)
    create_macd_chart(frame)


if __name__ == "__main__":
    main()
