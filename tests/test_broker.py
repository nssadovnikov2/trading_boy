from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from t_tech.invest.grpc import (
    Account,
    AccountStatus,
    AccountType,
    CandleInterval,
    CancelOrderRequest,
    GetAccountsRequest,
    GetAccountsResponse,
    GetCandlesRequest,
    GetCandlesResponse,
    GetOrdersRequest,
    GetOrdersResponse,
    GetTradingStatusRequest,
    Instrument,
    InstrumentIdType,
    InstrumentRequest,
    MoneyValue,
    NewsInstrument,
    NewsInstrumentInfo,
    NewsItem as SdkNewsItem,
    NewsResponse,
    OpenSandboxAccountRequest,
    OpenSandboxAccountResponse,
    OrderDirection,
    OrderExecutionReportStatus,
    OrderState,
    OrderType,
    PortfolioPosition,
    PortfolioRequest,
    PortfolioResponse,
    PostOrderRequest,
    PostOrderResponse,
    Quotation,
    SandboxPayInRequest,
    SandboxPayInResponse,
    SecurityTradingStatus,
    TradingDay as SdkTradingDay,
    TradingSchedule,
    TradingSchedulesRequest,
    TradingSchedulesResponse,
)
from t_tech.invest.utils import MAX_INTERVALS
from trading_boy.broker.api import API_INTERVALS, MAX_COUNT, TBankAPI, to_decimal
from trading_boy.broker.sandbox import SandboxAPI
from trading_boy.config import CANDLE_INTERVALS
from trading_boy.models import InstrumentInfo, NewsItem, OrderResult, Position, Side
from trading_boy.session import TradingDay

NOW = datetime(2026, 3, 4, 12, tzinfo=UTC)  # среда
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
FIGI = "BBG004730ZJ9"
NORMAL = SecurityTradingStatus.SECURITY_TRADING_STATUS_NORMAL_TRADING
FILL = OrderExecutionReportStatus.EXECUTION_REPORT_STATUS_FILL
NEW = OrderExecutionReportStatus.EXECUTION_REPORT_STATUS_NEW


def _fields(request):
    """Поля request-объекта, которые проверяют тесты (sentinel-пустышки пропускаем)."""
    skip = object()
    return {
        name: value
        for name in ("instrument_id", "class_code", "id", "id_type", "from_", "to", "interval", "limit",
                     "exchange", "account_id", "quantity", "direction", "order_type", "order_id",
                     "amount", "name", "cursor")
        if (value := getattr(request, name, skip)) is not skip
    }


def sdk_news(id, title, *, ticker="SBER", class_code="TQBR", priority=False, hours_ago=1):
    """Новость как её отдаёт SDK, со сдвигом от реального «сейчас»."""
    instruments = []
    if ticker is not None:
        instruments.append(
            NewsInstrument(
                instrument=NewsInstrumentInfo(instrument_uid="uid-1", ticker=ticker, class_code=class_code)
            )
        )
    return SdkNewsItem(
        id=id,
        source="Лента",
        title=title,
        content="полный текст новости",
        summary="краткое содержание",
        priority=priority,
        ts=datetime.now(UTC) - timedelta(hours=hours_ago),
        instrument_id=instruments,
    )


def _split(value):
    """Сумма -> (целая часть, нано), как она хранится в MoneyValue и Quotation."""
    amount = Decimal(str(value))
    whole = int(amount)
    return whole, int((amount - whole) * 1_000_000_000)


def q(price):
    return Quotation(*_split(price))


def money(value, currency="RUB"):
    whole, nano = _split(value)
    return MoneyValue(currency=currency, units=whole, nano=nano)


def sdk_candle(time, close, complete=True):
    price = q(close)
    return SimpleNamespace(
        open=price, high=price, low=price, close=price, volume=7, time=time, is_complete=complete
    )


def hourly(start, closes):
    return [sdk_candle(start + HOUR * index, close) for index, close in enumerate(closes)]


