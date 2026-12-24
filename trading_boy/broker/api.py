"""Обёртка над SDK T-Invest API: переводит ответы брокера в модели робота.

Единственное место, где робот говорит с биржей. В тестах вместо ``TBankAPI``
подставляется фейк с тем же интерфейсом ``BrokerAPI``.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol

from t_tech.invest.grpc import (
    CandleInterval,
    CancelOrderRequest,
    GetCandlesRequest,
    GetOrdersRequest,
    GetTradingStatusRequest,
    InstrumentIdType,
    InstrumentRequest,
    InstrumentStatus,
    MoneyValue,
    InstrumentsRequest,
    OrderDirection,
    OrderType,
    PostOrderRequest,
    PortfolioRequest,
    TradingSchedulesRequest,
)
from t_tech.invest.grpc import NewsRequest as SdkNewsRequest
from t_tech.invest.utils import MAX_INTERVALS, get_intervals

from ..models import (
    BrokerAccount,
    Candle,
    InstrumentInfo,
    Money,
    NewsItem,
    OrderInfo,
    OrderResult,
    PortfolioSnapshot,
    Position,
    Side,
)
from ..session import TradingDay

# Документированный максимум параметра limit для интервалов, которые поддерживает робот.
# Окно из MAX_INTERVALS всегда содержит меньше свечей, чем этот максимум, поэтому ответ
# в пределах одного окна не обрезается — и не важно, с какого конца биржа обрезала бы.
MAX_COUNT = {
    CandleInterval.CANDLE_INTERVAL_1_MIN: 2400,
    CandleInterval.CANDLE_INTERVAL_5_MIN: 2400,
    CandleInterval.CANDLE_INTERVAL_10_MIN: 1200,
    CandleInterval.CANDLE_INTERVAL_15_MIN: 2400,
    CandleInterval.CANDLE_INTERVAL_30_MIN: 1200,
    CandleInterval.CANDLE_INTERVAL_HOUR: 2400,
    CandleInterval.CANDLE_INTERVAL_DAY: 2400,
}

# Длительность свечи -> интервал API. Ключи те же, что в config.CANDLE_INTERVALS.
API_INTERVALS: dict[timedelta, CandleInterval] = {
    timedelta(minutes=1): CandleInterval.CANDLE_INTERVAL_1_MIN,
    timedelta(minutes=5): CandleInterval.CANDLE_INTERVAL_5_MIN,
    timedelta(minutes=10): CandleInterval.CANDLE_INTERVAL_10_MIN,
    timedelta(minutes=15): CandleInterval.CANDLE_INTERVAL_15_MIN,
    timedelta(minutes=30): CandleInterval.CANDLE_INTERVAL_30_MIN,
    timedelta(hours=1): CandleInterval.CANDLE_INTERVAL_HOUR,
    timedelta(days=1): CandleInterval.CANDLE_INTERVAL_DAY,
}

# Сколько окон назад уходим в поисках свечей, прежде чем признать, что истории не хватает.
MAX_WINDOWS = 12
# Сколько страниц новостей максимум читаем за один раз.
MAX_NEWS_PAGES = 10
# Сколько новостей запрашиваем за страницу.
NEWS_PAGE_SIZE = 1000

_SIDES = {
    Side.BUY: OrderDirection.ORDER_DIRECTION_BUY,
    Side.SELL: OrderDirection.ORDER_DIRECTION_SELL,
}
_SIDE_BY_API = {api: side for side, api in _SIDES.items()}

# Статусы заявок, которые ещё активны и которые имеет смысл снимать.
ACTIVE_ORDER_STATUSES = frozenset(
    {"EXECUTION_REPORT_STATUS_NEW", "EXECUTION_REPORT_STATUS_PARTIALLYFILL"}
)

_NANO = Decimal(1_000_000_000)


class BrokerAPI(Protocol):
    """Что роботу нужно от брокера."""

    def get_instrument(self, instrument_id: str) -> InstrumentInfo: ...

    def list_instruments(self) -> list[InstrumentInfo]: ...

    def get_recent_candles(
        self, instrument_id: str, interval: timedelta, count: int, to: datetime
    ) -> list[Candle]: ...

    def iter_candles(
        self, instrument_id: str, interval: timedelta, from_: datetime, to: datetime
    ) -> Iterator[Candle]: ...

    def get_trading_status(self, instrument_id: str) -> str: ...

    def get_trading_days(self, exchange: str, first: date, last: date) -> list[TradingDay]: ...

    def get_positions(self, account_id: str) -> dict[str, Position]: ...

    def get_portfolio(self, account_id: str) -> PortfolioSnapshot: ...

    def post_order(
        self, account_id: str, figi: str, side: Side, lots: int, order_id: str
    ) -> OrderResult: ...

    def get_orders(self, account_id: str) -> list[OrderInfo]: ...

    def cancel_all_orders(self, account_id: str) -> int: ...

    def list_accounts(self) -> list[BrokerAccount]: ...

    def get_news(self, lookback: timedelta, instrument_ids: tuple[str, ...]) -> list[NewsItem]: ...


class TBankAPI:
    """Реализация ``BrokerAPI`` поверх ``Services`` из ``t_tech.invest.grpc.Client``.

    Методы SDK принимают один позиционный request-dataclass, ответы — dataclass-объекты.
    """

    def __init__(self, services: Any) -> None:
        self._services = services

    def get_instrument(self, instrument_id: str) -> InstrumentInfo:
        ticker, class_code = instrument_id.split("_", 1)
        response = self._services.instruments.get_instrument_by(
            InstrumentRequest(
                id_type=InstrumentIdType.INSTRUMENT_ID_TYPE_TICKER,
                class_code=class_code,
                id=ticker,
            )
        )
        return _to_instrument(response.instrument)

    def list_instruments(self) -> list[InstrumentInfo]:
        request = {"instrument_status": InstrumentStatus.INSTRUMENT_STATUS_BASE}
        responses = (
            self._services.instruments.shares(InstrumentsRequest(**request)),
            self._services.instruments.etfs(InstrumentsRequest(**request)),
        )
        items = [
            item
            for response in responses
            for item in response.instruments
            if item.api_trade_available_flag and item.ticker and item.class_code
        ]
        return sorted((_to_instrument(item) for item in items), key=lambda item: item.instrument_id)

    def get_recent_candles(
        self, instrument_id: str, interval: timedelta, count: int, to: datetime
    ) -> list[Candle]:
        """Последние ``count`` закрытых свечей до момента ``to``.

        Идёт назад окнами из ``MAX_INTERVALS``, пока не наберётся достаточно закрытых свечей.
        """
        api_interval = API_INTERVALS[interval]
        window = MAX_INTERVALS[api_interval]
        limit = MAX_COUNT[api_interval]
        closed: list[Candle] = []
        window_end = to
        empty_windows = 0
        for _ in range(MAX_WINDOWS):
            candles = self._fetch_candles(
                instrument_id, api_interval, window_end - window, window_end, limit
            )
            empty_windows = empty_windows + 1 if not candles else 0
            closed = [candle for candle in candles if candle.is_complete] + closed
            window_end -= window
            if len(closed) >= count or empty_windows >= 2:
                break
        return closed[-count:]

    def iter_candles(
        self, instrument_id: str, interval: timedelta, from_: datetime, to: datetime
    ) -> Iterator[Candle]:
        """Все свечи за период, окно за окном, по возрастанию времени. Для бэктеста."""
        api_interval = API_INTERVALS[interval]
        limit = MAX_COUNT[api_interval]
        last_time: datetime | None = None
        for window_from, window_to in get_intervals(api_interval, from_, to):
            for candle in self._fetch_candles(
                instrument_id, api_interval, window_from, window_to, limit
            ):
                if last_time is None or candle.time > last_time:
                    yield candle
                    last_time = candle.time

    def _fetch_candles(
        self,
        instrument_id: str,
        api_interval: CandleInterval,
        from_: datetime,
        to: datetime,
        limit: int,
    ) -> list[Candle]:
        response = self._services.market_data.get_candles(
            GetCandlesRequest(
                instrument_id=instrument_id,
                from_=from_,
                to=to,
                interval=api_interval,
                limit=limit,
            )
        )
        return [_to_candle(item) for item in response.candles]

    def get_trading_status(self, instrument_id: str) -> str:
        response = self._services.market_data.get_trading_status(
            GetTradingStatusRequest(instrument_id=instrument_id)
        )
        return response.trading_status.name

    def get_trading_days(self, exchange: str, first: date, last: date) -> list[TradingDay]:
        from_ = datetime(first.year, first.month, first.day, tzinfo=UTC)
        to = datetime(last.year, last.month, last.day, tzinfo=UTC) + timedelta(days=1)
        response = self._services.instruments.trading_schedules(
            TradingSchedulesRequest(exchange=exchange, from_=from_, to=to)
        )
        days = []
        for schedule in response.exchanges:
            if schedule.exchange != exchange:
                continue
            for item in schedule.days:
                days.append(
                    TradingDay(
                        exchange=exchange,
                        day=item.date.date(),
                        is_trading_day=bool(item.is_trading_day),
                        start=_utc(item.start_time),
                        end=_utc(item.end_time),
                    )
                )
        return days

    def get_news(self, lookback: timedelta, instrument_ids: tuple[str, ...] = ()) -> list[NewsItem]:
        """Новости за последние ``lookback``, отфильтрованные по ``instrument_ids``.

        Лента общая: инструмент — признак у самой новости, а не фильтр запроса.
        Читает страницами, пока есть свежие новости в окне; если страница целиком
        ушла за окно (лента идёт от свежих к старым), дальше читать незачем.
        """
        wanted = set(instrument_ids)
        since = _utc_now() - lookback
        items: dict[int, NewsItem] = {}
        cursor: int | None = None
        for _ in range(MAX_NEWS_PAGES):
            response = self._services.instruments.news(
                SdkNewsRequest(cursor=cursor, limit=NEWS_PAGE_SIZE)
            )
            fresh_seen = False
            for raw in response.items:
                news = _to_news(raw)
                if news.time >= since:
                    items[news.id] = news
                    fresh_seen = True
            if not response.has_next or not fresh_seen:
                break
            cursor = response.next_cursor
        return _filtered_news(items, wanted)

    def get_positions(self, account_id: str) -> dict[str, Position]:
        """Открытые позиции счёта: FIGI -> позиция. Валютные остатки (сами рубли и
        валюта на счёте) не считаются позицией: они и так видны как деньги портфеля."""
        response = self._services.operations.get_portfolio(PortfolioRequest(account_id=account_id))
        positions: dict[str, Position] = {}
        for item in response.positions:
            if "currency" in str(item.instrument_type).lower():
                continue
            lots = _lots(item.quantity_lots)
            if lots == 0:
                continue
            positions[item.figi] = Position(
                instrument_id=item.figi,
                lots=lots,
                average_price=_nonzero(to_decimal(item.average_position_price)),
            )
        return positions

    def get_portfolio(self, account_id: str) -> PortfolioSnapshot:
        response = self._services.operations.get_portfolio(PortfolioRequest(account_id=account_id))
        positions = self.get_positions(account_id)
        total = to_decimal(response.total_amount_portfolio)
        cash = to_decimal(response.total_amount_currencies)
        return PortfolioSnapshot(
            positions=tuple(sorted(positions.values(), key=lambda p: p.instrument_id)),
            cash=(Money(cash, response.total_amount_currencies.currency),) if cash else (),
            active_orders=tuple(self.get_orders(account_id)),
            total=Money(total, response.total_amount_portfolio.currency) if total else None,
        )

    def post_order(
        self, account_id: str, figi: str, side: Side, lots: int, order_id: str
    ) -> OrderResult:
        """Рыночная заявка. ``confirm_margin_trade`` не передаём: по умолчанию false,
        и брокер отклонит заявку, которая открыла бы непокрытую позицию."""
        response = self._services.orders.post_order(
            PostOrderRequest(
                instrument_id=figi,
                quantity=lots,
                direction=_SIDES[side],
                account_id=account_id,
                order_type=OrderType.ORDER_TYPE_MARKET,
                order_id=order_id,
            )
        )
        executed = to_decimal(response.executed_order_price)
        return OrderResult(
            order_id=response.order_id,
            instrument_id=figi,
            side=side,
            requested_lots=response.lots_requested,
            executed_lots=response.lots_executed,
            executed_price=_nonzero(executed),
            status=response.execution_report_status.name,
            message=response.message or "",
        )

    def get_orders(self, account_id: str) -> list[OrderInfo]:
        response = self._services.orders.get_orders(GetOrdersRequest(account_id=account_id))
        orders = []
        for item in response.orders:
            status = item.execution_report_status.name
            if status not in ACTIVE_ORDER_STATUSES:
                continue
            orders.append(
                OrderInfo(
                    order_id=item.order_id,
                    instrument_id=item.figi,
                    side=_SIDE_BY_API[item.direction],
                    requested_lots=item.lots_requested,
                    executed_lots=item.lots_executed,
                    status=status,
                )
            )
        return orders

    def cancel_order(self, account_id: str, order_id: str) -> None:
        """Снимает одну заявку счёта."""
        self._services.orders.cancel_order(
            CancelOrderRequest(account_id=account_id, order_id=order_id)
        )

    def cancel_all_orders(self, account_id: str) -> int:
        """Снимает все активные заявки счёта. Возвращает, сколько снято."""
        cancelled = 0
        for order in self.get_orders(account_id):
            self.cancel_order(account_id, order.order_id)
            cancelled += 1
        return cancelled

    def list_accounts(self) -> list[BrokerAccount]:
        response = self._services.users.get_accounts()
        return [to_account(item) for item in response.accounts]


def _to_instrument(item: Any) -> InstrumentInfo:
    return InstrumentInfo(
        ticker=item.ticker,
        class_code=item.class_code,
        figi=item.figi,
        name=item.name,
        exchange=item.exchange,
        lot=item.lot or 1,
        min_price_increment=to_decimal(item.min_price_increment) or Decimal(0),
        currency=item.currency,
        api_trade_available=bool(item.api_trade_available_flag),
    )


def _filtered_news(items: dict[int, NewsItem], wanted: set[str]) -> list[NewsItem]:
    """Новости по нашим инструментам (если список задан), свежие первыми."""
    selected = [item for item in items.values() if not wanted or item.overlaps(wanted)]
    return sorted(selected, key=lambda item: item.time, reverse=True)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _to_news(raw: Any) -> NewsItem:
    instruments = []
    for entry in raw.instrument_id:
        info = entry.instrument
        if info.ticker and info.class_code:
            instruments.append(f"{info.ticker}_{info.class_code}")
    return NewsItem(
        id=raw.id,
        source=raw.source or "",
        title=raw.title or "",
        summary=raw.summary or "",
        priority=bool(raw.priority),
        time=_utc(raw.ts),
        instruments=tuple(instruments),
    )


def to_decimal(value: Any) -> Decimal | None:
    """Quotation или MoneyValue -> Decimal. ``None``, если значения нет.

    SDK заполняет отсутствующие вложенные сообщения объектами с нулями, поэтому
    ноль возвращается как ``Decimal(0)``; отличить «нет цены» от «цена ноль» должен
    вызывающий код.
    """
    units = getattr(value, "units", None)
    nano = getattr(value, "nano", None)
    if not isinstance(units, int) or not isinstance(nano, int):
        return None
    return Decimal(units) + Decimal(nano) / _NANO


def _nonzero(value: Decimal | None) -> Decimal | None:
    return None if value is None or value == 0 else value


def _lots(value: Any) -> int:
    quantity = to_decimal(value)
    return int(quantity) if quantity is not None else 0


def _utc(moment: datetime) -> datetime:
    """Время из ответа SDK всегда в UTC; запись без зоны считаем UTC."""
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _to_candle(item: Any) -> Candle:
    return Candle(
        time=_utc(item.time),
        open=to_decimal(item.open) or Decimal(0),
        high=to_decimal(item.high) or Decimal(0),
        low=to_decimal(item.low) or Decimal(0),
        close=to_decimal(item.close) or Decimal(0),
        volume=item.volume or 0,
        is_complete=bool(item.is_complete),
    )


def to_account(item: Any) -> BrokerAccount:
    return BrokerAccount(
        id=item.id,
        name=item.name or "",
        type=item.type.name if hasattr(item.type, "name") else str(item.type),
        status=item.status.name if hasattr(item.status, "name") else str(item.status),
    )
