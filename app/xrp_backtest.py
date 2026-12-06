"""Backtest XRP 15-minute trades that exit only on the trailing span stop.

Signal labels come from app.xrp_signal. A new trade starts only while flat:

- The first BUY opens a long at that bar's close. Its stop is Senkou Span A.
- The first SELL opens a short at that bar's close. Its stop is Senkou Span B.
- Later BUY or SELL bars do not add a second position.
- A long stays open until price reaches the Span A stop. After each bar
  that does not hit it, the stop moves to that bar's Span A.
- A short stays open until price reaches the Span B stop. After each bar
  that does not hit it, the stop moves to that bar's Span B.
- The stop checked on a bar is the span from the previous bar. A bar that
  opens through the stop exits at the open. A bar that trades through the
  stop exits at the stop.
- A stop-out does not open another trade on the same bar.
- No fees or slippage are applied.
- A trade still open on the last bar is listed with unrealized profit or
  loss. It is not counted as a closed trade.
"""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.db_config import load_db_config
from app.xrp_signal import BUY, HOLD, SELL, load_signals

LOGGER = logging.getLogger("xrp_backtest")


@dataclass(frozen=True)
class Trade:
    side: str
    entry_time: object
    entry_price: float
    initial_stop: float
    exit_time: object
    exit_price: float
    profit_loss: float
    return_pct: float


@dataclass(frozen=True)
class OpenTrade:
    side: str
    entry_time: object
    entry_price: float
    initial_stop: float
    current_stop: float
    mark_time: object
    mark_price: float
    profit_loss: float
    return_pct: float


@dataclass
class _Position:
    side: str
    entry_time: object
    entry_price: float
    initial_stop: float
    stop: float


@dataclass(frozen=True)
class BacktestResult:
    bars: pd.DataFrame
    trades: list[Trade]
    total_return: float
    buy_hold_return: float
    max_drawdown: float
    wins: int
    open_trade: OpenTrade | None


def run_backtest(frame: pd.DataFrame) -> BacktestResult:
    """Replay signals in timestamp order and mark equity to the bar close."""
    if frame.empty:
        empty = frame.copy()
        empty["equity"] = []
        empty["buy_hold_equity"] = []
        return BacktestResult(empty, [], 0.0, 0.0, 0.0, 0, None)

    ordered = frame.sort_values("timestamp")
    realized = 1.0
    position: _Position | None = None
    trades: list[Trade] = []
    equity: list[float] = []
    first_close: float | None = None
    buy_hold: list[float] = []
    last_time: object = None

    for record in ordered.itertuples(index=False):
        opened = _required_price(record.open)
        close = _required_price(record.close)
        high = _required_price(record.high)
        low = _required_price(record.low)
        signal = str(record.trading_signal)
        if signal not in {BUY, SELL, HOLD}:
            raise ValueError(f"Unexpected trading signal: {signal}")

        stopped = False
        if position is not None:
            exit_price = _stop_exit_price(position, opened, high, low)
            if exit_price is not None:
                realized = _close(position, record.timestamp, exit_price, trades, realized)
                position = None
                stopped = True
            else:
                moved_stop = _span_price(record, position.side)
                if moved_stop is not None:
                    position.stop = moved_stop

        if position is None and not stopped:
            position = _open_position(signal, record.timestamp, close, record)

        marked = _mark(realized, position, close)
        equity.append(marked)
        if first_close is None:
            first_close = close
        buy_hold.append(close / first_close)
        last_time = record.timestamp

    result = ordered.copy()
    result["equity"] = equity
    result["buy_hold_equity"] = buy_hold
    drawdown = _max_drawdown(equity)
    wins = sum(1 for trade in trades if trade.profit_loss > 0)
    open_trade = None
    if position is not None and last_time is not None:
        mark_price = float(result["close"].iloc[-1])
        open_trade = OpenTrade(
            side=position.side,
            entry_time=position.entry_time,
            entry_price=position.entry_price,
            initial_stop=position.initial_stop,
            current_stop=position.stop,
            mark_time=last_time,
            mark_price=mark_price,
            profit_loss=_profit_loss(position.side, position.entry_price, mark_price),
            return_pct=_return_pct(position.side, position.entry_price, mark_price),
        )
    return BacktestResult(
        bars=result,
        trades=trades,
        total_return=equity[-1] - 1,
        buy_hold_return=buy_hold[-1] - 1,
        max_drawdown=drawdown,
        wins=wins,
        open_trade=open_trade,
    )


