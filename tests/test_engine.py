import logging
import uuid
from collections import Counter
from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from grpc import StatusCode
from helpers import make_candles, make_instrument
from t_tech.invest.exceptions import RequestError, UnauthenticatedError

from trading_boy.config import AppConfig, Mode, NewsConfig, StrategyConfig
from trading_boy.engine import Engine, build_order_id, next_candle_boundary
from trading_boy.errors import EngineFatal
from trading_boy.models import NewsItem, OrderResult, Position, Side, Signal
from trading_boy.risk import RiskLimits
from trading_boy.session import TradingDay
from trading_boy.state import BotState

HOUR = timedelta(hours=1)
# Среда, 15 секунд после закрытия часовой свечи 11:00–12:00.
NOW = datetime(2026, 3, 4, 12, 0, 15, tzinfo=UTC)
# Время открытия этой свечи — последней закрытой на момент NOW.
LAST_CLOSED = NOW.replace(minute=0, second=0) - HOUR
FIGI = "BBG004730ZJ9"
LKOH_FIGI = "BBG004731354"
NORMAL = "SECURITY_TRADING_STATUS_NORMAL_TRADING"
CLOSED = "SECURITY_TRADING_STATUS_NOT_AVAILABLE_FOR_TRADING"
FLAT = [100] * 30
ENGINE_LOGGER = "trading_boy.engine"


def series(closes, last_time=LAST_CLOSED):
    """Ряд часовых свечей, заканчивающийся закрытой свечей с временем ``last_time``."""
    start = last_time - HOUR * (len(closes) - 1)
    return make_candles(closes, start=start)


class StopLoop(Exception):
    """Останавливает бесконечный цикл ``run`` в тестах."""


class FakeBroker:
    """Брокер без сети: реализует интерфейс BrokerAPI и считает обращения."""

    def __init__(self, *, candles=(), status=NORMAL, lots=0, session=(7, 18)):
        self.instruments = {"SBER_TQBR": make_instrument()}
        self.candles = {"SBER_TQBR": list(candles)}
        self.status = status
        self.lots = lots
        self.errors = {}  # instrument_id -> исключение при запросе статуса торгов
        self.orders = []  # (figi, side, lots, order_id)
        self.requested_counts = []
        self.calls = Counter()
        self.news = []
        self.news_error = None
        self.news_windows = []
        days = []
        for offset in (-1, 0, 1):
            day = NOW.date() + timedelta(days=offset)
            start = datetime(day.year, day.month, day.day, session[0], tzinfo=UTC)
            end = datetime(day.year, day.month, day.day, session[1], tzinfo=UTC)
            days.append(TradingDay("MOEX", day, True, start, end))
        self.days = days

    def get_instrument(self, instrument_id):
        self.calls["get_instrument"] += 1
        return self.instruments[instrument_id]

    def get_recent_candles(self, instrument_id, interval, count, to):
        self.calls["get_recent_candles"] += 1
        self.requested_counts.append(count)
        return [candle for candle in self.candles[instrument_id] if candle.time <= to][-count:]

    def get_trading_status(self, instrument_id):
        self.calls["get_trading_status"] += 1
        if instrument_id in self.errors:
            raise self.errors[instrument_id]
        return self.status

    def get_trading_days(self, exchange, first, last):
        self.calls["get_trading_days"] += 1
        return self.days

    def get_positions(self, account_id):
        self.calls["get_positions"] += 1
        if not self.lots:
            return {}
        return {
            info.figi: Position(instrument_id=info.figi, lots=self.lots)
            for info in self.instruments.values()
        }

    def post_order(self, account_id, figi, side, lots, order_id):
        self.calls["post_order"] += 1
        self.orders.append((figi, side, lots, order_id))
        return OrderResult(
            order_id="broker-" + order_id[:8],
            instrument_id=figi,
            side=side,
            requested_lots=lots,
            executed_lots=lots,
            executed_price=Decimal(1),
            status="EXECUTION_REPORT_STATUS_FILL",
        )

    def get_news(self, lookback, instrument_ids=()):
        self.calls["get_news"] += 1
        self.news_windows.append(lookback)
        if self.news_error is not None:
            raise self.news_error
        return [item for item in self.news if not instrument_ids or item.overlaps(instrument_ids)]


