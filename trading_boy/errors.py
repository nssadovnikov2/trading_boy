"""Ошибки, из-за которых робот останавливается, и понятные описания ошибок API."""

from __future__ import annotations

from grpc import StatusCode
from t_tech.invest.exceptions import InvestError, UnauthenticatedError


class EngineFatal(Exception):
    """Ошибка, после которой продолжать бессмысленно — например, токен не действует."""


# С этими кодами брокера каждое обращение будет падать, пока человек не вмешается.
FATAL_CODES = frozenset({StatusCode.UNAUTHENTICATED, StatusCode.PERMISSION_DENIED})


def is_fatal(exc: Exception) -> bool:
    return isinstance(exc, UnauthenticatedError) or getattr(exc, "code", None) in FATAL_CODES


def describe_api_error(exc: Exception) -> str:
    """Код, текст и идентификатор для поддержки — по ним T-Bank ищет обращение в логах."""
    if not isinstance(exc, InvestError):
        return f"{type(exc).__name__}: {exc}"
    code = getattr(exc, "code", None)
    text = f"{code.name}: {getattr(exc, 'details', '')}" if code is not None else str(exc)
    tracking_id = getattr(getattr(exc, "metadata", None), "tracking_id", None)
    return f"{text} (tracking_id={tracking_id})" if tracking_id else text
