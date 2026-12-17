"""Общие помощники для тестов."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from trading_boy.models import Candle, InstrumentInfo

DEFAULT_START = datetime(2026, 1, 5, 10, tzinfo=UTC)


def make_candles(
    closes: list[float | str | Decimal],
    start: datetime = DEFAULT_START,
    step: timedelta = timedelta(hours=1),
) -> list[Candle]:
    """Строит ряд свечей по ценам закрытия; для тестов OHLC одинаковы."""
    candles = []
    for index, close in enumerate(closes):
        price = Decimal(str(close))
        candles.append(
            Candle(time=start + step * index, open=price, high=price, low=price, close=price)
        )
    return candles


def make_instrument(**overrides) -> InstrumentInfo:
    fields = {
        "ticker": "SBER",
        "class_code": "TQBR",
        "figi": "BBG004730ZJ9",
        "name": "Сбербанк",
        "exchange": "MOEX",
        "lot": 1,
        "min_price_increment": Decimal("0.01"),
        "currency": "RUB",
        "api_trade_available": True,
    }
    fields.update(overrides)
    return InstrumentInfo(**fields)
