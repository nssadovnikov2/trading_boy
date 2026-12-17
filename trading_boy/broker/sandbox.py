"""Счёт в песочнице: создать, пополнить, показать список."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from t_tech.invest.grpc import (
    GetAccountsRequest,
    OpenSandboxAccountRequest,
    SandboxPayInRequest,
)
from t_tech.invest.utils import decimal_to_money

from ..models import BrokerAccount
from .api import to_account, to_decimal


class SandboxAPI:
    """Методы песочницы поверх ``Services`` из ``t_tech.invest.grpc.Client``."""

    def __init__(self, services: Any) -> None:
        self._services = services

    def list_accounts(self) -> list[BrokerAccount]:
        response = self._services.sandbox.get_sandbox_accounts(GetAccountsRequest())
        return [to_account(item) for item in response.accounts]

    def open_account(self, name: str) -> str:
        response = self._services.sandbox.open_sandbox_account(
            OpenSandboxAccountRequest(name=name)
        )
        return response.account_id

    def pay_in(self, account_id: str, amount_rub: Decimal) -> Decimal:
        """Пополняет счёт на сумму в рублях и возвращает итоговый баланс."""
        response = self._services.sandbox.sandbox_pay_in(
            SandboxPayInRequest(
                account_id=account_id,
                amount=decimal_to_money(amount_rub, "RUB"),
            )
        )
        return to_decimal(response.balance) or Decimal(0)
