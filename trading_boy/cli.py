"""Командная строка робота: ``python -m trading_boy <команда> --help``."""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from t_tech.invest.grpc import Client
from t_tech.invest.exceptions import InvestError

from . import __version__
from .backtest import format_backtest_report, run_backtest
from .broker.api import TBankAPI
from .broker.client import make_client
from .broker.sandbox import SandboxAPI
from .config import (
    ACCOUNT_ID_ENV,
    MODE_TITLES,
    AppConfig,
    ConfigError,
    Mode,
    Secrets,
    find_account_id,
    load_config,
    resolve_account_id,
    resolve_mode,
    resolve_token,
    set_env_value,
)
from .control import CONTROL_PATH, ControlState, load_control
from .dashboard import build_dashboard_data, write_dashboard
from .engine import Engine
from .errors import EngineFatal, describe_api_error
from .formatting import local_time
from .logging_setup import setup_logging
from .models import Side
from .news_archive import ARCHIVE_PATH, archive_news
from .serve import run_server
from .session import is_tradable_status, short_status
from .state import BotState

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trading_boy",
        description="Торговый робот для T-Invest API Т-Банка. По умолчанию работает в песочнице.",
    )
    parser.add_argument("--version", action="version", version=f"trading_boy {__version__}")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config.toml"),
        help="файл настроек (по умолчанию config.toml; нет файла — настройки по умолчанию)",
    )
    parser.add_argument("--env", type=Path, default=Path(".env"), help="файл с токенами (по умолчанию .env)")
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        help="уровень журнала в консоли",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="КОМАНДА")

    setup = commands.add_parser("setup-sandbox", help="создать и пополнить виртуальный счёт в песочнице")
    setup.add_argument("--new", action="store_true", help="создать новый счёт, даже если старый ещё существует")
    setup.add_argument(
        "--yes", action="store_true", help="записать id счёта в файл с токенами без вопроса (для скриптов и CI)"
    )
    setup.set_defaults(handler=cmd_setup_sandbox)

    check = commands.add_parser("check", help="проверить токен и показать инструменты; ничего не торгует")
    _add_real_flag(check)
    check.set_defaults(handler=cmd_check)

    run = commands.add_parser("run", help="запустить робота")
    _add_real_flag(run)
    run.add_argument(
        "--dry-run", action="store_true", help="только писать в журнал, что робот сделал бы; заявки не выставляются"
    )
    run.add_argument("--once", action="store_true", help="сделать один проход и выйти")
    run.set_defaults(handler=cmd_run)

    status = commands.add_parser("status", help="показать портфель, позиции и активные заявки счёта")
    _add_real_flag(status)
    status.set_defaults(handler=cmd_status)

    export = commands.add_parser(
        "export-dashboard", help="выгрузить данные для дашборда в JSON; заявок нет"
    )
    _add_real_flag(export)
    export.add_argument(
        "--out", type=Path, default=Path("docs") / "data.json", help="куда записать JSON (по умолчанию docs/data.json)"
    )
    export.set_defaults(handler=cmd_export_dashboard)

    cancel = commands.add_parser("cancel-all", help="снять все активные заявки счёта")
    _add_real_flag(cancel)
    cancel.add_argument("--yes", "-y", action="store_true", help="не спрашивать подтверждение")
    cancel.set_defaults(handler=cmd_cancel_all)

    close = commands.add_parser("close-position", help="немедленно закрыть позицию по FIGI рыночной продажей")
    _add_real_flag(close)
    close.add_argument("figi", help="FIGI инструмента, позицию которого закрыть")
    close.set_defaults(handler=cmd_close_position)

    serve = commands.add_parser("serve", help="дашборд с пультом управления (локальный сервер)")
    serve.add_argument("--port", type=int, default=8765, help="порт (по умолчанию 8765)")
    serve.add_argument("--host", default="127.0.0.1", help="адрес (по умолчанию 127.0.0.1 — только этот компьютер)")
    serve.add_argument("--docs", type=Path, default=Path("docs"), help="папка дашборда (по умолчанию docs)")
    serve.set_defaults(handler=cmd_serve)

    backtest = commands.add_parser("backtest", help="прогон стратегии на исторических свечах; заявок нет")
    backtest.add_argument("--days", type=int, default=365, help="сколько дней истории взять (по умолчанию 365)")
    backtest.add_argument(
        "--cash", type=Decimal, default=Decimal(100_000), help="стартовый капитал в рублях (по умолчанию 100000)"
    )
    backtest.set_defaults(handler=cmd_backtest)
    return parser


