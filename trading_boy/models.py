"""Доменные модели робота.

Не зависят от SDK, чтобы индикаторы, стратегию и лимиты можно было проверять без биржи.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum


class Signal(str, Enum):
    """Сигнал стратегии по закрытой свече."""

    HOLD = "HOLD"
    BUY = "BUY"
    SELL = "SELL"


class Side(str, Enum):
    """Сторона заявки."""

    BUY = "BUY"
    SELL = "SELL"


@dataclass(frozen=True)
class Candle:
    """Свеча. Время — момент открытия свечи, в UTC."""

    time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int = 0
    is_complete: bool = True


@dataclass(frozen=True)
class InstrumentInfo:
    """Параметры инструмента, которые нужны для торговли."""

    ticker: str
    class_code: str
    figi: str
    name: str
    exchange: str
    lot: int
    min_price_increment: Decimal
    currency: str
    api_trade_available: bool

    @property
    def instrument_id(self) -> str:
        """Идентификатор вида ``TICKER_CLASSCODE``, который принимают методы API."""
        return f"{self.ticker}_{self.class_code}"


@dataclass(frozen=True)
class Position:
    """Позиция по инструменту в лотах. ``instrument_id`` здесь — FIGI инструмента."""

    instrument_id: str
    lots: int
    average_price: Decimal | None = None


@dataclass(frozen=True)
class Money:
    value: Decimal
    currency: str


@dataclass(frozen=True)
class OrderResult:
    """Результат выставления заявки."""

    order_id: str
    instrument_id: str
    side: Side
    requested_lots: int
    executed_lots: int
    executed_price: Decimal | None
    status: str
    message: str = ""


@dataclass(frozen=True)
class OrderInfo:
    """Заявка, известная брокеру."""

    order_id: str
    instrument_id: str
    side: Side
    requested_lots: int
    executed_lots: int
    status: str


@dataclass(frozen=True)
class BrokerAccount:
    """Счёт, известный брокеру."""

    id: str
    name: str
    type: str
    status: str


@dataclass(frozen=True)
class NewsItem:
    """Новость из ленты Т-Инвестиций. ``instruments`` — ``TICKER_CLASSCODE``."""

    id: int
    source: str
    title: str
    summary: str
    priority: bool
    time: datetime
    instruments: tuple[str, ...] = ()

    def overlaps(self, instrument_ids) -> bool:
        """Относится ли новость хотя бы к одному из ``instrument_ids``."""
        return any(instrument_id in self.instruments for instrument_id in instrument_ids)


@dataclass(frozen=True)
class PortfolioSnapshot:
    """Снимок счёта для команды ``status``."""

    positions: tuple[Position, ...]
    cash: tuple[Money, ...]
    active_orders: tuple[OrderInfo, ...]
    total: Money | None = None
