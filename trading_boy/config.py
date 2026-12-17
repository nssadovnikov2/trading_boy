"""Настройки робота: параметры в ``config.toml``, токены и id счёта в ``.env``."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from enum import Enum
from pathlib import Path
from typing import Any

from .risk import RiskLimits
from .strategy import SmaCrossStrategy


class ConfigError(ValueError):
    """Ошибка в настройках — с сообщением, понятным пользователю."""


class Mode(str, Enum):
    """Контур, с которым работает робот."""

    SANDBOX = "sandbox"
    REAL = "real"


DEFAULT_INTERVAL = "1 hour"
DEFAULT_INSTRUMENTS: tuple[str, ...] = ("SBER_TQBR",)

# Интервал свечей -> длительность. Ключи — те, что записываются в config.toml.
CANDLE_INTERVALS: dict[str, timedelta] = {
    "1 min": timedelta(minutes=1),
    "5 min": timedelta(minutes=5),
    "10 min": timedelta(minutes=10),
    "15 min": timedelta(minutes=15),
    "30 min": timedelta(minutes=30),
    "1 hour": timedelta(hours=1),
    "1 day": timedelta(days=1),
}

SANDBOX_TOKEN_ENV = "TBANK_SANDBOX_TOKEN"
REAL_TOKEN_ENV = "TBANK_REAL_TOKEN"
ACCOUNT_ID_ENV = "TBANK_ACCOUNT_ID"

MODE_TITLES = {
    Mode.SANDBOX: "ПЕСОЧНИЦА — виртуальные деньги",
    Mode.REAL: "БОЕВОЙ РЕЖИМ — РЕАЛЬНЫЕ ДЕНЬГИ",
}

# Ключи верхнего уровня в config.toml. Отличаются от имён полей AppConfig тем,
# что секция [risk] хранится в поле limits.
TOP_LEVEL_KEYS = frozenset(
    ("account_id", "candle_interval", "instruments", "log_file", "mode", "news", "risk", "sandbox", "state_path", "strategy")
)


@dataclass(frozen=True)
class StrategyConfig:
    fast_period: int = 20
    slow_period: int = 50

    def build(self) -> SmaCrossStrategy:
        return SmaCrossStrategy(self.fast_period, self.slow_period)


@dataclass(frozen=True)
class NewsConfig:
    """Новостной фильтр: негативный фон блокирует покупки."""

    enabled: bool = True
    window_hours: int = 24
    min_score: Decimal = Decimal("0.8")

    @property
    def window(self) -> timedelta:
        return timedelta(hours=self.window_hours)


@dataclass(frozen=True)
class SandboxConfig:
    pay_in_rub: Decimal = Decimal(100_000)
    account_name: str = "trading_boy"


@dataclass(frozen=True)
class AppConfig:
    mode: Mode = Mode.SANDBOX
    account_id: str = ""
    candle_interval: str = DEFAULT_INTERVAL
    instruments: tuple[str, ...] = DEFAULT_INSTRUMENTS
    limits: RiskLimits = RiskLimits()
    strategy: StrategyConfig = StrategyConfig()
    sandbox: SandboxConfig = SandboxConfig()
    news: NewsConfig = NewsConfig()
    state_path: Path = Path("state") / "state.json"
    log_file: Path | None = Path("logs") / "trading_boy.log"

    @property
    def interval(self) -> timedelta:
        return CANDLE_INTERVALS[self.candle_interval]


def load_config(path: Path | None = None) -> AppConfig:
    """Читает ``config.toml``. Если файла нет — настройки по умолчанию."""
    if path is None or not path.exists():
        return AppConfig()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Не удалось разобрать {path}: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"Не удалось прочитать {path}: {exc}") from exc
    return _from_toml(raw, path)


def _from_toml(raw: dict[str, Any], path: Path) -> AppConfig:
    where = str(path)
    _reject_unknown(raw, TOP_LEVEL_KEYS, where)

    mode = raw.get("mode", _default(AppConfig, "mode"))
    if mode not in ("sandbox", "real"):
        raise ConfigError(f'{where}: mode должен быть "sandbox" или "real", получено {mode!r}')

    interval = raw.get("candle_interval", DEFAULT_INTERVAL)
    if interval not in CANDLE_INTERVALS:
        allowed = ", ".join(CANDLE_INTERVALS)
        raise ConfigError(f"{where}: candle_interval должен быть одним из {allowed}, получено {interval!r}")

    raw_instruments = raw.get("instruments", list(DEFAULT_INSTRUMENTS))
    instruments = [
        _normalize_instrument(item, where) for item in _as_list(raw_instruments, f"{where}: instruments")
    ]
    if not instruments:
        raise ConfigError(f"{where}: instruments не может быть пустым")

    log_file = _as_str(raw.get("log_file", ""), f"{where}: log_file").strip()

    return AppConfig(
        mode=Mode(mode),
        account_id=_as_str(raw.get("account_id", ""), f"{where}: account_id").strip(),
        candle_interval=interval,
        instruments=tuple(instruments),
        limits=_load_risk(_section(raw, "risk", where, RiskLimits), where),
        strategy=_load_strategy(_section(raw, "strategy", where, StrategyConfig), where),
        sandbox=_load_sandbox(_section(raw, "sandbox", where, SandboxConfig), where),
        news=_load_news(_section(raw, "news", where, NewsConfig), where),
        state_path=Path(_as_str(raw.get("state_path", "state/state.json"), f"{where}: state_path")),
        log_file=Path(log_file) if log_file else None,
    )


def _default(cls: type, name: str) -> Any:
    return cls.__dataclass_fields__[name].default


def _reject_unknown(section: Mapping[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(section) - allowed)
    if unknown:
        raise ConfigError(
            f"{where}: неизвестные ключи {', '.join(unknown)}. Допустимы: {', '.join(sorted(allowed))}"
        )


def _section(raw: Mapping[str, Any], name: str, where: str, cls: type) -> dict[str, Any]:
    value = raw.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(f"{where}: {name} должен быть таблицей [{name}]")
    _reject_unknown(value, {field.name for field in fields(cls)}, f"{where}: [{name}]")
    return value


def _normalize_instrument(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{where}: инструмент задаётся строкой, получено {value!r}")
    ticker, separator, class_code = value.strip().partition("_")
    if not separator or not ticker or not class_code:
        raise ConfigError(
            f"{where}: инструмент задаётся как TICKER_CLASSCODE, например SBER_TQBR; получено {value!r}"
        )
    return f"{ticker.upper()}_{class_code.upper()}"


def _as_int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where}: ожидается целое число, получено {value!r}")
    return value


def _as_decimal(value: Any, where: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
        raise ConfigError(f"{where}: ожидается число, получено {value!r}")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        number = Decimal("NaN")
    if not number.is_finite():
        raise ConfigError(f"{where}: ожидается конечное число, получено {value!r}")
    return number


def _as_str(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{where}: ожидается строка, получено {value!r}")
    return value


def _as_bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{where}: ожидается true или false, получено {value!r}")
    return value


def _as_list(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise ConfigError(f"{where}: ожидается список, получено {value!r}")
    return value


def _load_strategy(section: Mapping[str, Any], where: str) -> StrategyConfig:
    where = f"{where}: [strategy]"
    config = StrategyConfig(
        fast_period=_as_int(section.get("fast_period", _default(StrategyConfig, "fast_period")), f"{where}: fast_period"),
        slow_period=_as_int(section.get("slow_period", _default(StrategyConfig, "slow_period")), f"{where}: slow_period"),
    )
    try:
        config.build()
    except ConfigError:
        raise
    except ValueError as exc:
        raise ConfigError(f"{where}: {exc}") from exc
    return config


def _load_risk(section: Mapping[str, Any], where: str) -> RiskLimits:
    where = f"{where}: [risk]"
    try:
        return RiskLimits(
            order_lots=_as_int(section.get("order_lots", _default(RiskLimits, "order_lots")), f"{where}: order_lots"),
            max_order_lots=_as_int(section.get("max_order_lots", _default(RiskLimits, "max_order_lots")), f"{where}: max_order_lots"),
            max_position_rub=_as_decimal(section.get("max_position_rub", _default(RiskLimits, "max_position_rub")), f"{where}: max_position_rub"),
        )
    except ConfigError:
        raise
    except ValueError as exc:
        raise ConfigError(f"{where}: {exc}") from exc


def _load_sandbox(section: Mapping[str, Any], where: str) -> SandboxConfig:
    where = f"{where}: [sandbox]"
    pay_in = _as_decimal(section.get("pay_in_rub", _default(SandboxConfig, "pay_in_rub")), f"{where}: pay_in_rub")
    if pay_in <= 0:
        raise ConfigError(f"{where}: pay_in_rub должен быть > 0, получено {pay_in}")
    name = _as_str(section.get("account_name", _default(SandboxConfig, "account_name")), f"{where}: account_name").strip()
    if not name:
        raise ConfigError(f"{where}: account_name не может быть пустым")
    return SandboxConfig(pay_in_rub=pay_in, account_name=name)


def _load_news(section: Mapping[str, Any], where: str) -> NewsConfig:
    where = f"{where}: [news]"
    config = NewsConfig(
        enabled=_as_bool(section.get("enabled", _default(NewsConfig, "enabled")), f"{where}: enabled"),
        window_hours=_as_int(section.get("window_hours", _default(NewsConfig, "window_hours")), f"{where}: window_hours"),
        min_score=_as_decimal(section.get("min_score", _default(NewsConfig, "min_score")), f"{where}: min_score"),
    )
    if config.window_hours < 1:
        raise ConfigError(f"{where}: window_hours должен быть >= 1, получено {config.window_hours}")
    if config.min_score <= 0:
        raise ConfigError(f"{where}: min_score должен быть > 0, получено {config.min_score}")
    return config


def parse_env_file(path: Path) -> dict[str, str]:
    """Читает ``.env``: строки ``KEY=VALUE``, комментарии с ``#``, кавычки необязательны."""
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        key, separator, value = line.partition("=")
        if not separator:
            continue
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            values[key] = value
    return values