CONFIG_FIELDS = frozenset(field.name for field in fields(AppConfig))
ENGINE_KWARGS = {"account_id", "mode", "dry_run", "trading_enabled", "clock", "sleep", "wake_buffer"}


def make_engine(broker, tmp_path, state=None, **overrides):
    """Ключи, совпадающие с полями AppConfig, уходят в конфиг, остальные — в движок."""
    defaults = {
        "strategy": StrategyConfig(fast_period=5, slow_period=20),
        "limits": RiskLimits(order_lots=3, max_order_lots=5, max_position_rub=Decimal(10_000)),
        "state_path": tmp_path / "state.json",
    }
    config = replace(
        AppConfig(),
        **{**defaults, **{key: value for key, value in overrides.items() if key in CONFIG_FIELDS}},
    )
    engine_options = {
        "account_id": "acc-1",
        "mode": Mode.SANDBOX,
        "clock": lambda: NOW,
        **{key: value for key, value in overrides.items() if key in ENGINE_KWARGS},
    }
    return Engine(broker, config, state if state is not None else BotState(), **engine_options)


def sides(broker):
    return [side for _, side, _, _ in broker.orders]


def news_item(title, *, priority=False, instruments=("SBER_TQBR",)):
    """Новость для гейта: время не важно — за окно отвечает брокер, не движок."""
    return NewsItem(
        id=1,
        source="Лента",
        title=title,
        summary="",
        priority=priority,
        time=NOW,
        instruments=instruments,
    )


def test_cross_up_places_one_market_buy(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]))
    engine = make_engine(broker, tmp_path)
    engine.tick()
    assert broker.orders == [(FIGI, Side.BUY, 3, build_order_id("SBER_TQBR", LAST_CLOSED, Side.BUY))]
    assert broker.calls["get_positions"] == 1
    # Повторный проход по той же свече заявки не добавляет.
    engine.tick()
    assert len(broker.orders) == 1
    assert broker.calls["post_order"] == 1


def test_cross_down_with_position_sells_everything(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [50]), lots=4)
    make_engine(broker, tmp_path).tick()
    assert broker.orders == [(FIGI, Side.SELL, 4, build_order_id("SBER_TQBR", LAST_CLOSED, Side.SELL))]


def test_cross_up_is_ignored_when_already_holding(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]), lots=2)
    state = BotState()
    make_engine(broker, tmp_path, state).tick()
    assert broker.orders == []
    # Свеча всё равно отмечается обработанной, чтобы сигнал по ней не повторялся.
    assert state.is_processed("SBER_TQBR", LAST_CLOSED)
    assert "не подходит к позиции" in state.instruments["SBER_TQBR"].last_action


def test_no_signal_leaves_everything_alone(tmp_path):
    broker = FakeBroker(candles=series(FLAT))
    state = BotState()
    make_engine(broker, tmp_path, state).tick()
    assert broker.orders == []
    assert broker.calls["get_positions"] == 0
    assert state.instruments["SBER_TQBR"].last_signal is Signal.HOLD


def test_first_run_does_not_act_on_old_signals(tmp_path):
    # Пересечение было три свечи назад, на последней свече сигнала нет — задним числом не покупаем.
    broker = FakeBroker(candles=series(FLAT + [200] * 4))
    make_engine(broker, tmp_path).tick()
    assert broker.orders == []


def test_buy_is_cut_down_to_position_limit(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]))
    limits = RiskLimits(order_lots=3, max_order_lots=5, max_position_rub=Decimal(500))
    make_engine(broker, tmp_path, limits=limits).tick()
    assert [(side, lots) for _, side, lots, _ in broker.orders] == [(Side.BUY, 2)]


def test_closed_market_is_skipped_until_it_opens(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]), status=CLOSED)
    state = BotState()
    engine = make_engine(broker, tmp_path, state)
    engine.tick()
    assert broker.calls["get_recent_candles"] == 0
    assert broker.orders == []
    assert not state.is_processed("SBER_TQBR", LAST_CLOSED)
    # Сигнал не потерян: как только биржа открылась, свеча обрабатывается.
    broker.status = NORMAL
    engine.tick()
    assert sides(broker) == [Side.BUY]