def _required_price(value: object) -> float:
    price = _optional_price(value)
    if price is None:
        raise ValueError("Backtest bar is missing a price")
    return price


def _optional_price(value: object) -> float | None:
    if pd.isna(value):
        return None
    return float(value)  # type: ignore[arg-type]


def _span_price(record: object, side: str) -> float | None:
    if side == BUY:
        return _optional_price(getattr(record, "senkou_a"))
    return _optional_price(getattr(record, "senkou_b"))


def _stop_exit_price(
    position: _Position,
    opened: float,
    high: float,
    low: float,
) -> float | None:
    """Return the fill when this bar reaches the stop already in force."""
    if position.side == BUY and low <= position.stop:
        if opened < position.stop:
            return opened
        return position.stop
    if position.side == SELL and high >= position.stop:
        if opened > position.stop:
            return opened
        return position.stop
    return None


def _open_position(
    signal: str,
    timestamp: object,
    close: float,
    record: object,
) -> _Position | None:
    if signal not in {BUY, SELL}:
        return None
    stop = _span_price(record, signal)
    if stop is None:
        return None
    return _Position(signal, timestamp, close, stop, stop)


def _profit_loss(side: str, entry_price: float, exit_price: float) -> float:
    if side == BUY:
        return exit_price - entry_price
    return entry_price - exit_price


def _return_pct(side: str, entry_price: float, exit_price: float) -> float:
    if entry_price == 0:
        raise ValueError("Cannot compute a return from an entry price of 0")
    return _profit_loss(side, entry_price, exit_price) / entry_price


def _close(
    position: _Position,
    timestamp: object,
    exit_price: float,
    trades: list[Trade],
    realized: float,
) -> float:
    trade_return = _return_pct(position.side, position.entry_price, exit_price)
    trades.append(
        Trade(
            side=position.side,
            entry_time=position.entry_time,
            entry_price=position.entry_price,
            initial_stop=position.initial_stop,
            exit_time=timestamp,
            exit_price=exit_price,
            profit_loss=_profit_loss(position.side, position.entry_price, exit_price),
            return_pct=trade_return,
        )
    )
    return realized * (1 + trade_return)


def _mark(realized: float, position: _Position | None, close: float) -> float:
    if position is None:
        return realized
    if position.entry_price == 0:
        raise ValueError("Cannot mark a position entered at 0")
    if position.side == BUY:
        return realized * (close / position.entry_price)
    return realized * (1 + (position.entry_price - close) / position.entry_price)


def _max_drawdown(equity: list[float]) -> float:
    peak = equity[0]
    worst = 0.0
    for value in equity:
        peak = max(peak, value)
        if peak:
            worst = min(worst, value / peak - 1)
    return worst


def log_backtest_summary(result: BacktestResult) -> None:
    closed = len(result.trades)
    LOGGER.info("Closed trades: %s", closed)
    LOGGER.info("Wins: %s", result.wins)
    if closed:
        LOGGER.info("Win rate: %.1f%%", 100 * result.wins / closed)
    LOGGER.info("Strategy return: %.2f%%", 100 * result.total_return)
    LOGGER.info("Buy and hold return: %.2f%%", 100 * result.buy_hold_return)
    LOGGER.info("Max drawdown: %.2f%%", 100 * result.max_drawdown)
    _log_trade_plan(result)