def order_state(order_id, status=NEW, side=OrderDirection.ORDER_DIRECTION_BUY, executed=0):
    return OrderState(
        order_id=order_id,
        execution_report_status=status,
        lots_requested=5,
        lots_executed=executed,
        figi=FIGI,
        direction=side,
    )


class FakeServices:
    """Подделка объекта Services из SDK: отвечает на методы робота и запоминает вызовы."""

    def __init__(self):
        self.calls = {}
        self.candles = []
        self.status = NORMAL
        self.instrument = Instrument(
            figi=FIGI,
            ticker="SBER",
            class_code="TQBR",
            name="Сбербанк",
            exchange="MOEX",
            lot=10,
            currency="RUB",
            min_price_increment=q("0.05"),
            api_trade_available_flag=True,
        )
        self.positions = []
        self.total = money(150)
        self.order_states = []
        self.post_response = PostOrderResponse(
            order_id="order-1",
            execution_report_status=FILL,
            lots_requested=2,
            lots_executed=2,
            executed_order_price=money(300),
            message="",
        )
        self.schedules = []
        self.accounts = []
        self.cancelled = []
        self.news_pages = []
        self.echo_orders = False
        self.market_data = SimpleNamespace(
            get_candles=self.get_candles, get_trading_status=self.get_trading_status
        )
        self.instruments = SimpleNamespace(
            get_instrument_by=self.get_instrument_by,
            trading_schedules=self.trading_schedules,
            news=self.news,
            shares=self.list_shares,
            etfs=self.list_etfs,
        )
        self.operations = SimpleNamespace(get_portfolio=self.get_portfolio)
        self.orders = SimpleNamespace(
            post_order=self.post_order, get_orders=self.get_orders, cancel_order=self.cancel_order
        )
        self.users = SimpleNamespace(get_accounts=self.get_accounts)
        self.sandbox = SimpleNamespace(
            get_sandbox_accounts=self.get_sandbox_accounts,
            open_sandbox_account=self.open_sandbox_account,
            sandbox_pay_in=self.sandbox_pay_in,
        )

    def _call(self, name, kwargs):
        self.calls.setdefault(name, []).append(kwargs)

    def get_candles(self, request):
        self._call("get_candles", _fields(request))
        candles = [c for c in self.candles if request.from_ <= c.time <= request.to]
        return GetCandlesResponse(candles=candles[: request.limit])

    def get_trading_status(self, request):
        self._call("get_trading_status", _fields(request))
        return SimpleNamespace(trading_status=self.status)

    def get_instrument_by(self, request):
        self._call("get_instrument_by", _fields(request))
        return SimpleNamespace(instrument=self.instrument)

    def list_shares(self, request):
        self._call("shares", _fields(request))
        return SimpleNamespace(instruments=[self.instrument])

    def list_etfs(self, request):
        self._call("etfs", _fields(request))
        return SimpleNamespace(instruments=[])

    def trading_schedules(self, request):
        self._call("trading_schedules", _fields(request))
        return TradingSchedulesResponse(exchanges=self.schedules)

    def get_portfolio(self, request):
        self._call("get_portfolio", _fields(request))
        return PortfolioResponse(
            positions=self.positions, total_amount_portfolio=self.total, total_amount_currencies=money(100)
        )

    def post_order(self, request):
        self._call("post_order", _fields(request))
        if self.echo_orders:
            # Режим для команд закрытия: заявка «исполняется» ровно так, как просили.
            return PostOrderResponse(
                order_id=f"echo-{request.order_id[:8]}",
                execution_report_status=FILL,
                lots_requested=request.quantity,
                lots_executed=request.quantity,
                executed_order_price=money(300),
                message="",
            )
        return self.post_response

    def get_orders(self, request):
        self._call("get_orders", _fields(request))
        return GetOrdersResponse(orders=self.order_states)

    def cancel_order(self, request):
        self._call("cancel_order", _fields(request))
        self.cancelled.append(request.order_id)
        return SimpleNamespace()

    def news(self, request):
        self._call("news", _fields(request))
        if self.news_pages:
            return self.news_pages.pop(0)
        return NewsResponse(items=[], has_next=False)

    def get_accounts(self, request=None):
        self._call("get_accounts", {})
        return GetAccountsResponse(accounts=self.accounts)

    def get_sandbox_accounts(self, request=None):
        self._call("get_sandbox_accounts", {})
        return GetAccountsResponse(accounts=self.accounts)

    def open_sandbox_account(self, request):
        self._call("open_sandbox_account", _fields(request))
        return OpenSandboxAccountResponse(account_id="sb-new")

    def sandbox_pay_in(self, request):
        self._call("sandbox_pay_in", _fields(request))
        return SandboxPayInResponse(balance=money(100_000))


