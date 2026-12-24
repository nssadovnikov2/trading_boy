import json
from datetime import timedelta
from decimal import Decimal

from test_engine import FLAT, LAST_CLOSED, NOW, FakeBroker, series

from trading_boy.config import AppConfig
from trading_boy.dashboard import CHART_CANDLES, build_dashboard_data, write_dashboard
from trading_boy.models import Money, OrderInfo, OrderResult, PortfolioSnapshot, Side
from trading_boy.state import BotState

FIGI = "BBG004730ZJ9"
CONFIG = AppConfig()


class DashboardBroker(FakeBroker):
    """Брокер из тестов движка, дополненный портфелем для дашборда."""

    def __init__(self):
        super().__init__()
        self.snapshot = PortfolioSnapshot(
            positions=(),
            cash=(Money(Decimal("1000.5"), "RUB"),),
            active_orders=(
                OrderInfo(
                    order_id="ord-1",
                    instrument_id=FIGI,
                    side=Side.BUY,
                    requested_lots=3,
                    executed_lots=1,
                    status="EXECUTION_REPORT_STATUS_NEW",
                ),
            ),
            total=Money(Decimal("15000.25"), "RUB"),
        )

    def get_portfolio(self, account_id):
        return self.snapshot


def state_with_a_trade():
    state = BotState()
    state.record_order(
        "SBER_TQBR",
        OrderResult(
            order_id="ord-1",
            instrument_id=FIGI,
            side=Side.BUY,
            requested_lots=3,
            executed_lots=3,
            executed_price=Decimal("150.5"),
            status="EXECUTION_REPORT_STATUS_FILL",
        ),
        LAST_CLOSED,
    )
    return state


def test_full_data_structure():
    broker = DashboardBroker()
    broker.candles["SBER_TQBR"] = series(FLAT + [200] * 3)
    data = build_dashboard_data(broker, CONFIG, state_with_a_trade(), account_id="acc-1", now=NOW)

    assert data["bot"] == "trading_boy"
    assert data["updated_at"] == NOW.isoformat()
    assert data["mode"] == "sandbox"
    assert data["mode_title"] == "ПЕСОЧНИЦА — виртуальные деньги"
    assert data["account_id"] == "acc-1"
    assert data["strategy"] == {"fast_period": 20, "slow_period": 50}
    assert data["available_instruments"][0]["id"] == "SBER_TQBR"
    assert data["trade_history"][0]["instrument_id"] == "SBER_TQBR"
    assert data["trade_history"][0]["instrument_name"] == "Сбербанк"

    portfolio = data["portfolio"]
    assert portfolio["total"] == {"value": "15000.25", "currency": "RUB"}
    assert portfolio["cash"] == [{"value": "1000.5", "currency": "RUB"}]
    assert portfolio["active_orders"][0]["order_id"] == "ord-1"
    assert portfolio["trades_total"] == 1

    instrument = data["instruments"][0]
    assert (instrument["id"], instrument["name"], instrument["figi"], instrument["lot"]) == (
        "SBER_TQBR",
        "Сбербанк",
        FIGI,
        1,
    )
    assert instrument["interval"] == "1 hour"
    assert instrument["last_candle_time"] == LAST_CLOSED.isoformat()
    assert len(instrument["candles"]) == len(FLAT) + 3
    assert instrument["candles"][-1] == {
        "t": LAST_CLOSED.isoformat(),
        "o": "200",
        "h": "200",
        "l": "200",
        "c": "200",
        "v": 0,
    }
    (trade,) = instrument["trades"]
    assert trade["time"]  # время записи сделки в журнале состояния
    assert trade == {
        "time": trade["time"],
        "candle_time": LAST_CLOSED.isoformat(),
        "side": "BUY",
        "lots": 3,
        "executed_lots": 3,
        "price": "150.5",
        "status": "EXECUTION_REPORT_STATUS_FILL",
    }


def test_sma_series_are_aligned_with_candles_and_pad_with_none():
    broker = DashboardBroker()
    broker.candles["SBER_TQBR"] = series(FLAT + [200])  # 31 свеча: медленной средней нужно 50
    data = build_dashboard_data(broker, CONFIG, BotState(), account_id="a", now=NOW)
    instrument = data["instruments"][0]
    assert len(instrument["sma_fast"]) == len(instrument["candles"]) == 31
    assert instrument["sma_fast"][:19] == [None] * 19  # fast = 20: валидна с 20-й свечи
    assert instrument["sma_fast"][19] == "100"
    assert instrument["sma_slow"] == [None] * 31  # slow = 50: ряда не хватает


