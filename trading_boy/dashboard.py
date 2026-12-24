"""Данные для дашборда: сборка словаря и запись JSON.

Дашборд — статическая страница (``docs/``), которая читает ``docs/data.json``.
Этот модуль собирает данные: тот же слой API, что у движка, плюс история из
файла состояния. Токен в данные не попадает.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__
from .broker.api import BrokerAPI
from .config import MODE_TITLES, AppConfig
from .control import ControlState
from .indicators import sma
from .models import Candle
from .news_archive import recent_news
from .state import BotState

# Сколько последних свечей показывать на графике.
CHART_CANDLES = 120
# Сколько сделок держать в данных по каждому инструменту.
CHART_TRADES = 50


def build_dashboard_data(
    api: BrokerAPI,
    config: AppConfig,
    state: BotState,
    *,
    account_id: str,
    now: datetime,
    news: list[dict[str, Any]] | None = None,
    control: ControlState | None = None,
) -> dict[str, Any]:
    """Собирает всё содержимое ``data.json``. Читает биржу и состояние, не пишет ничего.

    ``news`` — архив новостей (записи из :mod:`trading_boy.news_archive`); на панель
    попадают только новости по инструментам робота за настроенное окно.
    ``control`` — состояние пульта: страница показывает, разрешён ли вход в сделки.
    """
    strategy = config.strategy.build()
    snapshot = api.get_portfolio(account_id)
    available = api.list_instruments()
    instruments = []
    for instrument_id in config.instruments:
        info = api.get_instrument(instrument_id)
        # Беру с запасом на разгон медленной средней: на графике SMA валидны с первой свечи.
        candles = api.get_recent_candles(
            instrument_id, config.interval, CHART_CANDLES + strategy.slow_period, now
        )
        closes = [candle.close for candle in candles]
        tail = slice(-CHART_CANDLES, None) if len(candles) > CHART_CANDLES else slice(None)
        instrument_state = state.instruments.get(instrument_id)
        trades = [
            _trade(item) for item in (instrument_state.orders[-CHART_TRADES:] if instrument_state else [])
        ]
        instruments.append(
            {
                "id": instrument_id,
                "name": info.name,
                "figi": info.figi,
                "lot": info.lot,
                "currency": info.currency,
                "interval": config.candle_interval,
                "last_candle_time": _iso(candles[-1].time) if candles else None,
                "last_signal": instrument_state.last_signal.value if instrument_state and instrument_state.last_signal else None,
                "last_action": instrument_state.last_action if instrument_state else "",
                "candles": [_candle(candle) for candle in candles[tail]],
                "sma_fast": [_price(value) for value in sma(closes, strategy.fast_period)[tail]],
                "sma_slow": [_price(value) for value in sma(closes, strategy.slow_period)[tail]],
                "trades": trades,
            }
        )

    names = {item.instrument_id: item.name for item in available}
    history = sorted(
        (
            {"instrument_id": instrument_id, "instrument_name": names.get(instrument_id, instrument_id), **_trade(item)}
            for instrument_id, instrument_state in state.instruments.items()
            for item in instrument_state.orders
        ),
        key=lambda item: item["time"] or "",
        reverse=True,
    )

    return {
        "bot": "trading_boy",
        "version": __version__,
        "updated_at": _iso(now),
        "mode": config.mode.value,
        "mode_title": MODE_TITLES[config.mode],
        "account_id": account_id,
        "strategy": {"fast_period": strategy.fast_period, "slow_period": strategy.slow_period},
        "control": {
            "trading_enabled": control.trading_enabled if control else True,
            "instruments": list(control.instruments) if control and control.instruments is not None else None,
        },
        "portfolio": {
            "total": _money(snapshot.total.value, snapshot.total.currency)
            if snapshot.total is not None
            else None,
            "cash": [_money(money.value, money.currency) for money in snapshot.cash],
            "positions": [
                {
                    "instrument_id": position.instrument_id,
                    "lots": position.lots,
                    "average_price": str(position.average_price) if position.average_price else None,
                }
                for position in snapshot.positions
            ],
            "active_orders": [
                {
                    "order_id": order.order_id,
                    "instrument_id": order.instrument_id,
                    "side": order.side.value,
                    "requested_lots": order.requested_lots,
                    "executed_lots": order.executed_lots,
                    "status": order.status,
                }
                for order in snapshot.active_orders
            ],
            "trades_total": sum(len(item.orders) for item in state.instruments.values()),
        },
        "news": {
            "window_hours": config.news.window_hours,
            "items": recent_news(
                news or [], config.instruments, config.news.window_hours, now
            ),
        },
        "instruments": instruments,
        "available_instruments": [
            {"id": item.instrument_id, "name": item.name, "figi": item.figi, "currency": item.currency}
            for item in available
        ],
        "trade_history": history,
    }


def write_dashboard(data: dict[str, Any], path: Path) -> None:
    """Записывает JSON атомарно: во временный файл, затем переименование."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _candle(candle: Candle) -> dict[str, Any]:
    return {
        "t": _iso(candle.time),
        "o": str(candle.open),
        "h": str(candle.high),
        "l": str(candle.low),
        "c": str(candle.close),
        "v": candle.volume,
    }


def _trade(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "time": item.get("time"),
        "candle_time": item.get("candle_time"),
        "side": item.get("side"),
        "lots": item.get("requested_lots"),
        "executed_lots": item.get("executed_lots"),
        "price": item.get("executed_price"),
        "status": item.get("status"),
    }


def _money(value: Any, currency: str) -> dict[str, Any]:
    # API возвращает код валюты в нижнем регистре («rub»); для показа — RUB.
    return {"value": str(value), "currency": currency.upper()}


def _price(value: Any) -> str | None:
    return str(value) if value is not None else None


def _iso(moment: datetime) -> str:
    return moment.isoformat()