def _add_real_flag(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--real",
        action="store_true",
        help="боевой контур. Работает только вместе с mode = \"real\" в config.toml и токеном TBANK_REAL_TOKEN",
    )


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
        secrets = Secrets(args.env)
        setup_logging(args.log_level, config.log_file)
        return args.handler(config, secrets, args)
    except (ConfigError, EngineFatal, InvestError) as exc:
        # stderr не буферизуется: сбрасываем stdout, чтобы ошибка не обогнала обычный вывод.
        sys.stdout.flush()
        if isinstance(exc, ConfigError):
            print(f"Ошибка настроек: {exc}", file=sys.stderr)
        elif isinstance(exc, EngineFatal):
            print(f"Робот остановлен: {exc}", file=sys.stderr)
        else:
            print(f"Ошибка T-Invest API: {describe_api_error(exc)}", file=sys.stderr)
        return 1 if isinstance(exc, InvestError) else 2
    except KeyboardInterrupt:
        print("\nОстановлен.", file=sys.stderr)
        return 130


# ------------------------------------------------------------------ команды


def cmd_setup_sandbox(config: AppConfig, secrets: Secrets, args: argparse.Namespace) -> int:
    if config.mode is Mode.REAL:
        raise ConfigError('setup-sandbox работает только в песочнице. Верните mode = "sandbox" в config.toml.')
    token = resolve_token(secrets, Mode.SANDBOX)
    known = find_account_id(secrets, config)
    with _client(token, Mode.SANDBOX, config) as services:
        sandbox = SandboxAPI(services)
        if known and not args.new:
            existing = next((item for item in sandbox.list_accounts() if item.id == known), None)
            if existing is not None:
                title = f" («{existing.name}»)" if existing.name else ""
                print(f"Виртуальный счёт уже есть: {known}{title}")
                print("Счёт хранится 3 месяца с даты последнего использования. Новый счёт: setup-sandbox --new")
                return 0
            print(f"Счёт {known} больше не существует — будет создан новый.")
        account_id = sandbox.open_account(config.sandbox.account_name)
        balance = sandbox.pay_in(account_id, config.sandbox.pay_in_rub)
    print(f"Создан виртуальный счёт: {account_id}")
    print(f"Баланс: {balance} RUB")
    if args.yes:
        set_env_value(args.env, ACCOUNT_ID_ENV, account_id)
        print(f"{ACCOUNT_ID_ENV} записан в {args.env}")
    else:
        _remember_account_id(args.env, account_id)
    return 0


def _remember_account_id(env_path: Path, account_id: str) -> None:
    print(f"Запишите id счёта в {env_path}: {ACCOUNT_ID_ENV}={account_id}")
    if not sys.stdin.isatty():
        return
    try:
        answer = input("Записать автоматически? [Y/n] ")
    except EOFError:
        return
    if answer.strip().lower() in ("", "y", "yes", "д", "да"):
        set_env_value(env_path, ACCOUNT_ID_ENV, account_id)
        print(f"Готово: {ACCOUNT_ID_ENV} записан в {env_path}")


def cmd_check(config: AppConfig, secrets: Secrets, args: argparse.Namespace) -> int:
    mode = resolve_mode(config, args.real)
    token = resolve_token(secrets, mode)
    print(f"trading_boy {__version__}")
    print(f"Контур: {MODE_TITLES[mode]}")
    with _client(token, mode, config) as services:
        api = TBankAPI(services)
        accounts = SandboxAPI(services).list_accounts() if mode is Mode.SANDBOX else api.list_accounts()
        print("Токен принят. Счета:")
        for account in accounts:
            print(f"  {account.id}  {account.name or '(без названия)'}  {account.type} / {account.status}")
        if not accounts:
            print("  (счетов нет — для песочницы выполните setup-sandbox)")

        for instrument_id in config.instruments:
            print()
            try:
                info = api.get_instrument(instrument_id)
                status = api.get_trading_status(info.instrument_id)
                candles = api.get_recent_candles(info.instrument_id, config.interval, 3, datetime.now(UTC))
            except InvestError as exc:
                print(f"{instrument_id}: ошибка — {describe_api_error(exc)}")
                continue
            print(f"{instrument_id}: {info.name} ({info.exchange}), FIGI {info.figi}")
            print(
                f"  лот: {info.lot}, шаг цены: {info.min_price_increment}, "
                f"валюта: {info.currency.upper()}, торговля через API: {'да' if info.api_trade_available else 'нет'}"
            )
            available = "принимаются" if is_tradable_status(status) else "не принимаются"
            print(f"  статус торгов: {short_status(status)}, рыночные заявки {available}")
            print(f"  последние свечи ({config.candle_interval}):")
            for candle in candles:
                state = "" if candle.is_complete else "  (не закрыта)"
                print(
                    f"    {local_time(candle.time)}  O {candle.open}  H {candle.high}  "
                    f"L {candle.low}  C {candle.close}  V {candle.volume}{state}"
                )
            if not candles:
                print("    нет данных")
    return 0


