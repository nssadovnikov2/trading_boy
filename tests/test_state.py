from datetime import UTC, datetime, timedelta

from trading_boy.models import OrderResult, Side, Signal
from trading_boy.state import MAX_ORDERS_PER_INSTRUMENT, BotState, InstrumentState

NOW = datetime(2026, 3, 2, 10, tzinfo=UTC)


def order() -> OrderResult:
    return OrderResult(
        order_id="abc",
        instrument_id="SBER_TQBR",
        side=Side.BUY,
        requested_lots=2,
        executed_lots=2,
        executed_price=None,
        status="EXECUTION_REPORT_STATUS_FILL",
    )


def test_fresh_state_has_nothing_processed(tmp_path):
    state = BotState.load(tmp_path / "missing.json")
    assert state.instruments == {}
    assert not state.is_processed("SBER_TQBR", NOW)


def test_marked_candle_and_older_ones_count_as_processed():
    state = BotState()
    state.mark_processed("X", NOW, Signal.BUY, "BUY 1")
    assert state.is_processed("X", NOW)
    assert state.is_processed("X", NOW - timedelta(hours=1))
    assert not state.is_processed("X", NOW + timedelta(hours=1))
    assert not state.is_processed("OTHER", NOW)


def test_save_and_load_roundtrip(tmp_path):
    path = tmp_path / "state" / "state.json"
    state = BotState()
    state.mark_processed("X", NOW, Signal.BUY, "BUY 1")
    state.record_order("X", order(), NOW)
    state.save(path)

    loaded = BotState.load(path)
    assert loaded.instruments["X"].last_candle_time == NOW
    assert loaded.instruments["X"].last_signal is Signal.BUY
    assert loaded.instruments["X"].last_action == "BUY 1"
    assert loaded.instruments["X"].orders == state.instruments["X"].orders
    assert not path.with_name("state.json.tmp").exists()


def test_unreadable_state_file_starts_fresh(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{не json", encoding="utf-8")
    assert BotState.load(path).instruments == {}


def test_order_history_is_capped():
    state = BotState()
    for _ in range(MAX_ORDERS_PER_INSTRUMENT + 10):
        state.record_order("X", order(), NOW)
    assert len(state.instruments["X"].orders) == MAX_ORDERS_PER_INSTRUMENT


def test_naive_time_in_file_is_treated_as_utc(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(
        '{"instruments": {"X": {"last_candle_time": "2026-03-02T10:00:00", "orders": []}}}',
        encoding="utf-8",
    )
    assert BotState.load(path).instruments["X"].last_candle_time == NOW


def test_instrument_state_defaults():
    state = InstrumentState()
    assert state.last_candle_time is None
    assert state.last_signal is None
    assert state.orders == []