@pytest.fixture
def services():
    return FakeServices()


def test_every_config_interval_is_known_to_api():
    for delta in CANDLE_INTERVALS.values():
        assert delta in API_INTERVALS
        assert API_INTERVALS[delta] in MAX_COUNT
        assert API_INTERVALS[delta] in MAX_INTERVALS


@pytest.mark.parametrize(
    ("delta", "window", "limit"),
    [
        (timedelta(minutes=1), DAY, 2400),
        (timedelta(minutes=5), DAY, 2400),
        (timedelta(minutes=15), DAY, 2400),
        (HOUR, timedelta(weeks=1), 2400),
        (DAY, timedelta(days=365), 2400),
    ],
)
def test_window_holds_fewer_candles_than_limit_even_trading_around_the_clock(delta, window, limit):
    # Поэтому ответ в пределах одного окна не обрезается, каким бы ни был порядок обрезки.
    assert window // delta <= limit


def test_get_instrument_looks_up_by_ticker_and_class_code(services):
    info = TBankAPI(services).get_instrument("SBER_TQBR")
    assert info == InstrumentInfo(
        ticker="SBER",
        class_code="TQBR",
        figi=FIGI,
        name="Сбербанк",
        exchange="MOEX",
        lot=10,
        min_price_increment=Decimal("0.05"),
        currency="RUB",
        api_trade_available=True,
    )
    assert services.calls["get_instrument_by"] == [
        {"id_type": InstrumentIdType.INSTRUMENT_ID_TYPE_TICKER, "class_code": "TQBR", "id": "SBER"}
    ]


def test_list_instruments_combines_provider_catalog(services):
    items = TBankAPI(services).list_instruments()
    assert [item.instrument_id for item in items] == ["SBER_TQBR"]
    assert set(services.calls) == {"shares", "etfs"}


def test_recent_candles_come_from_the_last_week_window(services):
    services.candles = hourly(NOW - timedelta(hours=5), [100, 101, 102.5, 103, 104, 105])
    candles = TBankAPI(services).get_recent_candles("SBER_TQBR", HOUR, 3, NOW)
    assert [candle.close for candle in candles] == [Decimal(103), Decimal(104), Decimal(105)]
    assert [candle.time for candle in candles] == [NOW - 2 * HOUR, NOW - HOUR, NOW]
    assert all(candle.is_complete and candle.volume == 7 for candle in candles)
    assert services.calls["get_candles"] == [
        {
            "instrument_id": "SBER_TQBR",
            "from_": NOW - timedelta(weeks=1),
            "to": NOW,
            "interval": CandleInterval.CANDLE_INTERVAL_HOUR,
            "limit": 2400,
        }
    ]


def test_incomplete_candle_is_dropped(services):
    services.candles = hourly(NOW - timedelta(hours=3), [100, 101, 102]) + [
        sdk_candle(NOW, 150, complete=False)
    ]
    candles = TBankAPI(services).get_recent_candles("SBER_TQBR", HOUR, 5, NOW)
    assert [candle.close for candle in candles] == [Decimal(100), Decimal(101), Decimal(102)]