def test_evening_session_is_processed_when_status_is_normal(tmp_path):
    # Основная сессия по расписанию уже закрыта, но биржа отвечает NORMAL_TRADING —
    # например, вечерняя сессия. Источник правды о торговле — статус, не расписание.
    broker = FakeBroker(candles=series(FLAT + [200]), session=(10, 11))
    make_engine(broker, tmp_path).tick()
    assert broker.calls["get_trading_status"] == 1
    assert sides(broker) == [Side.BUY]


def test_instrument_unavailable_for_api_trading_is_skipped(tmp_path, caplog):
    broker = FakeBroker(candles=series(FLAT + [200]))
    broker.instruments["SBER_TQBR"] = make_instrument(api_trade_available=False)
    with caplog.at_level(logging.WARNING, logger=ENGINE_LOGGER):
        make_engine(broker, tmp_path).tick()
    assert broker.orders == []
    assert broker.calls["get_trading_status"] == 0
    assert "недоступна" in caplog.text


def test_risk_limit_blocks_the_order_and_the_loop_goes_on(tmp_path, caplog):
    broker = FakeBroker()
    broker.instruments["LKOH_TQBR"] = make_instrument(ticker="LKOH", figi=LKOH_FIGI, name="Лукойл")
    broker.candles = {"SBER_TQBR": series(FLAT + [200]), "LKOH_TQBR": series(FLAT)}
    limits = RiskLimits(order_lots=3, max_order_lots=5, max_position_rub=Decimal(150))
    engine = make_engine(broker, tmp_path, instruments=("SBER_TQBR", "LKOH_TQBR"), limits=limits)
    with caplog.at_level(logging.WARNING, logger=ENGINE_LOGGER):
        engine.tick()
    assert broker.orders == []
    assert broker.calls["get_recent_candles"] == 2  # второй инструмент обработан
    assert "Лимит позиции 150 руб." in caplog.text


def test_broker_error_on_one_instrument_does_not_stop_others(tmp_path, caplog):
    broker = FakeBroker()
    broker.instruments["LKOH_TQBR"] = make_instrument(ticker="LKOH", figi=LKOH_FIGI, name="Лукойл")
    broker.candles = {"SBER_TQBR": series(FLAT), "LKOH_TQBR": series(FLAT + [200])}
    broker.errors["SBER_TQBR"] = RequestError(StatusCode.UNAVAILABLE, "соединение оборвалось", None)
    engine = make_engine(broker, tmp_path, instruments=("SBER_TQBR", "LKOH_TQBR"))
    with caplog.at_level(logging.ERROR, logger=ENGINE_LOGGER):
        engine.tick()
    assert sides(broker) == [Side.BUY]
    assert "UNAVAILABLE" in caplog.text
    assert broker.orders[0][0] == LKOH_FIGI


def test_invalid_token_stops_the_robot(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]))
    broker.errors["SBER_TQBR"] = UnauthenticatedError(StatusCode.UNAUTHENTICATED, "token invalid", None)
    with pytest.raises(EngineFatal, match="UNAUTHENTICATED"):
        make_engine(broker, tmp_path).tick()
    assert broker.orders == []


def test_dry_run_places_no_orders(tmp_path, caplog):
    broker = FakeBroker(candles=series(FLAT + [200]))
    state = BotState()
    with caplog.at_level(logging.INFO, logger=ENGINE_LOGGER):
        make_engine(broker, tmp_path, state, dry_run=True).tick()
    assert broker.orders == []
    assert broker.calls["post_order"] == 0
    assert "[dry run]" in caplog.text
    assert "BUY 3" in caplog.text
    assert state.instruments["SBER_TQBR"].last_action.startswith("dry run")


