"""Dashboard for the XRP 15-minute ingest, indicators, signals, and backtest.

The action buttons call the same functions as the command-line scripts.
Charts are drawn in this page instead of opening a separate browser window.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.db_config import load_db_config
from app.xrp_backtest import BacktestResult, Trade, build_backtest_chart, run_backtest
from app.xrp_ichimoku_macd import (
    calculate_ichimoku,
    calculate_macd,
    load_xrp_data,
    save_indicators_to_postgres,
)
from app.xrp_ingest_30days import fetch_xrp_data, save_to_postgres
from app.xrp_signal import BUY, SELL, build_signal_chart, load_signals, save_signals

NUMERIC_COLUMNS = (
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
    "stop_loss",
)


def main() -> None:
    st.set_page_config(page_title="XRP Dashboard", layout="wide")
    _apply_style()
    st.title("XRP 15-minute dashboard")
    st.caption(
        "Run each script from the sidebar. The page summarizes the saved bars, "
        "the latest signal, and every backtest trade."
    )
    _render_actions()
    _show_notices()

    try:
        view = _load_view()
    except Exception as exc:
        st.error(f"Could not load results. {type(exc).__name__}: {exc}")
        return

    if view is None:
        st.info(
            "No joined candles and indicators yet. Run ingest, then "
            "Ichimoku and MACD."
        )
        return

    frame, result = view
    summary, price, backtest, trades = st.tabs(
        ["Summary", "Price and signals", "Backtest", "Trades"]
    )
    with summary:
        _render_summary(frame, result)
    with price:
        _render_price(frame)
    with backtest:
        _render_backtest(result)
    with trades:
        _render_trades(result)


def _apply_style() -> None:
    st.markdown(
        """
        <style>
        .block-container {padding-top: 1.4rem; padding-bottom: 2rem;}
        div[data-testid="stMetric"] {
            background: #f7f8fa;
            border: 1px solid #e6e8ee;
            border-radius: 10px;
            padding: 0.6rem 0.8rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _render_actions() -> None:
    st.sidebar.header("Run scripts")
    st.sidebar.caption("Run them in this order when the database is empty.")
    if st.sidebar.button("1. xrp_ingest_30days.py", width="stretch"):
        _run_ingest()
    if st.sidebar.button("2. xrp_ichimoku_macd.py", width="stretch"):
        _run_indicators()
    if st.sidebar.button("3. xrp_signal.py", width="stretch"):
        _run_signals()
    if st.sidebar.button("4. xrp_backtest.py", width="stretch"):
        _refresh("Backtest summary refreshed.")


def _show_notices() -> None:
    notice = st.session_state.pop("notice", None)
    error = st.session_state.pop("error", None)
    if notice:
        st.success(notice)
    if error:
        st.error(error)


def _run_ingest() -> None:
    with st.spinner("Fetching the last 30 days of XRP candles..."):
        try:
            candles = fetch_xrp_data()
            save_to_postgres(candles)
        except Exception as exc:
            st.session_state["error"] = f"Ingest failed. {type(exc).__name__}: {exc}"
        else:
            st.session_state["notice"] = (
                f"Ingest finished. Received {len(candles)} candles."
            )
    _clear_and_rerun()


def _run_indicators() -> None:
    with st.spinner("Calculating Ichimoku and MACD..."):
        try:
            config = load_db_config()
            frame = load_xrp_data(config)
            if frame.empty:
                raise ValueError("xrp_usd_15m has no candles. Run ingest first.")
            frame = calculate_macd(calculate_ichimoku(frame))
            save_indicators_to_postgres(frame, config)
        except Exception as exc:
            st.session_state["error"] = (
                f"Indicator run failed. {type(exc).__name__}: {exc}"
            )
        else:
            st.session_state["notice"] = f"Saved indicators for {len(frame)} candles."
    _clear_and_rerun()


def _run_signals() -> None:
    with st.spinner("Classifying buy, sell, and hold..."):
        try:
            config = load_db_config()
            frame = load_signals(config)
            if frame.empty:
                raise ValueError(
                    "No joined candles and indicators. Run ingest and Ichimoku first."
                )
            save_signals(frame, config)
        except Exception as exc:
            st.session_state["error"] = (
                f"Signal run failed. {type(exc).__name__}: {exc}"
            )
        else:
            st.session_state["notice"] = f"Saved {len(frame)} signal rows."
    _clear_and_rerun()


def _refresh(message: str) -> None:
    st.session_state["notice"] = message
    _clear_and_rerun()


def _clear_and_rerun() -> None:
    _load_view.clear()
    st.rerun()


@st.cache_data(show_spinner="Loading saved results...")
def _load_view() -> tuple[pd.DataFrame, BacktestResult] | None:
    frame = load_signals(load_db_config())
    if frame.empty:
        return None
    frame = _as_float(frame)
    return frame, run_backtest(frame)


def _as_float(frame: pd.DataFrame) -> pd.DataFrame:
    numeric = frame.copy()
    for column in NUMERIC_COLUMNS:
        if column in numeric.columns:
            numeric[column] = pd.to_numeric(numeric[column], errors="coerce")
    numeric["timestamp"] = pd.to_datetime(numeric["timestamp"], utc=True)
    return numeric


def _render_summary(frame: pd.DataFrame, result: BacktestResult) -> None:
    latest = frame.iloc[-1]
    counts = frame["trading_signal"].value_counts()
    closed = len(result.trades)
    closed_pnl = sum(trade.profit_loss for trade in result.trades)

    st.subheader("Latest bar")
    first, second, third, fourth = st.columns(4)
    first.metric("Time", _clock(latest["timestamp"]))
    second.metric("Close", f"{latest['close']:.6f}")
    third.metric("Signal", str(latest["trading_signal"]))
    stop = latest["stop_loss"]
    fourth.metric("Stop", "none" if pd.isna(stop) else f"{float(stop):.6f}")

    st.subheader("Signal counts")
    buy_count, sell_count, hold_count, bars = st.columns(4)
    buy_count.metric("Buy bars", int(counts.get(BUY, 0)))
    sell_count.metric("Sell bars", int(counts.get(SELL, 0)))
    hold_count.metric("Hold bars", int(counts.get("HOLD", 0)))
    bars.metric("Bars", len(frame))

    st.subheader("Backtest")
    trades, wins, pnl, ret = st.columns(4)
    trades.metric("Closed trades", closed)
    wins.metric("Wins", result.wins)
    pnl.metric("Closed P/L", f"{closed_pnl:+.6f}")
    ret.metric("Strategy return", f"{100 * result.total_return:+.2f}%")
    hold_return, drawdown, win_rate, open_label = st.columns(4)
    hold_return.metric("Buy and hold", f"{100 * result.buy_hold_return:+.2f}%")
    drawdown.metric("Max drawdown", f"{100 * result.max_drawdown:.2f}%")
    win_rate.metric(
        "Win rate",
        "n/a" if closed == 0 else f"{100 * result.wins / closed:.1f}%",
    )
    open_trade = result.open_trade
    open_label.metric(
        "Open trade",
        "none" if open_trade is None else open_trade.side,
    )
    if open_trade is not None:
        st.info(
            f"Open {open_trade.side} from {_clock(open_trade.entry_time)} "
            f"at {open_trade.entry_price:.6f}. Current stop "
            f"{open_trade.current_stop:.6f}. Unrealized P/L "
            f"{open_trade.profit_loss:+.6f} "
            f"({100 * open_trade.return_pct:+.2f}%)."
        )
    st.caption("P/L is USD per 1 XRP. No fees or slippage are applied.")


def _render_price(frame: pd.DataFrame) -> None:
    window = _window_choice("price_window")
    visible = _slice_frame(frame, window)
    st.plotly_chart(build_signal_chart(visible), width="stretch")
    macd = go.Figure()
    macd.add_trace(
        go.Scatter(x=visible["timestamp"], y=visible["macd_line"], name="MACD")
    )
    macd.add_trace(
        go.Scatter(x=visible["timestamp"], y=visible["macd_signal"], name="Signal")
    )
    macd.update_layout(
        title="MACD",
        height=360,
        hovermode="x unified",
        margin={"l": 40, "r": 20, "t": 50, "b": 40},
    )
    st.plotly_chart(macd, width="stretch")


def _render_backtest(result: BacktestResult) -> None:
    window = _window_choice("backtest_window")
    start, end = _window_bounds(result.bars, window)
    visible_bars = result.bars[
        (result.bars["timestamp"] >= start) & (result.bars["timestamp"] <= end)
    ].copy()
    visible_trades = [
        trade
        for trade in result.trades
        if start <= pd.Timestamp(trade.entry_time) <= end
    ]
    chart_result = BacktestResult(
        bars=visible_bars,
        trades=visible_trades,
        total_return=result.total_return,
        buy_hold_return=result.buy_hold_return,
        max_drawdown=result.max_drawdown,
        wins=result.wins,
        open_trade=result.open_trade,
    )
    st.plotly_chart(build_backtest_chart(chart_result), width="stretch")
    st.caption(
        "The equity line is the full backtest, including bars before this window. "
        "Markers are the trades opened inside the window."
    )


def _render_trades(result: BacktestResult) -> None:
    table = _trade_table(result.trades)
    if table.empty:
        st.info("No closed trades yet.")
        return

    side, outcome = st.columns(2)
    side_choice = side.selectbox("Side", ["All", BUY, SELL])
    outcome_choice = outcome.selectbox("Result", ["All", "Profit", "Loss"])
    filtered = table
    if side_choice != "All":
        filtered = filtered[filtered["Side"] == side_choice]
    if outcome_choice == "Profit":
        filtered = filtered[filtered["P/L"] > 0]
    elif outcome_choice == "Loss":
        filtered = filtered[filtered["P/L"] < 0]

    st.dataframe(
        filtered,
        width="stretch",
        hide_index=True,
        height=360,
        column_config={
            "Entry": st.column_config.NumberColumn(format="%.6f"),
            "Initial stop": st.column_config.NumberColumn(format="%.6f"),
            "Exit": st.column_config.NumberColumn(format="%.6f"),
            "P/L": st.column_config.NumberColumn(format="%+.6f"),
            "Return %": st.column_config.NumberColumn(format="%+.2f"),
        },
    )
    if filtered.empty:
        st.info("No trades match this filter.")
        return

    labels = [
        f"{int(row['#'])}. {row['Side']} {_clock(row['Entry time'])}  "
        f"P/L {row['P/L']:+.6f}"
        for _, row in filtered.iterrows()
    ]
    selected = st.selectbox("Inspect a trade", labels)
    trade_number = int(selected.split(".", 1)[0])
    trade = result.trades[trade_number - 1]
    _render_trade_detail(result, trade)


def _render_trade_detail(result: BacktestResult, trade: Trade) -> None:
    st.subheader(f"Trade plan: {trade.side}")
    entry, stop, exit_price, pnl = st.columns(4)
    entry.metric("Entry price", f"{trade.entry_price:.6f}")
    stop.metric("Initial stop", f"{trade.initial_stop:.6f}")
    exit_price.metric("Exit price", f"{trade.exit_price:.6f}")
    pnl.metric("P/L", f"{trade.profit_loss:+.6f}", f"{100 * trade.return_pct:+.2f}%")
    st.caption(
        f"Entered {_clock(trade.entry_time)}. Exited {_clock(trade.exit_time)}."
    )
    st.plotly_chart(_trade_chart(result.bars, trade), width="stretch")


def _trade_chart(bars: pd.DataFrame, trade: Trade) -> go.Figure:
    times = pd.to_datetime(bars["timestamp"], utc=True)
    entry_at = pd.Timestamp(trade.entry_time)
    exit_at = pd.Timestamp(trade.exit_time)
    if entry_at.tzinfo is None:
        entry_at = entry_at.tz_localize("UTC")
    if exit_at.tzinfo is None:
        exit_at = exit_at.tz_localize("UTC")
    entry_pos = int(times.searchsorted(entry_at))
    exit_pos = int(times.searchsorted(exit_at))
    start = max(0, min(entry_pos, exit_pos) - 16)
    end = min(len(bars), max(entry_pos, exit_pos) + 17)
    window = bars.iloc[start:end]
    fig = go.Figure()
    fig.add_trace(
        go.Candlestick(
            x=window["timestamp"],
            open=window["open"],
            high=window["high"],
            low=window["low"],
            close=window["close"],
            name="XRP/USD",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=window["timestamp"],
            y=window["senkou_a"],
            mode="lines",
            name="Span A",
            line={"width": 1},
        )
    )
    fig.add_trace(
        go.Scatter(
            x=window["timestamp"],
            y=window["senkou_b"],
            mode="lines",
            name="Span B",
            line={"width": 1},
        )
    )
    fig.add_hline(y=trade.initial_stop, line_dash="dot", line_color="#7f7f7f")
    fig.add_hline(y=trade.exit_price, line_dash="dash", line_color="#1f77b4")
    fig.add_trace(
        go.Scatter(
            x=[entry_at, exit_at],
            y=[trade.entry_price, trade.exit_price],
            mode="markers+text",
            text=["Entry", "Exit"],
            textposition="top center",
            name="Trade",
            marker={"size": 11, "color": ["#2ca02c", "#d62728"]},
        )
    )
    fig.update_layout(
        title="Entry, trailing span, and stop exit",
        height=520,
        xaxis_rangeslider_visible=False,
        hovermode="x unified",
        margin={"l": 40, "r": 20, "t": 50, "b": 40},
    )
    return fig


def _trade_table(trades: list[Trade]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "#": number,
                "Side": trade.side,
                "Entry time": pd.Timestamp(trade.entry_time),
                "Entry": trade.entry_price,
                "Initial stop": trade.initial_stop,
                "Exit time": pd.Timestamp(trade.exit_time),
                "Exit": trade.exit_price,
                "P/L": trade.profit_loss,
                "Return %": 100 * trade.return_pct,
            }
            for number, trade in enumerate(trades, start=1)
        ]
    )


def _window_choice(key: str) -> str:
    return st.selectbox(
        "Window",
        ["7 days", "30 days", "90 days", "All"],
        index=1,
        key=key,
    )


def _window_bounds(
    frame: pd.DataFrame, choice: str
) -> tuple[pd.Timestamp, pd.Timestamp]:
    end = pd.Timestamp(frame["timestamp"].max())
    if choice == "All":
        start = pd.Timestamp(frame["timestamp"].min())
    else:
        days = int(choice.split()[0])
        start = end - pd.Timedelta(days=days)
    return start, end


def _slice_frame(frame: pd.DataFrame, choice: str) -> pd.DataFrame:
    start, end = _window_bounds(frame, choice)
    return frame[(frame["timestamp"] >= start) & (frame["timestamp"] <= end)].copy()


def _clock(value: object) -> str:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is not None:
        stamp = stamp.tz_convert("UTC")
    return stamp.strftime("%Y-%m-%d %H:%M UTC")


if __name__ == "__main__":
    main()
