"""Торговая сессия и статус инструмента: можно ли сейчас выставлять рыночную заявку."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime

# Статусы, в которых биржа принимает рыночные заявки. Остальные — аукционы открытия и
# закрытия, перерывы, торговля по выходным внутри брокера — робот пропускает.
# Значения совпадают с именами enum SecurityTradingStatus из API.
MARKET_ORDER_STATUSES = frozenset({"SECURITY_TRADING_STATUS_NORMAL_TRADING"})

_STATUS_PREFIX = "SECURITY_TRADING_STATUS_"


@dataclass(frozen=True)
class TradingDay:
    """Одна строка расписания торгов площадки. Время начала и конца — в UTC."""

    exchange: str
    day: date
    is_trading_day: bool
    start: datetime | None
    end: datetime | None


def is_tradable_status(status: str) -> bool:
    return status in MARKET_ORDER_STATUSES


def short_status(status: str) -> str:
    """``SECURITY_TRADING_STATUS_NORMAL_TRADING`` -> ``NORMAL_TRADING``."""
    return status.removeprefix(_STATUS_PREFIX)


def is_within_session(days: Iterable[TradingDay], now: datetime) -> bool:
    """Попадает ли момент ``now`` в одну из сессий расписания."""
    for day in days:
        if not day.is_trading_day or day.start is None or day.end is None:
            continue
        if day.start <= now <= day.end:
            return True
    return False


def next_session_open(days: Iterable[TradingDay], now: datetime) -> datetime | None:
    """Ближайшее начало сессии после момента ``now`` или ``None``, если оно не известно.

    Нужно, чтобы робот, проснувшийся на закрытой бирже, встал ещё и к её открытию —
    иначе при дневных свечах он ни разу не попал бы на открытие.
    """
    starts = [
        day.start for day in days if day.is_trading_day and day.start is not None and day.start > now
    ]
    return min(starts) if starts else None