def apply_control(config: AppConfig, control: ControlState) -> AppConfig:
    """Настройки с учётом пульта: список инструментов из ``control.json`` замещает
    конфигурационный (пульт пишет полный список, которым разрешено торговать)."""
    if control.instrument_list is not None:
        return replace(config, instruments=control.instrument_list)
    return config


def cmd_run(config: AppConfig, secrets: Secrets, args: argparse.Namespace) -> int:
    mode = resolve_mode(config, args.real)
    token = resolve_token(secrets, mode)
    account_id = resolve_account_id(secrets, config)
    control = load_control(CONTROL_PATH)
    config = apply_control(config, control)
    state = BotState.load(config.state_path)
    with _client(token, mode, config) as services:
        engine = Engine(
            TBankAPI(services),
            config,
            state,
            account_id=account_id,
            mode=mode,
            dry_run=args.dry_run,
            trading_enabled=control.trading_enabled,
        )
        if args.once:
            engine.tick()
        else:
            engine.run()
    return 0


def close_position_operation(api: TBankAPI, account_id: str, figi: str) -> str:
    """Закрывает позицию по FIGI: снимает его активные заявки и продаёт остаток
    рыночной заявкой. Возвращает текст результата для пользователя."""
    position = api.get_positions(account_id).get(figi)
    if position is None:
        return f"Позиции {figi} нет — закрывать нечего."
    cancelled = sum(
        1 for order in api.get_orders(account_id) if order.instrument_id == figi and api_cancel(api, account_id, order.order_id)
    )
    order = api.post_order(account_id, figi, Side.SELL, position.lots, f"close-{uuid4()}")
    status = order.status.removeprefix("EXECUTION_REPORT_STATUS_")
    return (
        f"Позиция {figi} закрыта: продано {order.executed_lots} из {order.requested_lots} лот. "
        f"по цене {order.executed_price or '—'} ({status}); заявок снято: {cancelled}"
    )


def cmd_close_position(config: AppConfig, secrets: Secrets, args: argparse.Namespace) -> int:
    mode = resolve_mode(config, args.real)
    token = resolve_token(secrets, mode)
    account_id = resolve_account_id(secrets, config)
    with _client(token, mode, config) as services:
        print(close_position_operation(TBankAPI(services), account_id, args.figi))
    return 0


def api_cancel(api: TBankAPI, account_id: str, order_id: str) -> bool:
    """Снимает заявку, если сервис это умеет; команда закрытия не должна падать
    из-за одной неудачной отмены."""
    try:
        api.cancel_order(account_id, order_id)
        return True
    except InvestError as exc:
        print(f"Заявка {order_id[:8]} не снята: {describe_api_error(exc)}")
        return False


def cmd_serve(config: AppConfig, secrets: Secrets, args: argparse.Namespace) -> int:
    run_server(
        docs_dir=args.docs,
        control_path=CONTROL_PATH,
        host=args.host,
        port=args.port,
    )
    return 0


