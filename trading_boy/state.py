"""Состояние робота на диске: какие свечи уже обработаны, какие заявки ставились."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .models import OrderResult, Signal

logger = logging.getLogger(__name__)

MAX_ORDERS_PER_INSTRUMENT = 50


@dataclass
class InstrumentState:
    last_candle_time: datetime | None = None
    last_signal: Signal | None = None
    last_action: str = ""
    orders: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class BotState:
    instruments: dict[str, InstrumentState] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> BotState:
        """Загружает состояние. Нет файла — чистое состояние."""
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            state = cls()
            for instrument_id, item in raw["instruments"].items():
                state.instruments[instrument_id] = InstrumentState(
                    last_candle_time=_parse_time(item.get("last_candle_time")),
                    last_signal=Signal(item["last_signal"]) if item.get("last_signal") else None,
                    last_action=item.get("last_action", ""),
                    orders=list(item.get("orders", []))[-MAX_ORDERS_PER_INSTRUMENT:],
                )
            return state
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # Повторная обработка свечи безопасна: у заявки предсказуемый order_id,
            # а позиция перед сделкой проверяется у брокера.
            logger.warning("Файл состояния %s не прочитан (%s) — робот начинает с чистого состояния", path, exc)
            return cls()

    def is_processed(self, instrument_id: str, candle_time: datetime) -> bool:
        """Обработана ли свеча ``candle_time`` или более поздняя."""
        state = self.instruments.get(instrument_id)
        return state is not None and state.last_candle_time is not None and candle_time <= state.last_candle_time

    def mark_processed(self, instrument_id: str, candle_time: datetime, signal: Signal, action: str) -> None:
        state = self._instrument(instrument_id)
        state.last_candle_time = candle_time
        state.last_signal = signal
        state.last_action = action

    def record_order(self, instrument_id: str, order: OrderResult, candle_time: datetime) -> None:
        state = self._instrument(instrument_id)
        state.orders.append(
            {
                "candle_time": candle_time.isoformat(),
                "time": datetime.now(UTC).isoformat(timespec="seconds"),
                "order_id": order.order_id,
                "side": order.side.value,
                "requested_lots": order.requested_lots,
                "executed_lots": order.executed_lots,
                "executed_price": str(order.executed_price) if order.executed_price is not None else None,
                "status": order.status,
            }
        )
        del state.orders[:-MAX_ORDERS_PER_INSTRUMENT]

    def save(self, path: Path) -> None:
        """Записывает состояние atomарно: во временный файл, затем переименование."""
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "instruments": {key: self._dump(state) for key, state in self.instruments.items()},
        }
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)

    def _instrument(self, instrument_id: str) -> InstrumentState:
        return self.instruments.setdefault(instrument_id, InstrumentState())

    @staticmethod
    def _dump(state: InstrumentState) -> dict[str, Any]:
        return {
            "last_candle_time": state.last_candle_time.isoformat() if state.last_candle_time else None,
            "last_signal": state.last_signal.value if state.last_signal else None,
            "last_action": state.last_action,
            "orders": state.orders,
        }


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    moment = datetime.fromisoformat(value)
    # Время в состоянии всегда в UTC; запись без зоны считаем UTC.
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment
