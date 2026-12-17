"""Отображение времени в журнале и выводе команд."""

from __future__ import annotations

from datetime import datetime


def local_time(moment: datetime | None) -> str:
    """Время в поясе компьютера: свечи и сессии приходят в UTC, а человек читает локальное."""
    if moment is None:
        return "—"
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")