def test_positions_are_loaded_once_per_tick(tmp_path):
    broker = FakeBroker()
    broker.instruments["LKOH_TQBR"] = make_instrument(ticker="LKOH", figi=LKOH_FIGI, name="Лукойл")
    broker.candles = {"SBER_TQBR": series(FLAT + [200]), "LKOH_TQBR": series(FLAT + [200])}
    make_engine(broker, tmp_path, instruments=("SBER_TQBR", "LKOH_TQBR")).tick()
    assert broker.calls["get_positions"] == 1
    assert len(broker.orders) == 2


def test_restart_does_not_repeat_the_trade(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]))
    make_engine(broker, tmp_path).tick()
    # После перезапуска состояние читается с диска — та же свеча уже обработана.
    reloaded = BotState.load(tmp_path / "state.json")
    assert reloaded.is_processed("SBER_TQBR", LAST_CLOSED)
    make_engine(broker, tmp_path, reloaded).tick()
    assert len(broker.orders) == 1


def test_missed_candles_after_downtime_end_in_one_trade(tmp_path, caplog):
    # Пересечение случилось пять свечей назад, пока робот стоял. Догоняем одной покупкой.
    broker = FakeBroker(candles=series(FLAT + [200] * 5))
    state = BotState()
    state.mark_processed("SBER_TQBR", LAST_CLOSED - 5 * HOUR, Signal.HOLD, "")
    engine = make_engine(broker, tmp_path, state)
    with caplog.at_level(logging.INFO, logger=ENGINE_LOGGER):
        engine.tick()
    assert broker.orders == [(FIGI, Side.BUY, 3, build_order_id("SBER_TQBR", LAST_CLOSED, Side.BUY))]
    # История для стратегии плюс пять пропущенных свечей.
    assert broker.requested_counts == [26]
    assert "догнано свечей: 5" in caplog.text


def test_missed_sell_signal_closes_the_position(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200] * 5 + [50] * 3), lots=4)
    state = BotState()
    state.mark_processed("SBER_TQBR", LAST_CLOSED - 8 * HOUR, Signal.HOLD, "")
    make_engine(broker, tmp_path, state).tick()
    assert [(side, lots) for _, side, lots, _ in broker.orders] == [(Side.SELL, 4)]


def test_opposite_signals_in_missed_candles_cancel_out(tmp_path, caplog):
    broker = FakeBroker(candles=series(FLAT + [200] * 5 + [50] * 3))
    state = BotState()
    state.mark_processed("SBER_TQBR", LAST_CLOSED - 8 * HOUR, Signal.HOLD, "")
    with caplog.at_level(logging.INFO, logger=ENGINE_LOGGER):
        make_engine(broker, tmp_path, state).tick()
    assert broker.orders == []
    assert "взаимно погашены" in caplog.text


def test_negative_news_blocks_buy(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]))
    broker.news = [news_item("Чистый убыток и новые санкции")]
    state = BotState()
    make_engine(broker, tmp_path, state).tick()
    assert broker.orders == []
    assert "покупка отложена" in state.instruments["SBER_TQBR"].last_action
    # Свеча отмечена обработанной: этот сигнал не повторится, ждём следующего пересечения.
    assert state.is_processed("SBER_TQBR", LAST_CLOSED)


def test_neutral_news_does_not_block_buy(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]))
    broker.news = [news_item("Сбербанк провел заседание совета директоров")]
    make_engine(broker, tmp_path).tick()
    assert sides(broker) == [Side.BUY]


def test_sell_is_never_blocked_by_news(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [50]), lots=4)
    broker.news = [news_item("Чистый убыток и новые санкции")]
    make_engine(broker, tmp_path).tick()
    assert sides(broker) == [Side.SELL]


@pytest.mark.parametrize(("priority", "expected_orders"), [(False, 1), (True, 0)])
def test_priority_news_counts_double(tmp_path, priority, expected_orders):
    # «Трудности» — умеренный негатив (−0.7): порог −0.8 сам не пробивает,
    # а важная по версии брокера новость (×2) — пробивает.
    broker = FakeBroker(candles=series(FLAT + [200]))
    broker.news = [news_item("Трудности", priority=priority)]
    make_engine(broker, tmp_path).tick()
    assert len(broker.orders) == expected_orders


