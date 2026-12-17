"""Стратегии: превращают историю свечей в сигнал."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from .indicators import sma
from .models import Candle, Signal, Side


class Strategy(Protocol):
    """Интерфейс стратегии: по закрытым свечам возвращает сигнал по последней."""

    name: str

    @property
    def min_candles(self) -> int:
        """Сколько свечей нужно стратегии, чтобы сигнал был обоснованным."""

    def decide(self, candles: Sequence[Candle]) -> Signal: ...


def resolve_action(signal: Signal, has_position: bool) -> Side | None:
    """Превращает сигнал в действие с учётом позиции.

    Робот торгует только в лонг: покупает, когда позиции нет, и продаёт только то, что есть.
    """
    if signal is Signal.BUY and not has_position:
        return Side.BUY
    if signal is Signal.SELL and has_position:
        return Side.SELL
    return None


class SmaCrossStrategy:
    """Пересечение быстрой и медленной простой скользящих средних по цене закрытия.

    Быстрая пересекла медленную снизу вверх — ``BUY``, сверху вниз — ``SELL``.
    Сигнал возникает только на той свече, где произошло пересечение.
    """

    name = "sma_cross"

    def __init__(self, fast_period: int = 20, slow_period: int = 50) -> None:
        if fast_period < 1:
            raise ValueError(f"fast_period должен быть >= 1, получено {fast_period}")
        if fast_period >= slow_period:
            raise ValueError(
                f"Должно быть fast_period < slow_period, получено fast={fast_period}, slow={slow_period}"
            )
        self.fast_period = fast_period
        self.slow_period = slow_period

    @property
    def min_candles(self) -> int:
        # Для пересечения нужны значения обеих средних на двух последних свечах.
        return self.slow_period + 1

    def decide(self, candles: Sequence[Candle]) -> Signal:
        closed = [candle for candle in candles if candle.is_complete]
        if len(closed) < self.min_candles:
            return Signal.HOLD
        closes = [candle.close for candle in closed]
        fast = sma(closes, self.fast_period)
        slow = sma(closes, self.slow_period)
        previous = fast[-2] - slow[-2]
        current = fast[-1] - slow[-1]
        if previous <= 0 < current:
            return Signal.BUY
        if previous >= 0 > current:
            return Signal.SELL
        return Signal.HOLD
