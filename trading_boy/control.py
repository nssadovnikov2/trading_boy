"""Состояние управления роботом: файл ``control.json``, который пишет пульт.

Пульт (``trading_boy serve``) коммитит файл в репозиторий, робот читает его на
каждом проходе. Отдельно от config.toml именно потому, что это *живые* настройки,
которые меняются кнопками, а не редактором:

- ``trading_enabled: false`` — автономный анализ и новые заявки остановлены;
  ручные команды закрытия позиций и снятия заявок остаются доступны;
- ``instruments`` — ``null`` означает «как в конфиге»; список ограничивает,
  чем роботу разрешено торговать.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import ConfigError, _normalize_instrument

logger = logging.getLogger(__name__)

CONTROL_VERSION = 1
CONTROL_PATH = Path("control.json")


@dataclass(frozen=True)
class ControlState:
    """Текущее управление роботом."""

    trading_enabled: bool = True
    instruments: tuple[str, ...] | None = None

    @property
    def instrument_list(self) -> tuple[str, ...] | None:
        """Нормализованный список или ``None``, если список не задан."""
        if self.instruments is None:
            return None
        return tuple(_normalize_instrument(item, "control.json") for item in self.instruments)


def load_control(path: Path) -> ControlState:
    """Читает ``control.json``. Нет файла или повреждён — управление по умолчанию
    (торговля разрешена, список как в конфиге): сломанный файл не должен
    останавливать робота."""
    if not path.exists():
        return ControlState()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return _from_dict(raw)
    except (OSError, ValueError, ConfigError) as exc:
        logger.warning("Файл управления %s не прочитан (%s) — беру настройки по умолчанию", path, exc)
        return ControlState()


def _from_dict(raw: Any) -> ControlState:
    if not isinstance(raw, dict):
        raise ConfigError("control.json: ожидается объект")
    unknown = sorted(set(raw) - {"version", "trading_enabled", "instruments"})
    if unknown:
        raise ConfigError(f"control.json: неизвестные ключи {', '.join(unknown)}")
    if raw.get("version", CONTROL_VERSION) != CONTROL_VERSION:
        raise ConfigError(f"control.json: неподдерживаемая версия {raw.get('version')!r}")
    trading_enabled = raw.get("trading_enabled", True)
    if not isinstance(trading_enabled, bool):
        raise ConfigError("control.json: trading_enabled должен быть true или false")
    instruments = raw.get("instruments", None)
    if instruments is not None:
        if not isinstance(instruments, list) or not all(isinstance(item, str) for item in instruments):
            raise ConfigError("control.json: instruments должен быть списком строк TICKER_CLASSCODE")
        if not instruments:
            raise ConfigError("control.json: пустой список instruments — используйте null, чтобы взять конфиг")
        # Нормализуем сразу: в состоянии не должно оказываться мусора,
        # который взорвётся позже, в движке.
        instruments = [_normalize_instrument(item, "control.json") for item in instruments]
    return ControlState(trading_enabled=trading_enabled, instruments=tuple(instruments) if instruments else None)


def save_control(control: ControlState, path: Path) -> None:
    """Записывает ``control.json`` атомарно: во временный файл, затем переименование."""
    payload = {
        "version": CONTROL_VERSION,
        "trading_enabled": control.trading_enabled,
        "instruments": list(control.instruments) if control.instruments is not None else None,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def update_control(path: Path, *, trading_enabled: bool | None = None, instruments: Any = None) -> ControlState:
    """Обновляет поля управления и сразу записывает. ``None`` — поле не меняется.

    Возвращает новое состояние. Проверки — до записи: пульт не должен уронить файл.
    """
    current = load_control(path)
    fields: dict[str, Any] = {}
    if trading_enabled is not None:
        if not isinstance(trading_enabled, bool):
            raise ConfigError("control.json: trading_enabled должен быть true или false")
        fields["trading_enabled"] = trading_enabled
    if instruments is not None:
        if not isinstance(instruments, list) or not all(isinstance(item, str) for item in instruments):
            raise ConfigError("control.json: instruments должен быть списком строк TICKER_CLASSCODE")
        # Пустой список от пульта означает «вернуть список из конфига».
        fields["instruments"] = None if not instruments else tuple(instruments)
    updated = _merge(current, fields)
    save_control(updated, path)
    return updated


def _merge(current: ControlState, fields: dict[str, Any]) -> ControlState:
    instruments = fields.get("instruments", current.instruments)
    if instruments is not None:
        # Валидация и нормализация до записи: пульт не должен уронить файл,
        # а в состоянии не должно быть невалидных тикеров.
        instruments = tuple(_normalize_instrument(item, "control.json") for item in instruments)
    return ControlState(
        trading_enabled=fields.get("trading_enabled", current.trading_enabled),
        instruments=instruments,
    )
