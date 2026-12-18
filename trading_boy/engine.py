"""Основной цикл робота: просыпается на границе свечи, решает и торгует."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from t_tech.invest.exceptions import InvestError

from . import __version__
from .broker.api import BrokerAPI
from .config import MODE_TITLES, AppConfig, Mode
from .errors import EngineFatal, describe_api_error, is_fatal
from .formatting import local_time
from .models import Candle, InstrumentInfo, Side, Signal
from .risk import RiskViolation, resolve_order_lots
from .sentiment import score_news
from .session import (
    TradingDay,
    is_tradable_status,
    next_session_open,
    short_status,
)
from .state import BotState
from .strategy import resolve_action

logger = logging.getLogger(__name__)

# Пространство имён для детерминированных id заявок. Важно только, чтобы оно не менялось:
# одна и та же свеча с тем же направлением всегда даёт один и тот же id.
ORDER_NAMESPACE = uuid.UUID("3f9a2c5e-8b1d-4e7a-9c60-5d2b7f4e1a33")

# Сколько пропущенных свечей максимум проигрывается после простоя.
MAX_CATCHUP_CANDLES = 500
# На сколько дней вперёд запрашивается расписание торгов.
SCHEDULE_HORIZON_DAYS = 7
# Пауза после границы свечи: закрытая свеча появляется в API не мгновенно.
WAKE_BUFFER = timedelta(seconds=15)


def build_order_id(instrument_id: str, candle_time: datetime, side: Side) -> str:
    """Id заявки для идемпотентности: определяется инструментом, свечой и направлением."""
    key = f"{instrument_id}|{candle_time.isoformat()}|{side.value}"
    return str(uuid.uuid5(ORDER_NAMESPACE, key))


def next_candle_boundary(now: datetime, interval: timedelta) -> datetime:
    """Ближайший момент после ``now``, кратный ``interval``."""
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    return epoch + ((now - epoch) // interval + 1) * interval


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Engine:
    """Один проход по инструментам — :meth:`tick`; постоянная работа — :meth:`run`."""

    def __init__(
        self,
        api: BrokerAPI,
        config: AppConfig,
        state: BotState,
        *,
        account_id: str,
        mode: Mode,
        dry_run: bool = False,
        trading_enabled: bool = True,
        clock: Callable[[], datetime] = _utcnow,
        sleep: Callable[[float], None] = time.sleep,
        wake_buffer: timedelta = WAKE_BUFFER,
    ) -> None:
        self._api = api
        self._config = config
        self._state = state
        self._account_id = account_id
        self._mode = mode
        self._dry_run = dry_run
        self._trading_enabled = trading_enabled
        self._clock = clock
        self._sleep = sleep
        self._wake_buffer = wake_buffer
        self._strategy = config.strategy.build()
        self._instruments: dict[str, InstrumentInfo] = {}
        # Расписание торгов по биржам: биржа -> (день, за который получено, дни).
        self._schedule: dict[str, tuple[date, list[TradingDay]]] = {}
        # Позиции счёта за текущий проход: FIGI -> позиция. Загружаются один раз за проход.
        self._positions: dict[str, int] | None = None

    def run(self) -> None:
        """Работает до остановки по Ctrl+C или до неисправимой ошибки."""
        self._log_startup()
        logger.info("Робот запущен. Остановка — Ctrl+C")
        while True:
            self.tick()
            now = self._clock()
            wake_at = self._next_wake(now)
            logger.debug("Следующее пробуждение: %s", local_time(wake_at))
            self._sleep(max(0.0, (wake_at - now).total_seconds()))

    def tick(self) -> None:
        """Обрабатывает каждый инструмент по последним закрытым свечам."""
        now = self._clock()
        self._positions = None
        for instrument_id in self._config.instruments:
            try:
                self._process(instrument_id, now)
            except RiskViolation as exc:
                logger.warning("%s: заявка не выставлена — %s", instrument_id, exc)
            except Exception as exc:
                if is_fatal(exc):
                    raise EngineFatal(describe_api_error(exc)) from exc
                # Один инструмент не должен останавливать остальные.
                logger.error(
                    "%s: ошибка при обработке, перехожу к следующему инструменту — %s",
                    instrument_id,
                    describe_api_error(exc),
                )
                logger.debug("Подробности ошибки", exc_info=True)
        self._state.save(self._config.state_path)

    # ------------------------------------------------------------------ обработка инструмента

    def _process(self, instrument_id: str, now: datetime) -> None:
        info = self._instrument(instrument_id)
        if not info.api_trade_available:
            logger.warning("%s: торговля через API недоступна — пропуск", instrument_id)
            return
        # Расписание — только для расчёта момента пробуждения. Можно ли торговать,
        # решает статус инструмента: он охватывает и вечернюю сессию, и особые
        # режимы, которых нет в окнах основной сессии расписания.
        self._trading_days(info.exchange, now)
        status = self._api.get_trading_status(info.instrument_id)
        if not is_tradable_status(status):
            logger.info(
                "%s: статус торгов %s, рыночные заявки не принимаются — пропуск",
                instrument_id,
                short_status(status),
            )
            return
        candles = self._api.get_recent_candles(
            info.instrument_id, self._config.interval, self._candle_count(instrument_id, now), now
        )
        if not candles:
            logger.warning("%s: нет закрытых свечей — пропуск", instrument_id)
            return
        fresh = self._fresh_candles(instrument_id, candles)
        if not fresh:
            logger.debug("%s: новых закрытых свечей нет", instrument_id)
            return
        self._act(instrument_id, info, candles, fresh)

    def _fresh_candles(self, instrument_id: str, candles: list[Candle]) -> list[Candle]:
        """Свечи, появившиеся с прошлой обработки. Для нового инструмента — только последняя:
        робот не покупает задним числом, а ждёт свежего сигнала."""
        state = self._state.instruments.get(instrument_id)
        if state is None or state.last_candle_time is None:
            return candles[-1:]
        return [candle for candle in candles if candle.time > state.last_candle_time]

    def _candle_count(self, instrument_id: str, now: datetime) -> int:
        """Сколько свечей запросить: история для стратегии плюс пропущенные после простоя."""
        state = self._state.instruments.get(instrument_id)
        base = self._strategy.min_candles
        if state is None or state.last_candle_time is None:
            return base
        # Свечи после последней обработанной вплоть до последней закрытой: текущая,
        # ещё не закрывшаяся свеча в счёт не идёт.
        missed = (now - state.last_candle_time) // self._config.interval - 1
        return base + min(max(missed, 0), MAX_CATCHUP_CANDLES)

    def _act(
        self, instrument_id: str, info: InstrumentInfo, candles: list[Candle], fresh: list[Candle]
    ) -> None:
        """Проигрывает новые свечи по очереди и приводит позицию к той, что сложилась бы,
        если бы робот торговал каждую из них. За пропуск — не больше одной сделки."""
        window = self._strategy.min_candles
        first_index = len(candles) - len(fresh)
        evaluated = [
            (self._strategy.decide(candles[max(0, index + 1 - window) : index + 1]), candles[index])
            for index in range(first_index, len(candles))
        ]
        last = candles[-1]
        if all(signal is Signal.HOLD for signal, _ in evaluated):
            self._state.mark_processed(instrument_id, last.time, Signal.HOLD, "")
            logger.debug("%s: свеча %s — без сигнала", instrument_id, local_time(last.time))
            return

        # Позиция нужна, только если сигнал был: лишний вызов API ради HOLD ни к чему.
        held = self._lots_held(info.figi)
        target_long = held > 0
        flips = []  # (сигнал, свеча) — только те, что изменили виртуальную позицию
        for signal, candle in evaluated:
            if resolve_action(signal, target_long) is not None:
                target_long = not target_long
                flips.append((signal, candle))

        last_signal, signal_candle = flips[-1] if flips else evaluated[-1]
        if not flips or target_long == (held > 0):
            action = (
                f"сигнал {last_signal.value} не подходит к позиции — без сделки"
                if not flips
                else "сигналы за пропущенные свечи взаимно погашены — без сделки"
            )
            self._state.mark_processed(instrument_id, last.time, last_signal, action)
            logger.info("%s: %s (новых свечей: %d)", instrument_id, action, len(fresh))
            return

        side = Side.BUY if target_long else Side.SELL
        if side is Side.BUY and not self._trading_enabled:
            action = "покупка запрещена с пульта (торговля остановлена)"
            self._state.mark_processed(instrument_id, last.time, last_signal, action)
            logger.warning("%s: %s — %s", instrument_id, action, signal_note)
            return
        if side is Side.BUY:
            reason = self._news_gate(instrument_id)
            if reason is not None:
                action = f"покупка отложена: {reason}"
                self._state.mark_processed(instrument_id, last.time, last_signal, action)
                logger.warning("%s: %s — %s", instrument_id, action, signal_note)
                return
        requested = self._config.limits.order_lots if side is Side.BUY else held
        lots = resolve_order_lots(side, requested, info, held, last.close, self._config.limits)
        order_id = build_order_id(instrument_id, last.time, side)
        what = f"{side.value} {lots} лот. по рынку (закрытие свечи {local_time(last.time)} — {last.close})"
        signal_note = f"сигнал {last_signal.value} по свече {local_time(signal_candle.time)}"
        if len(fresh) > 1:
            signal_note += f", догнано свечей: {len(fresh)}"

        if self._dry_run:
            self._state.mark_processed(instrument_id, last.time, last_signal, f"dry run: {what}")
            logger.info("%s: [dry run] %s — было бы: %s", instrument_id, signal_note, what)
            return

        order = self._api.post_order(self._account_id, info.figi, side, lots, order_id)
        self._state.record_order(instrument_id, order, last.time)
        status = order.status.removeprefix("EXECUTION_REPORT_STATUS_")
        self._state.mark_processed(instrument_id, last.time, last_signal, f"{side.value} {lots}: {status}")
        if order.executed_lots == order.requested_lots and order.executed_lots > 0:
            logger.info(
                "%s: %s → заявка %s исполнена: %d из %d лот. по цене %s",
                instrument_id,
                signal_note,
                order.order_id[:8],
                order.executed_lots,
                order.requested_lots,
                order.executed_price,
            )
        else:
            logger.warning(
                "%s: %s → заявка %s в статусе %s: исполнено %d из %d лот.%s",
                instrument_id,
                signal_note,
                order.order_id[:8],
                status,
                order.executed_lots,
                order.requested_lots,
                f" ({order.message})" if order.message else "",
            )

    # ------------------------------------------------------------------ данные с биржи

    def _news_gate(self, instrument_id: str) -> str | None:
        """Почему покупку надо отложить из-за новостей, или ``None``, если они не против.

        Негативный фон за окно блокирует только покупку: продажа работает всегда,
        и недоступность ленты новостей торговлю не останавливает. Важные по мнению
        брокера новости (``priority``) весят вдвое больше.
        """
        news_config = self._config.news
        if not news_config.enabled:
            return None
        try:
            news = self._api.get_news(news_config.window, (instrument_id,))
        except InvestError as exc:
            logger.warning(
                "%s: новости недоступны (%s) — фильтр пропущен",
                instrument_id,
                describe_api_error(exc),
            )
            return None
        total = sum(
            score_news(item.title, item.summary).value * (2.0 if item.priority else 1.0)
            for item in news
        )
        if total <= -float(news_config.min_score):
            return f"негативные новости за {news_config.window_hours} ч (счёт {total:.1f})"
        return None

    def _instrument(self, instrument_id: str) -> InstrumentInfo:
        info = self._instruments.get(instrument_id)
        if info is None:
            info = self._api.get_instrument(instrument_id)
            self._instruments[instrument_id] = info
        return info

    def _lots_held(self, figi: str) -> int:
        if self._positions is None:
            self._positions = {
                figi: position.lots for figi, position in self._api.get_positions(self._account_id).items()
            }
        return self._positions.get(figi, 0)

    def _trading_days(self, exchange: str, now: datetime) -> list[TradingDay]:
        cached = self._schedule.get(exchange)
        if cached is not None and cached[0] == now.date():
            return cached[1]
        first = now.date()
        days = self._api.get_trading_days(exchange, first, first + timedelta(days=SCHEDULE_HORIZON_DAYS))
        self._schedule[exchange] = (first, days)
        return days

    def _next_wake(self, now: datetime) -> datetime:
        """Следующее пробуждение: граница свечи или открытие сессии — что раньше."""
        wake_at = next_candle_boundary(now, self._config.interval) + self._wake_buffer
        for _, days in self._schedule.values():
            opens_at = next_session_open(days, now)
            if opens_at is not None:
                wake_at = min(wake_at, opens_at + self._wake_buffer)
        return wake_at

    def _log_startup(self) -> None:
        strategy = self._strategy
        limits = self._config.limits
        logger.info("=== trading_boy %s: %s ===", __version__, MODE_TITLES[self._mode])
        if self._dry_run:
            logger.info("Режим dry run: заявки не выставляются, робот только пишет в журнал, что сделал бы.")
        if not self._trading_enabled:
            logger.warning("Вход в сделки запрещён с пульта: покупок не будет, продажи работают.")
        logger.info("Счёт: %s", self._account_id)
        logger.info(
            "Инструменты: %s; свечи: %s",
            ", ".join(self._config.instruments),
            self._config.candle_interval,
        )
        logger.info(
            "Стратегия %s: быстрая %d, медленная %d",
            strategy.name,
            strategy.fast_period,
            strategy.slow_period,
        )
        logger.info(
            "Лимиты: покупка %d лот. (не больше %d за заявку), позиция не дороже %s руб.",
            limits.order_lots,
            limits.max_order_lots,
            limits.max_position_rub,
        )
