from dataclasses import replace

import pytest
from helpers import make_candles
from trading_boy.models import Side, Signal
from trading_boy.strategy import SmaCrossStrategy, resolve_action

FLAT = [100] * 30


def test_cross_up_after_flat_market_gives_buy():
    strategy = SmaCrossStrategy(fast_period=5, slow_period=20)
    assert strategy.decide(make_candles(FLAT + [200])) is Signal.BUY


def test_cross_down_after_flat_market_gives_sell():
    strategy = SmaCrossStrategy(fast_period=5, slow_period=20)
    assert strategy.decide(make_candles(FLAT + [50])) is Signal.SELL


def test_without_cross_gives_hold():
    strategy = SmaCrossStrategy(fast_period=5, slow_period=20)
    assert strategy.decide(make_candles(FLAT)) is Signal.HOLD
    # Ровный тренд вверх: быстрая средняя всё время выше медленной, пересечения нет.
    assert strategy.decide(make_candles(list(range(100, 140)))) is Signal.HOLD


def test_signal_fires_only_on_the_crossing_candle():
    strategy = SmaCrossStrategy(fast_period=5, slow_period=20)
    assert strategy.decide(make_candles(FLAT + [200, 200])) is Signal.HOLD


def test_not_enough_candles_gives_hold():
    strategy = SmaCrossStrategy(fast_period=5, slow_period=20)
    assert strategy.decide(make_candles(FLAT[:20])) is Signal.HOLD
    assert strategy.decide([]) is Signal.HOLD


def test_incomplete_candle_is_ignored():
    strategy = SmaCrossStrategy(fast_period=5, slow_period=20)
    candles = make_candles(FLAT + [200])
    candles[-1] = replace(candles[-1], is_complete=False)
    assert strategy.decide(candles) is Signal.HOLD


def test_min_candles_is_one_more_than_slow_period():
    assert SmaCrossStrategy(5, 50).min_candles == 51


@pytest.mark.parametrize(("fast", "slow"), [(0, 20), (20, 20), (30, 20)])
def test_rejects_bad_periods(fast, slow):
    with pytest.raises(ValueError):
        SmaCrossStrategy(fast, slow)


@pytest.mark.parametrize(
    ("signal", "has_position", "expected"),
    [
        (Signal.BUY, False, Side.BUY),
        (Signal.BUY, True, None),
        (Signal.SELL, True, Side.SELL),
        (Signal.SELL, False, None),
        (Signal.HOLD, False, None),
        (Signal.HOLD, True, None),
    ],
)
def test_resolve_action(signal, has_position, expected):
    assert resolve_action(signal, has_position) is expected
