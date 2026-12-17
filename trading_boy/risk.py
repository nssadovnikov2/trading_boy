"""Лимиты риска: последняя проверка перед каждой заявкой."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from .models import InstrumentInfo, Side


class RiskViolation(Exception):
    """Заявка не проходит по лимитам. В сообщении — причина."""


@dataclass(frozen=True)
class RiskLimits:
    order_lots: int = 1
    max_order_lots: int = 5
    max_position_rub: Decimal = Decimal(20_000)

    def __post_init__(self) -> None:
        if self.order_lots < 1:
            raise ValueError(f"order_lots должен быть >= 1, получено {self.order_lots}")
        if self.max_order_lots < self.order_lots:
            raise ValueError(
                f"max_order_lots ({self.max_order_lots}) не может быть меньше order_lots ({self.order_lots})"
            )
        if self.max_position_rub <= 0:
            raise ValueError(f"max_position_rub должен быть > 0, получено {self.max_position_rub}")


def resolve_order_lots(
    side: Side,
    requested_lots: int,
    instrument: InstrumentInfo,
    current_lots: int,
    price: Decimal,
    limits: RiskLimits,
) -> int:
    """Возвращает, сколько лотов можно выставить, или выбрасывает ``RiskViolation``.

    Покупка урезается до лимитов, продажа — до размера позиции: в шорт робот не выходит.
    ``price`` — цена одного инструмента в рублях, ``current_lots`` — сколько лотов уже есть.
    """
    if price <= 0:
        raise RiskViolation(f"Нет актуальной цены для {instrument.instrument_id}")
    if side is Side.SELL:
        lots = min(requested_lots, current_lots)
        if lots < 1:
            raise RiskViolation("Позиции нет — продавать нечего")
        return lots
    lot_price = price * instrument.lot
    current_value = lot_price * current_lots
    affordable = ((limits.max_position_rub - current_value) / lot_price).to_integral_value(
        rounding=ROUND_DOWN
    )
    lots = min(requested_lots, limits.max_order_lots, int(affordable))
    if lots < 1:
        raise RiskViolation(
            f"Лимит позиции {limits.max_position_rub} руб. уже достигнут для {instrument.instrument_id}"
        )
    return lots
