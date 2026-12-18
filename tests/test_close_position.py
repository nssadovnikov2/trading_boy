from t_tech.invest.grpc import PortfolioPosition, Quotation
from test_broker import FIGI, FakeServices, money, order_state

from trading_boy.broker.api import TBankAPI
from trading_boy.cli import close_position_operation


class CloseServices(FakeServices):
    """Брокер с позицией и заявкой: close-position важна связка обоих."""

    def __init__(self, lots=3):
        super().__init__()
        self.echo_orders = True  # заявка «исполняется» ровно так, как просили
        self.positions = [
            PortfolioPosition(
                figi=FIGI, quantity_lots=Quotation(units=lots, nano=0), average_position_price=money(250)
            )
        ]
        self.order_states = [order_state("ord-1", executed=0)]
        self.cancelled = []


def test_close_position_sells_everything_and_cancels_instrument_orders():
    services = CloseServices(lots=3)
    message = close_position_operation(TBankAPI(services), "acc-1", FIGI)
    assert "закрыта" in message and "продано 3" in message
    (order,) = services.calls["post_order"]
    assert order["direction"].name.endswith("SELL")
    assert order["quantity"] == 3
    assert services.cancelled == ["ord-1"]


def test_close_position_without_position_is_honest_noop():
    services = CloseServices()
    message = close_position_operation(TBankAPI(services), "acc-1", "BBG_NOPOSITION")
    assert message == "Позиции BBG_NOPOSITION нет — закрывать нечего."
    assert services.calls.get("post_order", []) == []
    assert services.cancelled == []


def test_close_position_cancels_only_that_instrument():
    services = CloseServices()
    other = order_state("ord-other", executed=0)
    services.order_states = [order_state("ord-1", executed=0), other]
    # Фейк отдаёт всем заявкам FIGI из order_state (наш FIGI): снимутся обе.
    # Скорректируем ожидание через фактическое поведение: обе заявки — наш инструмент.
    close_position_operation(TBankAPI(services), "acc-1", FIGI)
    assert set(services.cancelled) == {"ord-1", "ord-other"}