def test_goes_back_a_week_when_history_is_short(services):
    services.candles = hourly(NOW - timedelta(days=8), [1, 2, 3, 4, 5, 6, 7, 8])
    candles = TBankAPI(services).get_recent_candles("SBER_TQBR", HOUR, 5, NOW)
    assert [candle.close for candle in candles] == [Decimal(4), Decimal(5), Decimal(6), Decimal(7), Decimal(8)]
    windows = [(call["from_"], call["to"]) for call in services.calls["get_candles"]]
    assert windows == [
        (NOW - timedelta(weeks=1), NOW),
        (NOW - timedelta(weeks=2), NOW - timedelta(weeks=1)),
    ]


def test_stops_after_two_empty_windows(services):
    assert TBankAPI(services).get_recent_candles("SBER_TQBR", HOUR, 5, NOW) == []
    assert len(services.calls["get_candles"]) == 2


@pytest.mark.parametrize(
    ("delta", "api_interval", "window", "limit"),
    [
        (timedelta(minutes=1), CandleInterval.CANDLE_INTERVAL_1_MIN, DAY, 2400),
        (DAY, CandleInterval.CANDLE_INTERVAL_DAY, timedelta(days=365), 2400),
    ],
)
def test_other_intervals_use_their_own_window_and_limit(services, delta, api_interval, window, limit):
    TBankAPI(services).get_recent_candles("SBER_TQBR", delta, 5, NOW)
    call = services.calls["get_candles"][0]
    assert (call["interval"], call["from_"], call["to"], call["limit"]) == (api_interval, NOW - window, NOW, limit)


def test_iter_candles_merges_windows_in_order_without_duplicates(services):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    services.candles = hourly(start, range(200))  # 200 часовых свечей — это больше недели
    candles = list(TBankAPI(services).iter_candles("SBER_TQBR", HOUR, start, start + 10 * DAY))
    assert [candle.close for candle in candles] == [Decimal(index) for index in range(200)]
    assert len(services.calls["get_candles"]) == 2


def test_trading_status_is_reported_by_enum_name(services):
    services.status = SecurityTradingStatus.SECURITY_TRADING_STATUS_OPENING_PERIOD
    assert TBankAPI(services).get_trading_status("SBER_TQBR") == "SECURITY_TRADING_STATUS_OPENING_PERIOD"


def test_trading_days_are_converted_for_the_requested_exchange(services):
    midnight = datetime(2026, 3, 4, tzinfo=UTC)
    services.schedules = [
        TradingSchedule(
            exchange="MOEX",
            days=[
                SdkTradingDay(
                    date=midnight,
                    is_trading_day=True,
                    start_time=midnight + timedelta(hours=7),
                    end_time=midnight + timedelta(hours=18),
                )
            ],
        ),
        TradingSchedule(exchange="SPB", days=[]),
    ]
    days = TBankAPI(services).get_trading_days("MOEX", date(2026, 3, 4), date(2026, 3, 4))
    assert days == [
        TradingDay(
            exchange="MOEX",
            day=date(2026, 3, 4),
            is_trading_day=True,
            start=datetime(2026, 3, 4, 7, tzinfo=UTC),
            end=datetime(2026, 3, 4, 18, tzinfo=UTC),
        )
    ]


def test_positions_are_keyed_by_figi_and_empty_ones_are_skipped(services):
    services.positions = [
        PortfolioPosition(
            figi=FIGI, quantity_lots=Quotation(units=3, nano=0), average_position_price=money(250.5)
        ),
        PortfolioPosition(figi="BBG000000000", quantity_lots=Quotation(units=0, nano=0)),
        # Рублёвый остаток счёта — это деньги, а не позиция.
        PortfolioPosition(
            figi="RUB000UTSTOM",
            quantity_lots=Quotation(units=100_000, nano=0),
            average_position_price=money(1),
            instrument_type="INSTRUMENT_TYPE_CURRENCY",
        ),
    ]
    positions = TBankAPI(services).get_positions("acc")
    assert positions == {FIGI: Position(instrument_id=FIGI, lots=3, average_price=Decimal("250.5"))}