class Secrets:
    """Токены и id счёта. Переменная окружения важнее значения из ``.env``."""

    def __init__(self, env_file: Path | None = None) -> None:
        self._file_values: dict[str, str] = {}
        if env_file is not None and env_file.exists():
            try:
                self._file_values = parse_env_file(env_file)
            except OSError as exc:
                raise ConfigError(f"Не удалось прочитать {env_file}: {exc}") from exc

    def get(self, name: str) -> str:
        value = os.environ.get(name)
        if value is None:
            value = self._file_values.get(name, "")
        return value.strip()


def resolve_mode(config: AppConfig, real_flag: bool) -> Mode:
    """Боевой контур включается только тремя вещами сразу: ``mode = "real"``, флаг ``--real``
    и (проверяется отдельно в :func:`resolve_token`) токен ``TBANK_REAL_TOKEN``."""
    if real_flag and config.mode is not Mode.REAL:
        raise ConfigError(
            'Флаг --real задан, но в config.toml mode не равен "real". '
            'Боевой режим включается только тремя вещами сразу: mode = "real", флаг --real и токен TBANK_REAL_TOKEN.'
        )
    if not real_flag and config.mode is Mode.REAL:
        raise ConfigError(
            'В config.toml задан mode = "real", но нет флага --real. '
            'Запустите команду с --real или верните mode = "sandbox".'
        )
    return config.mode


