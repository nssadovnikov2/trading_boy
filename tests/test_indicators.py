from decimal import Decimal

import pytest
from trading_boy.indicators import sma

D = Decimal


def test_sma_matches_hand_computed_values():
    values = [D(1), D(2), D(3), D(4), D(5)]
    assert sma(values, 3) == [None, None, D(2), D(3), D(4)]


def test_period_of_one_returns_the_values_themselves():
    assert sma([D("1.5"), D("2.25")], 1) == [D("1.5"), D("2.25")]


def test_empty_series_gives_empty_result():
    assert sma([], 5) == []


def test_result_stays_exact_on_long_series():
    values = [D("0.1")] * 1000 + [D("0.3")] * 1000
    averages = sma(values, 3)
    assert averages[1500] == D("0.3")
    assert averages[1001] == (D("0.1") + D("0.3") * 2) / 3


def test_rejects_non_positive_period():
    with pytest.raises(ValueError, match="period"):
        sma([D(1)], 0)
