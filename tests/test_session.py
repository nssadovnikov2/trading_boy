from datetime import UTC, date, datetime

from trading_boy.session import (
    TradingDay,
    is_tradable_status,
    is_within_session,
    next_session_open,
    short_status,
)

MONDAY = date(2026, 3, 2)
SESSION = TradingDay("MOEX", MONDAY, True, datetime(2026, 3, 2, 7, tzinfo=UTC), datetime(2026, 3, 2, 18, tzinfo=UTC))


def test_only_normal_trading_allows_market_orders():
    assert is_tradable_status("SECURITY_TRADING_STATUS_NORMAL_TRADING")
    assert not is_tradable_status("SECURITY_TRADING_STATUS_OPENING_PERIOD")
    assert not is_tradable_status("SECURITY_TRADING_STATUS_NOT_AVAILABLE_FOR_TRADING")
    assert not is_tradable_status("SECURITY_TRADING_STATUS_DEALER_NORMAL_TRADING")


def test_moment_inside_session():
    assert is_within_session([SESSION], datetime(2026, 3, 2, 12, tzinfo=UTC))


def test_moment_outside_session():
    assert not is_within_session([SESSION], datetime(2026, 3, 2, 6, 59, tzinfo=UTC))
    assert not is_within_session([SESSION], datetime(2026, 3, 2, 18, 0, 1, tzinfo=UTC))


def test_day_off_has_no_session():
    day_off = TradingDay("MOEX", date(2026, 3, 1), False, None, None)
    assert not is_within_session([day_off], datetime(2026, 3, 1, 12, tzinfo=UTC))


def test_no_schedule_means_no_session():
    assert not is_within_session([], datetime(2026, 3, 2, 12, tzinfo=UTC))


def test_next_session_open_is_the_first_start_after_now():
    tuesday = TradingDay(
        "MOEX",
        date(2026, 3, 3),
        True,
        datetime(2026, 3, 3, 7, tzinfo=UTC),
        datetime(2026, 3, 3, 18, tzinfo=UTC),
    )
    # Вечер понедельника: следующее открытие — вторник.
    assert next_session_open([SESSION, tuesday], datetime(2026, 3, 2, 20, tzinfo=UTC)) == tuesday.start
    # Утро вторника до открытия — вторник.
    assert next_session_open([SESSION, tuesday], datetime(2026, 3, 3, 6, tzinfo=UTC)) == tuesday.start
    # Внутри последней известной сессии — открытия нет.
    assert next_session_open([SESSION], datetime(2026, 3, 2, 12, tzinfo=UTC)) is None
    assert next_session_open([], datetime(2026, 3, 2, 12, tzinfo=UTC)) is None


def test_day_off_is_not_a_session_start():
    day_off = TradingDay("MOEX", date(2026, 3, 1), False, datetime(2026, 3, 1, 7, tzinfo=UTC), None)
    assert next_session_open([day_off], datetime(2026, 3, 1, 6, tzinfo=UTC)) is None


def test_short_status_strips_the_enum_prefix():
    assert short_status("SECURITY_TRADING_STATUS_NORMAL_TRADING") == "NORMAL_TRADING"
    assert short_status("NORMAL_TRADING") == "NORMAL_TRADING"