def test_news_gate_uses_the_configured_window(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]))
    make_engine(broker, tmp_path, news=NewsConfig(window_hours=5)).tick()
    assert broker.news_windows == [timedelta(hours=5)]
    assert sides(broker) == [Side.BUY]


def test_news_gate_can_be_disabled(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]))
    broker.news = [news_item("Чистый убыток и новые санкции")]
    make_engine(broker, tmp_path, news=NewsConfig(enabled=False)).tick()
    assert sides(broker) == [Side.BUY]
    assert broker.calls["get_news"] == 0


def test_trading_disabled_from_pult_blocks_buy_only(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]))
    state = BotState()
    make_engine(broker, tmp_path, state, trading_enabled=False).tick()
    assert broker.orders == []
    assert "с пульта" in state.instruments["SBER_TQBR"].last_action
    assert state.is_processed("SBER_TQBR", LAST_CLOSED)  # сигнал не повторится

    # Продажа при выключенной торговле работает: закрыть позицию можно всегда.
    seller = FakeBroker(candles=series(FLAT + [50]), lots=4)
    make_engine(seller, tmp_path, trading_enabled=False).tick()
    assert sides(seller) == [Side.SELL]


def test_trading_enabled_by_default(tmp_path):
    broker = FakeBroker(candles=series(FLAT + [200]))
    make_engine(broker, tmp_path).tick()
    assert sides(broker) == [Side.BUY]


def test_news_api_error_does_not_stop_trading(tmp_path, caplog):
    broker = FakeBroker(candles=series(FLAT + [200]))
    broker.news_error = RequestError(StatusCode.UNAVAILABLE, "новости недоступны", None)
    with caplog.at_level(logging.WARNING, logger=ENGINE_LOGGER):
        make_engine(broker, tmp_path).tick()
    assert sides(broker) == [Side.BUY]
    assert "новости недоступны" in caplog.text


def test_next_candle_boundary():
    assert next_candle_boundary(datetime(2026, 3, 4, 12, 30, tzinfo=UTC), HOUR) == datetime(
        2026, 3, 4, 13, 0, tzinfo=UTC
    )
    assert next_candle_boundary(datetime(2026, 3, 4, 13, 0, tzinfo=UTC), HOUR) == datetime(
        2026, 3, 4, 14, 0, tzinfo=UTC
    )


def test_order_id_is_deterministic_and_is_a_uid():
    first = build_order_id("SBER_TQBR", LAST_CLOSED, Side.BUY)
    assert first == build_order_id("SBER_TQBR", LAST_CLOSED, Side.BUY)
    assert first != build_order_id("SBER_TQBR", LAST_CLOSED, Side.SELL)
    assert first != build_order_id("SBER_TQBR", LAST_CLOSED - HOUR, Side.BUY)
    assert uuid.UUID(first).version == 5
    assert len(first) == 36


def test_run_sleeps_until_next_candle(tmp_path):
    broker = FakeBroker(candles=series(FLAT))
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        raise StopLoop

    engine = make_engine(
        broker, tmp_path, sleep=fake_sleep, clock=lambda: NOW.replace(minute=10, second=0)
    )
    with pytest.raises(StopLoop):
        engine.run()
    assert sleeps == [3015.0]  # до 13:00:15 — границы свечи плюс 15 секунд


def test_run_wakes_at_session_open_when_market_is_closed(tmp_path):
    # 05:00, биржа закрыта. Ближайшая граница дневной свечи — полночь, но робот должен
    # встать к открытию сессии сегодня в 07:00: иначе он ни разу не попадёт на открытие рынка.
    broker = FakeBroker(candles=series(FLAT), status=CLOSED)
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        raise StopLoop

    clock_now = datetime(2026, 3, 4, 5, 0, 15, tzinfo=UTC)
    engine = make_engine(broker, tmp_path, candle_interval="1 day", clock=lambda: clock_now, sleep=fake_sleep)
    with pytest.raises(StopLoop):
        engine.run()
    assert sleeps == [7200.0]  # до 07:00:15
    assert broker.calls["get_recent_candles"] == 0