def test_post_order_is_market_and_never_confirms_margin_trade(services):
    result = TBankAPI(services).post_order("acc", FIGI, Side.BUY, 2, "id-1")
    assert services.calls["post_order"] == [
        {
            "instrument_id": FIGI,
            "quantity": 2,
            "direction": OrderDirection.ORDER_DIRECTION_BUY,
            "account_id": "acc",
            "order_type": OrderType.ORDER_TYPE_MARKET,
            "order_id": "id-1",
        }
    ]
    assert result == OrderResult(
        order_id="order-1",
        instrument_id=FIGI,
        side=Side.BUY,
        requested_lots=2,
        executed_lots=2,
        executed_price=Decimal(300),
        status="EXECUTION_REPORT_STATUS_FILL",
    )


def test_zero_price_in_response_becomes_none(services):
    services.post_response = PostOrderResponse(
        order_id="order-2",
        execution_report_status=NEW,
        lots_requested=2,
        lots_executed=0,
        executed_order_price=MoneyValue(currency="", units=0, nano=0),
        message="ожидание",
    )
    result = TBankAPI(services).post_order("acc", FIGI, Side.BUY, 2, "id-2")
    assert (result.executed_price, result.executed_lots, result.message) == (None, 0, "ожидание")


def test_get_orders_keeps_only_active(services):
    services.order_states = [
        order_state("a"),
        order_state("b", FILL, OrderDirection.ORDER_DIRECTION_BUY, executed=5),
        order_state(
            "c",
            OrderExecutionReportStatus.EXECUTION_REPORT_STATUS_PARTIALLYFILL,
            OrderDirection.ORDER_DIRECTION_SELL,
            executed=2,
        ),
    ]
    orders = TBankAPI(services).get_orders("acc")
    assert [(o.order_id, o.side, o.executed_lots) for o in orders] == [("a", Side.BUY, 0), ("c", Side.SELL, 2)]


def test_cancel_all_cancels_each_active_order(services):
    services.order_states = [order_state(f"o{index}") for index in range(3)]
    assert TBankAPI(services).cancel_all_orders("acc") == 3
    assert sorted(services.cancelled) == ["o0", "o1", "o2"]


def test_portfolio_snapshot(services):
    services.positions = [
        PortfolioPosition(figi=FIGI, quantity_lots=Quotation(units=2, nano=0), average_position_price=money(280))
    ]
    services.order_states = [order_state("a", NEW, OrderDirection.ORDER_DIRECTION_SELL)]
    snapshot = TBankAPI(services).get_portfolio("acc")
    assert [(p.instrument_id, p.lots) for p in snapshot.positions] == [(FIGI, 2)]
    assert [(m.value, m.currency) for m in snapshot.cash] == [(Decimal(100), "RUB")]
    assert (snapshot.total.value, snapshot.total.currency) == (Decimal(150), "RUB")
    assert [o.order_id for o in snapshot.active_orders] == ["a"]


def test_list_accounts(services):
    services.accounts = [
        Account(
            id="1",
            type=AccountType.ACCOUNT_TYPE_TINKOFF,
            name="Основной",
            status=AccountStatus.ACCOUNT_STATUS_OPEN,
        )
    ]
    accounts = TBankAPI(services).list_accounts()
    assert [(a.id, a.name, a.type, a.status) for a in accounts] == [
        ("1", "Основной", "ACCOUNT_TYPE_TINKOFF", "ACCOUNT_STATUS_OPEN")
    ]


def test_to_decimal_handles_missing_values_and_negative_nanos():
    assert to_decimal(None) is None
    assert to_decimal(object()) is None
    assert to_decimal(SimpleNamespace(units=None, nano=None)) is None
    assert to_decimal(Quotation(units=-2, nano=500_000_000)) == Decimal("-1.5")
    assert to_decimal(Quotation(units=114, nano=250_000_000)) == Decimal("114.25")