def resolve_token(secrets: Secrets, mode: Mode) -> str:
    name = SANDBOX_TOKEN_ENV if mode is Mode.SANDBOX else REAL_TOKEN_ENV
    token = secrets.get(name)
    if not token:
        raise ConfigError(f"Не задан токен {name}. Добавьте его в .env — образец в .env.example.")
    return token


def find_account_id(secrets: Secrets, config: AppConfig) -> str:
    """Id счёта, если он задан. В ``.env`` он важнее, чем в ``config.toml``. Может быть пустым."""
    return secrets.get(ACCOUNT_ID_ENV) or config.account_id.strip()


def resolve_account_id(secrets: Secrets, config: AppConfig) -> str:
    account_id = find_account_id(secrets, config)
    if not account_id:
        raise ConfigError(
            "Не задан id счёта. Для песочницы его печатает команда setup-sandbox; "
            f"запишите его в .env как {ACCOUNT_ID_ENV} или в config.toml как account_id."
        )
    return account_id


def set_env_value(path: Path, name: str, value: str) -> None:
    """Записывает ``name=value`` в файл ``.env``, не трогая остальные строки."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    assignment = f"{name}="
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith(assignment) or stripped.startswith(f"export {assignment}"):
            lines[index] = assignment + value
            break
    else:
        lines.append(assignment + value)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
