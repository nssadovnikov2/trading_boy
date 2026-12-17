from decimal import Decimal

from helpers import make_candles
from trading_boy.backtest import buy_and_hold_return, format_backtest_report, run_backtest
from trading_boy.models import Side
from trading_boy.strategy import SmaCrossStrategy

STRATEGY = SmaCrossStrategy(5, 20)
FLAT = [100] * 30
# Рост после роста: пересечение вверх на 31-й свече, вниз — на 38-й.
UP_AND_DOWN = FLAT + [200] * 5 + [50] * 4


def backtest(closes, **overrides):
    settings = {"lot_size": 1, "lots": 2, "initial_cash": Decimal(1000), "commission": Decimal("0.001")}
    settings.update(overrides)
    return run_backtest(make_candles(closes), STRATEGY, **settings)


def test_round_trip_buys_after_cross_up_and_sells_after_cross_down():
    candles = make_candles(UP_AND_DOWN)
    result = backtest(UP_AND_DOWN)
    buy, sell = result.trades
    # Исполнение — по открытию свечи, следующей за свечью с сигналом.
    assert (buy.side, buy.lots, buy.price) == (Side.BUY, 2, Decimal(200))
    assert (buy.time, buy.signal_time) == (candles[31].time, candles[30].time)
    assert (sell.side, sell.lots, sell.price) == (Side.SELL, 2, Decimal(50))
    assert (sell.time, sell.signal_time) == (candles[38].time, candles[37].time)
    # Покупка: 2 × 200 = 400 плюс комиссия 0.4. Продажа: 2 × 50 = 100 минус комиссия 0.1.
    assert result.commission_paid == Decimal("0.5")
    assert result.final_equity == Decimal("699.5")
    assert result.total_return == Decimal("699.5") / 1000 - 1
    assert result.max_drawdown == Decimal(1) - Decimal("699.5") / 1000
    assert (result.round_trips, result.winning_round_trips, result.win_rate) == (1, 0, Decimal(0))


def test_no_signal_means_no_trades():
    result = backtest(FLAT)
    assert result.trades == ()
    assert result.final_equity == Decimal(1000)
    assert result.max_drawdown == 0
    assert result.win_rate is None


def test_buy_is_skipped_when_cash_is_not_enough():
    result = backtest(FLAT + [200] * 5, initial_cash=Decimal(300))
    assert result.trades == ()
    assert result.final_equity == Decimal(300)


def test_lot_size_scales_the_position():
    # Один лот — 10 акций: покупка на 2000 при цене 200, без комиссии капитал не меняется.
    result = backtest(
        FLAT + [200] * 5, lot_size=10, lots=1, initial_cash=Decimal(10_000), commission=Decimal(0)
    )
    assert (result.trades[0].lots, result.final_equity) == (1, Decimal(10_000))


def test_empty_history_is_handled():
    result = run_backtest([], STRATEGY, lot_size=1, lots=1, initial_cash=Decimal(100))
    assert (result.trades, result.final_equity) == ((), Decimal(100))


def test_buy_and_hold_return():
    assert buy_and_hold_return(make_candles([100, 110, 99, 150])) == Decimal(150) / 100 - 1
    assert buy_and_hold_return([]) is None


def test_report_shows_the_key_numbers():
    candles = make_candles(UP_AND_DOWN)
    result = run_backtest(
        candles, STRATEGY, lot_size=1, lots=2, initial_cash=Decimal(1000), commission=Decimal("0.001")
    )
    report = format_backtest_report(
        "SBER_TQBR", "Сбербанк", candles, result, "1 hour", commission=Decimal("0.001")
    )
    assert "SBER_TQBR — Сбербанк: 39 закрытых свечей (1 hour)" in report
    assert "сделок:                    2 (закрытых позиций: 1), прибыльных: 0 (0%)" in report
    assert "результат стратегии:       -30.05%" in report
    assert "купить и держать:          -50.00%" in report
    assert "максимальная просадка:     30.05%" in report
    assert "комиссии:                  0.50 (ставка 0.100%)" in report
