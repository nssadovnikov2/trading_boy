from decimal import Decimal

import pytest
from helpers import make_instrument
from trading_boy.models import Side
from trading_boy.risk import RiskLimits, RiskViolation, resolve_order_lots

D = Decimal


@pytest.fixture
def instrument():
    return make_instrument()


def limits(**overrides) -> RiskLimits:
    fields = {"order_lots": 3, "max_order_lots": 5, "max_position_rub": D(1000)}
    fields.update(overrides)
    return RiskLimits(**fields)


def test_buy_within_limits_keeps_requested_lots(instrument):
    assert resolve_order_lots(Side.BUY, 3, instrument, 0, D(100), limits()) == 3


def test_buy_is_capped_by_max_order_lots(instrument):
    assert resolve_order_lots(Side.BUY, 10, instrument, 0, D(1), limits()) == 5


def test_buy_is_capped_by_position_limit(instrument):
    # 4 лота по 300 — это 1200, больше лимита 1000.
    assert resolve_order_lots(Side.BUY, 5, instrument, 0, D(300), limits()) == 3


def test_buy_accounts_for_existing_position(instrument):
    with pytest.raises(RiskViolation, match="Лимит позиции"):
        resolve_order_lots(Side.BUY, 5, instrument, 3, D(300), limits())


def test_buy_is_rejected_without_price(instrument):
    with pytest.raises(RiskViolation, match="цен"):
        resolve_order_lots(Side.BUY, 1, instrument, 0, D(0), limits())


def test_lot_size_is_taken_into_account():
    # Один лот — 10 штук по 20, то есть 200 за лот; в лимит 1000 укладывается 5 лотов.
    instrument = make_instrument(lot=10)
    assert resolve_order_lots(Side.BUY, 10, instrument, 0, D(20), limits()) == 5


def test_sell_returns_whole_position_when_more_is_requested(instrument):
    assert resolve_order_lots(Side.SELL, 10, instrument, 3, D(100), limits()) == 3


def test_sell_is_rejected_without_position(instrument):
    with pytest.raises(RiskViolation, match="нечего"):
        resolve_order_lots(Side.SELL, 1, instrument, 0, D(100), limits())


@pytest.mark.parametrize(
    "overrides",
    [{"order_lots": 0}, {"order_lots": 10, "max_order_lots": 5}, {"max_position_rub": D(0)}],
)
def test_limits_are_validated(overrides):
    with pytest.raises(ValueError):
        limits(**overrides)
