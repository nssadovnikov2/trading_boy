"""Клиент SDK, направленный в нужный контур — песочницу или боевой."""

from __future__ import annotations

from t_tech.invest import Client
from t_tech.invest.constants import INVEST_GRPC_API, INVEST_GRPC_API_SANDBOX

from ..config import Mode

TARGETS = {
    Mode.SANDBOX: INVEST_GRPC_API_SANDBOX,
    Mode.REAL: INVEST_GRPC_API,
}


def make_client(token: str, mode: Mode, *, enable_error_hub: bool = False) -> Client:
    """Возвращает клиент SDK. ``token`` должен соответствовать ``mode``: у контуров
    разные токены, это второй рубеж после ``target``, защищающий от выхода в бой
    с токеном песочницы — и наоборот."""
    return Client(token, target=TARGETS[mode], enable_error_hub=enable_error_hub)
