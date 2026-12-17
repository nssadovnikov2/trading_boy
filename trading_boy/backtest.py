"""Проверка стратегии на исторических свечах."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from .formatting import local_time
from .models import Candle, Side
from .strategy import Strategy, resolve_action

# Комиссия песочницы: 0.05% от объёма сделки независимо от инструмента.
DEFAULT_COMMISSION = Decimal("0.0005")


@dataclass(frozen=True)
class Trade:
    side: Side
    lots: int
    price: Decimal
    time: datetime  # свеча, на открытии которой исполнена сделка
    signal_time: datetime  # свеча, на которой возник сигнал


@dataclass(frozen=True)
class BacktestResult:
    trades: tuple[Trade, ...]
    initial_cash: Decimal
    final_equity: Decimal
    max_drawdown: Decimal  # доля от максимума капитала, 0..1
    commission_paid: Decimal
    round_trips: int
    winning_round_trips: int

    @property
    def total_return(self) -> Decimal:
        return _change(self.final_equity, self.initial_cash)

    @property
    def win_rate(self) -> Decimal | None:
        if not self.round_trips:
            return None
        return Decimal(self.winning_round_trips) / self.round_trips


def run_backtest(
    candles: Sequence[Candle],
    strategy: Strategy,
    *,
    lot_size: int,
    lots: int,
    initial_cash: Decimal,
    commission: Decimal = DEFAULT_COMMISSION,
) -> BacktestResult:
    """Эмуляция торговли робота на истории.

    Та же логика, что в движке: только лонг, покупка ``lots`` лотами, продажа всей позиции.
    Заявка по сигналу свечи исполняется по цене открытия следующей свечи — как рыночная
    заявка сразу после закрытия свечи в реальной торговле.
    """
    cash = initial_cash
    held = 0
    open_cost = Decimal(0)
    peak = initial_cash
    max_drawdown = Decimal(0)
    commission_paid = Decimal(0)
    # (сторона, свеча с сигналом) — заявка, ожидающая открытия следующей свечи.
    pending: tuple[Side, datetime] | None = None
    trades: list[Trade] = []
    round_trips = 0
    winning_round_trips = 0
    window = strategy.min_candles

    for index, candle in enumerate(candles):
        if pending is not None:
            side, signal_time = pending
            if side is Side.BUY and held == 0:
                quantity = lots * lot_size
                cost = candle.open * quantity
                fee = cost * commission
                if cost + fee <= cash:
                    cash -= cost + fee
                    held = quantity
                    open_cost = cost + fee
                    commission_paid += fee
                    trades.append(Trade(Side.BUY, lots, candle.open, candle.time, signal_time))
            elif side is Side.SELL and held > 0:
                proceeds = candle.open * held
                fee = proceeds * commission
                cash += proceeds - fee
                commission_paid += fee
                trades.append(Trade(Side.SELL, held // lot_size, candle.open, candle.time, signal_time))
                round_trips += 1
                if proceeds - fee > open_cost:
                    winning_round_trips += 1
                held = 0
            pending = None

        # Сигнал по закрытию свечи — только на истории, известной в тот момент.
        side = resolve_action(
            strategy.decide(candles[max(0, index + 1 - window) : index + 1]), held > 0
        )
        if side is not None:
            pending = (side, candle.time)

        equity = cash + candle.close * held
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - equity) / peak)

    return BacktestResult(
        trades=tuple(trades),
        initial_cash=initial_cash,
        final_equity=cash + candles[-1].close * held if candles else cash,
        max_drawdown=max_drawdown,
        commission_paid=commission_paid,
        round_trips=round_trips,
        winning_round_trips=winning_round_trips,
    )


def buy_and_hold_return(candles: Sequence[Candle]) -> Decimal | None:
    """Доходность простого «купить в начале и держать» — ориентир для стратегии."""
    if not candles:
        return None
    return candles[-1].close / candles[0].open - 1


def format_change(value: Decimal | None) -> str:
    return "—" if value is None else f"{value:+.2%}"


def format_backtest_report(
    instrument_id: str,
    name: str,
    candles: Sequence[Candle],
    result: BacktestResult,
    interval_name: str,
    commission: Decimal = DEFAULT_COMMISSION,
) -> str:
    period = f"{local_time(candles[0].time)} — {local_time(candles[-1].time)}" if candles else "—"
    trades_line = f"  сделок:                    {len(result.trades)} (закрытых позиций: {result.round_trips})"
    if result.win_rate is not None:
        trades_line += f", прибыльных: {result.winning_round_trips} ({result.win_rate:.0%})"
    return "\n".join(
        [
            f"{instrument_id} — {name}: {len(candles)} закрытых свечей ({interval_name})",
            f"  период:                    {period}",
            trades_line,
            f"  результат стратегии:       {format_change(result.total_return)}",
            f"  купить и держать:          {format_change(buy_and_hold_return(candles))}",
            f"  максимальная просадка:     {result.max_drawdown:.2%}",
            f"  комиссии:                  {result.commission_paid:.2f} (ставка {commission:.3%})",
        ]
    )


def _change(value: Decimal, base: Decimal) -> Decimal:
    return value / base - 1 if base else Decimal(0)