def cmd_status(config: AppConfig, secrets: Secrets, args: argparse.Namespace) -> int:
    mode = resolve_mode(config, args.real)
    token = resolve_token(secrets, mode)
    account_id = resolve_account_id(secrets, config)
    with _client(token, mode, config) as services:
        api = TBankAPI(services)
        snapshot = api.get_portfolio(account_id)
        # Позиции приходят с FIGI; своим инструментам возвращаем понятные тикеры.
        names = {api.get_instrument(instrument_id).figi: instrument_id for instrument_id in config.instruments}
    print(f"Счёт {account_id} — {MODE_TITLES[mode]}")
    if snapshot.total is not None:
        print(f"Стоимость портфеля: {snapshot.total.value} {snapshot.total.currency}")
    cash = ", ".join(f"{money.value} {money.currency}" for money in snapshot.cash)
    print(f"Деньги: {cash or '—'}")
    print("Позиции:")
    for position in snapshot.positions:
        name = names.get(position.instrument_id, position.instrument_id)
        print(f"  {name}: {position.lots} лот., средняя цена {position.average_price or '—'}")
    if not snapshot.positions:
        print("  —")
    print("Активные заявки:")
    for order in snapshot.active_orders:
        name = names.get(order.instrument_id, order.instrument_id)
        print(
            f"  {order.order_id[:8]}  {name}  {order.side.value}  "
            f"{order.executed_lots} из {order.requested_lots} лот.  "
            f"{order.status.removeprefix('EXECUTION_REPORT_STATUS_')}"
        )
    if not snapshot.active_orders:
        print("  —")
    _print_state(config)
    return 0


def _print_state(config: AppConfig) -> None:
    state = BotState.load(config.state_path)
    if not state.instruments:
        return
    print("Состояние робота:")
    for instrument_id, item in sorted(state.instruments.items()):
        signal = item.last_signal.value if item.last_signal else "—"
        action = f", {item.last_action}" if item.last_action else ""
        print(f"  {instrument_id}: последняя свеча {local_time(item.last_candle_time)}, сигнал {signal}{action}")


def cmd_export_dashboard(config: AppConfig, secrets: Secrets, args: argparse.Namespace) -> int:
    mode = resolve_mode(config, args.real)
    token = resolve_token(secrets, mode)
    account_id = resolve_account_id(secrets, config)
    control = load_control(CONTROL_PATH)
    config = apply_control(config, control)
    state = BotState.load(config.state_path)
    now = datetime.now(UTC)
    with _client(token, mode, config) as services:
        api = TBankAPI(services)
        # Архив новостей пополняется тем же проходом: он же — датасет для панели.
        archive = archive_news(api, ARCHIVE_PATH)
        data = build_dashboard_data(
            api, config, state, account_id=account_id, now=now, news=archive, control=control
        )
    write_dashboard(data, args.out)
    print(f"Дашборд: {args.out}, новостей в архиве: {len(archive)} (обновлено {local_time(now)})")
    return 0


def cmd_cancel_all(config: AppConfig, secrets: Secrets, args: argparse.Namespace) -> int:
    mode = resolve_mode(config, args.real)
    token = resolve_token(secrets, mode)
    account_id = resolve_account_id(secrets, config)
    if not args.yes:
        answer = input(f"Снять все активные заявки на счёте {account_id} ({MODE_TITLES[mode]})? [да/N] ")
        if answer.strip().lower() not in ("да", "y", "yes"):
            print("Отменено.")
            return 0
    with _client(token, mode, config) as services:
        cancelled = TBankAPI(services).cancel_all_orders(account_id)
    print(f"Снято заявок: {cancelled}")
    return 0


def cmd_backtest(config: AppConfig, secrets: Secrets, args: argparse.Namespace) -> int:
    if args.days < 2:
        raise ConfigError("--days должен быть не меньше 2")
    # Исторические свечи те же в обоих контурах, поэтому бэктест идёт через песочницу:
    # для него не нужен токен с доступом к реальной торговле.
    token = resolve_token(secrets, Mode.SANDBOX)
    now = datetime.now(UTC)
    with _client(token, Mode.SANDBOX, config) as services:
        api = TBankAPI(services)
        for instrument_id in config.instruments:
            info = api.get_instrument(instrument_id)
            candles = [
                candle
                for candle in api.iter_candles(
                    info.instrument_id, config.interval, now - timedelta(days=args.days), now
                )
                if candle.is_complete
            ]
            result = run_backtest(
                candles,
                config.strategy.build(),
                lot_size=info.lot,
                lots=config.limits.order_lots,
                initial_cash=args.cash,
            )
            print(format_backtest_report(instrument_id, info.name, candles, result, config.candle_interval))
            print()
    return 0


def _client(token: str, mode: Mode, config: AppConfig) -> Client:
    return make_client(token, mode)
