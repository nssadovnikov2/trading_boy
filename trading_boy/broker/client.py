"""Клиент SDK, направленный в нужный контур — песочницу или боевой."""

from __future__ import annotations

from t_tech.invest.grpc import Client
from t_tech.invest.constants import INVEST_GRPC_API, INVEST_GRPC_API_SANDBOX

from ..config import Mode

TARGETS = {
    Mode.SANDBOX: INVEST_GRPC_API_SANDBOX,
    Mode.REAL: INVEST_GRPC_API,
}


def make_client(token: str, mode: Mode) -> Client:
    """Возвращает клиент SDK. ``token`` должен соответствовать ``mode``: у контуров
    разные токены, это второй рубеж после ``target``, защищающий от выхода в бой
    с токеном песочницы — и наоборот.

    ``check_sdk_version=False``: не ходить за версией на opensource.tbank.ru при
    создании клиента — роботу в CI это ни к чему.
    """
    return Client(token, target=TARGETS[mode], check_sdk_version=False)
