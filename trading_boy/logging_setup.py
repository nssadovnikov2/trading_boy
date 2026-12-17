"""Настройка журнала: консоль и, если задан, вращающийся файл."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

FORMAT = "%(asctime)s %(levelname)-7s %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
MAX_LOG_BYTES = 5_000_000
LOG_BACKUPS = 3


def setup_logging(level: str = "INFO", log_file: Path | None = None) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    console_level = getattr(logging, level.upper(), logging.INFO)
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_file, maxBytes=MAX_LOG_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
        )
        file_handler.setLevel(logging.DEBUG)
        handlers.append(file_handler)
    logging.basicConfig(
        level=logging.DEBUG if log_file is not None else console_level,
        format=FORMAT,
        datefmt=DATE_FORMAT,
        handlers=handlers,
        force=True,
    )
    handlers[0].setLevel(console_level)
    # SDK сам пишет в журнал каждое обращение к API и каждую ошибку. Ошибки робот
    # логирует сам, с контекстом, поэтому журнал SDK заглушаем.
    for name in ("t_tech", "grpc"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
