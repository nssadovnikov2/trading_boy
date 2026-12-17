"""Технические индикаторы."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal


def sma(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    """Простая скользящая средняя с окном ``period``.

    Возвращает список той же длины, что и ``values``: пока не накопилось ``period``
    значений, на месте стоит ``None``. Считается скользящей суммой без деления на каждом
    шаге, поэтому на ``Decimal`` результат точный.
    """
    if period < 1:
        raise ValueError(f"period должен быть >= 1, получено {period}")
    result: list[Decimal | None] = []
    window_sum = Decimal(0)
    for index, value in enumerate(values):
        window_sum += value
        if index >= period:
            window_sum -= values[index - period]
        result.append(window_sum / period if index >= period - 1 else None)
    return result