def test_chart_is_capped_and_sma_stay_valid():
    broker = DashboardBroker()
    count = CHART_CANDLES + 100
    broker.candles["SBER_TQBR"] = series([100 + (index % 7) for index in range(count)])
    data = build_dashboard_data(broker, CONFIG, BotState(), account_id="a", now=NOW)
    instrument = data["instruments"][0]
    assert len(instrument["candles"]) == CHART_CANDLES
    # SMA вычислены по всему ряду, поэтому на графике валидны с первой показанной свечи.
    assert instrument["sma_slow"][0] is not None
    assert all(len(instrument[key]) == CHART_CANDLES for key in ("candles", "sma_fast", "sma_slow"))


def test_no_secrets_in_output():
    broker = DashboardBroker()
    broker.candles["SBER_TQBR"] = series(FLAT)
    data = build_dashboard_data(broker, CONFIG, state_with_a_trade(), account_id="acc-1", now=NOW)
    dumped = json.dumps(data, ensure_ascii=False).lower()
    for secret in ("token", "tbank_sandbox", "tbank_real", "sandbox_pay_in", "bearer"):
        assert secret not in dumped


def test_write_dashboard_is_atomic_and_readable(tmp_path):
    data = {"bot": "trading_boy", "updated_at": "2026-03-04T12:00:00+00:00"}
    path = tmp_path / "docs" / "data.json"
    write_dashboard(data, path)
    assert json.loads(path.read_text(encoding="utf-8")) == data
    assert not path.with_name("data.json.tmp").exists()


def test_news_block_filters_archive_by_instruments_and_window():
    broker = DashboardBroker()
    broker.candles["SBER_TQBR"] = series(FLAT)
    archive = [
        {"id": 1, "time": (NOW - timedelta(hours=1)).isoformat(), "source": "Лента",
         "title": "Свежая по Сбербанку", "summary": "", "instruments": ["SBER_TQBR"],
         "priority": False, "sentiment": {"value": -1.8, "class": "NEGATIVE", "matched": [["санкции", -1.2]]}},
        {"id": 2, "time": (NOW - timedelta(hours=48)).isoformat(), "source": "Лента",
         "title": "Старая за окном", "summary": "", "instruments": ["SBER_TQBR"],
         "priority": False, "sentiment": {"value": 0.0, "class": "NEUTRAL", "matched": []}},
        {"id": 3, "time": (NOW - timedelta(hours=2)).isoformat(), "source": "Лента",
         "title": "По Лукойлу", "summary": "", "instruments": ["LKOH_TQBR"],
         "priority": False, "sentiment": {"value": 0.0, "class": "NEUTRAL", "matched": []}},
    ]
    data = build_dashboard_data(broker, CONFIG, BotState(), account_id="acc-1", now=NOW, news=archive)
    assert data["news"]["window_hours"] == 24
    assert [item["id"] for item in data["news"]["items"]] == [1]
    assert data["news"]["items"][0]["sentiment"]["class"] == "NEGATIVE"


def test_news_block_is_empty_without_archive():
    broker = DashboardBroker()
    broker.candles["SBER_TQBR"] = series(FLAT)
    data = build_dashboard_data(broker, CONFIG, BotState(), account_id="a", now=NOW)
    assert data["news"]["items"] == []
    assert data["news"]["window_hours"] == 24


def test_history_keeps_orders_of_deselected_instruments():
    broker = DashboardBroker()
    broker.candles["SBER_TQBR"] = series(FLAT)
    state = state_with_a_trade()
    state.instruments["LKOH_TQBR"] = state.instruments["SBER_TQBR"]
    data = build_dashboard_data(broker, CONFIG, state, account_id="a", now=NOW)
    assert data["portfolio"]["trades_total"] == 2
    assert [item["instrument_id"] for item in data["trade_history"]] == ["SBER_TQBR", "LKOH_TQBR"]
    assert data["trade_history"][1]["instrument_name"] == "LKOH_TQBR"


def test_empty_state_and_no_positions():
    broker = DashboardBroker()
    broker.snapshot = PortfolioSnapshot(positions=(), cash=(), active_orders=(), total=None)
    broker.candles["SBER_TQBR"] = []
    data = build_dashboard_data(broker, CONFIG, BotState(), account_id="a", now=NOW)
    assert data["portfolio"]["total"] is None
    assert data["portfolio"]["cash"] == []
    instrument = data["instruments"][0]
    assert instrument["candles"] == []
    assert instrument["last_candle_time"] is None
    assert instrument["last_signal"] is None