def test_sandbox_list_open_and_pay_in(services):
    sandbox = SandboxAPI(services)
    services.accounts = [
        Account(id="old", type=AccountType.ACCOUNT_TYPE_TINKOFF, name="", status=AccountStatus.ACCOUNT_STATUS_OPEN)
    ]
    assert [account.id for account in sandbox.list_accounts()] == ["old"]
    assert sandbox.open_account("робот") == "sb-new"
    assert services.calls["open_sandbox_account"] == [{"name": "робот"}]
    assert sandbox.pay_in("sb-new", Decimal("100000.5")) == Decimal(100_000)
    amount = services.calls["sandbox_pay_in"][0]["amount"]
    assert (amount.units, amount.nano, amount.currency) == (100_000, 500_000_000, "RUB")


# --------------------------------------------------------------------------- новости


def test_get_news_maps_items_and_filters_by_instrument(services):
    services.news_pages = [
        NewsResponse(
            items=[
                sdk_news(1, "Сбербанк", ticker="SBER", hours_ago=1),
                sdk_news(2, "Лукойл", ticker="LKOH", class_code="TQBR", hours_ago=1),
                sdk_news(3, "Без инструмента", ticker=None, hours_ago=1),
            ],
            has_next=False,
        )
    ]
    news = TBankAPI(services).get_news(timedelta(days=1), ("SBER_TQBR",))
    assert len(news) == 1
    (only,) = news
    assert (only.id, only.title, only.source) == (1, "Сбербанк", "Лента")
    assert only.instruments == ("SBER_TQBR",)
    assert only.priority is False
    assert only.time.tzinfo is not None and only.time <= datetime.now(UTC)
    # Полный текст новости наружу не отдаётся — только то, что нужно для оценки.
    assert not hasattr(only, "content")


def test_get_news_without_filter_returns_everything(services):
    services.news_pages = [
        NewsResponse(
            items=[
                sdk_news(1, "Первая", hours_ago=1),
                sdk_news(2, "Вторая", ticker="LKOH", hours_ago=2),
                sdk_news(3, "Третья", ticker=None, hours_ago=3),
            ],
            has_next=False,
        )
    ]
    assert [item.id for item in TBankAPI(services).get_news(timedelta(days=1))] == [1, 2, 3]


def test_get_news_paginates_with_cursor(services):
    services.news_pages = [
        NewsResponse(items=[sdk_news(1, "Первая", hours_ago=1)], has_next=True, next_cursor=42),
        NewsResponse(items=[sdk_news(2, "Вторая", hours_ago=2)], has_next=False),
    ]
    news = TBankAPI(services).get_news(timedelta(days=1), ("SBER_TQBR",))
    assert [item.id for item in news] == [1, 2]
    assert [call["cursor"] for call in services.calls["news"]] == [None, 42]
    assert all(call["limit"] == 1000 for call in services.calls["news"])


def test_get_news_stops_when_a_page_is_entirely_old(services):
    # Лента идёт от свежих к старым: страница целиком за окном — дальше читать незачем.
    services.news_pages = [
        NewsResponse(items=[sdk_news(1, "Свежая", hours_ago=1)], has_next=True, next_cursor=7),
        NewsResponse(items=[sdk_news(2, "Старая", hours_ago=1000)], has_next=True, next_cursor=8),
        NewsResponse(items=[sdk_news(3, "Ещё старее", hours_ago=2000)], has_next=False),
    ]
    news = TBankAPI(services).get_news(timedelta(days=1), ("SBER_TQBR",))
    assert [item.id for item in news] == [1]
    assert len(services.calls["news"]) == 2  # третью страницу не читали


def test_get_news_never_reads_more_than_the_page_ceiling(services):
    services.news_pages = [
        NewsResponse(items=[sdk_news(index, "Свежая", hours_ago=0)], has_next=True, next_cursor=index)
        for index in range(30)
    ]
    TBankAPI(services).get_news(timedelta(days=1), ("SBER_TQBR",))
    assert len(services.calls["news"]) == 10  # MAX_NEWS_PAGES


def test_empty_feed_gives_no_news(services):
    assert TBankAPI(services).get_news(timedelta(days=1), ("SBER_TQBR",)) == []