def _log_trade_plan(result: BacktestResult) -> None:
    """Log one entry, exit, and profit or loss line for every trade."""
    LOGGER.info("Trade plan. P/L is USD per 1 XRP.")
    if not result.trades and result.open_trade is None:
        LOGGER.info("No trades.")
        return

    for number, trade in enumerate(result.trades, start=1):
        LOGGER.info(
            "%s %s entry %s @ %.6f initial stop %.6f | exit %s @ %.6f | P/L %+.6f (%+.2f%%)",
            number,
            trade.side,
            trade.entry_time,
            trade.entry_price,
            trade.initial_stop,
            trade.exit_time,
            trade.exit_price,
            trade.profit_loss,
            100 * trade.return_pct,
        )

    closed_pnl = sum(trade.profit_loss for trade in result.trades)
    LOGGER.info("Closed P/L total: %+.6f", closed_pnl)

    open_trade = result.open_trade
    if open_trade is None:
        LOGGER.info("Open trade: none")
        return
    LOGGER.info(
        "OPEN %s entry %s @ %.6f initial stop %.6f | current stop %.6f | "
        "mark %s @ %.6f | unrealized P/L %+.6f (%+.2f%%)",
        open_trade.side,
        open_trade.entry_time,
        open_trade.entry_price,
        open_trade.initial_stop,
        open_trade.current_stop,
        open_trade.mark_time,
        open_trade.mark_price,
        open_trade.profit_loss,
        100 * open_trade.return_pct,
    )


def build_backtest_chart(result: BacktestResult) -> go.Figure:
    """Build price, signal, and equity charts for the backtest window."""
    bars = result.bars
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.08,
        row_heights=[0.65, 0.35],
        subplot_titles=("Price, cloud, and trades", "Growth of 1"),
    )
    fig.add_trace(
        go.Candlestick(
            x=bars["timestamp"],
            open=bars["open"],
            high=bars["high"],
            low=bars["low"],
            close=bars["close"],
            name="XRP/USD",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=bars["timestamp"],
            y=bars["senkou_a"],
            mode="lines",
            line={"width": 0},
            showlegend=False,
            hoverinfo="skip",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=bars["timestamp"],
            y=bars["senkou_b"],
            mode="lines",
            fill="tonexty",
            fillcolor="rgba(100, 100, 100, 0.20)",
            line={"width": 0},
            name="Ichimoku Cloud",
        ),
        row=1,
        col=1,
    )
    _add_trade_markers(fig, result.trades)
    fig.add_trace(
        go.Scatter(
            x=bars["timestamp"],
            y=bars["equity"],
            mode="lines",
            name="Strategy",
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=bars["timestamp"],
            y=bars["buy_hold_equity"],
            mode="lines",
            name="Buy and hold",
        ),
        row=2,
        col=1,
    )
    fig.update_layout(
        title="XRP/USD 15-Minute Signal Backtest",
        xaxis_rangeslider_visible=False,
        height=900,
        hovermode="x unified",
    )
    fig.update_yaxes(title_text="Price (USD)", row=1, col=1)
    fig.update_yaxes(title_text="Growth of 1", row=2, col=1)
    return fig


def create_backtest_chart(result: BacktestResult) -> None:
    """Open price, signal, and equity charts for the backtest window."""
    build_backtest_chart(result).show()


def _add_trade_markers(fig: go.Figure, trades: list[Trade]) -> None:
    if not trades:
        return
    entries_x = [trade.entry_time for trade in trades]
    entries_y = [trade.entry_price for trade in trades]
    exits_x = [trade.exit_time for trade in trades]
    exits_y = [trade.exit_price for trade in trades]
    entry_symbols = [
        "triangle-up" if trade.side == BUY else "triangle-down" for trade in trades
    ]
    entry_colors = ["#2ca02c" if trade.side == BUY else "#d62728" for trade in trades]
    fig.add_trace(
        go.Scatter(
            x=entries_x,
            y=entries_y,
            mode="markers",
            name="Entry",
            marker={"symbol": entry_symbols, "size": 9, "color": entry_colors},
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=exits_x,
            y=exits_y,
            mode="markers",
            name="Exit",
            marker={"symbol": "x", "size": 8, "color": "#1f77b4"},
        ),
        row=1,
        col=1,
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    LOGGER.info("Connecting to PostgreSQL...")
    frame = load_signals(load_db_config())
    if frame.empty:
        LOGGER.info("No joined XRP candles and indicators were found.")
        return
    result = run_backtest(frame)
    log_backtest_summary(result)
    LOGGER.info("Creating backtest chart...")
    create_backtest_chart(result)


if __name__ == "__main__":
    main()
