"""Архив новостей: датасет «новость + оценка тона» для дашборда и будущей калибровки.

Файл ``news-archive.json`` лежит в корне репозитория и пополняется каждым облачным
проходом (командой ``export-dashboard``). Записи мерджатся по id новости, хвост
обрезается — файл остаётся ограниченного размера. Полный текст новости в архив
не пишется, только заголовок и обобщение: то, по чему считалась оценка.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .broker.api import BrokerAPI
from .sentiment import classify, score_news

logger = logging.getLogger(__name__)

ARCHIVE_VERSION = 1
# Сколько записей держать в архиве (самые старые уходят).
MAX_ITEMS = 5000
# Сколько истории запрашивать у ленты за один раз.
ARCHIVE_LOOKBACK = timedelta(days=7)
# Сколько новостей показывать на дашборде.
DASHBOARD_NEWS_LIMIT = 20

ARCHIVE_PATH = Path("news-archive.json")


def archive_news(api: BrokerAPI, path: Path) -> list[dict[str, Any]]:
    """Забирает свежие новости из ленты, оценивает и вливает в архив.

    Возвращает весь архив — свежие записи первыми. Существующая запись с тем же id
    перезаписывается: словарь тональности меняется, и старые оценки должны обновляться.
    """
    fresh = api.get_news(ARCHIVE_LOOKBACK)
    merged: dict[int, dict[str, Any]] = {item["id"]: item for item in load_archive(path)}
    for news in fresh:
        score = score_news(news.title, news.summary)
        merged[news.id] = {
            "id": news.id,
            "time": news.time.isoformat(),
            "source": news.source,
            "title": news.title,
            "summary": news.summary,
            "instruments": list(news.instruments),
            "priority": news.priority,
            "sentiment": {
                "value": score.value,
                "class": classify(score, news.priority),
                "matched": [[phrase, contribution] for phrase, contribution in score.matched],
            },
        }
    archive = sorted(merged.values(), key=lambda item: item["time"], reverse=True)[:MAX_ITEMS]
    _save(archive, path)
    logger.info("Архив новостей: %d записей (+%d новых)", len(archive), len(fresh))
    return archive


def load_archive(path: Path) -> list[dict[str, Any]]:
    """Читает архив; отсутствующий или повреждённый файл — пустой архив."""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw["items"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("Архив новостей %s не прочитан (%s) — начинаю с пустого", path, exc)
        return []
    return sorted(items, key=lambda item: item["time"], reverse=True)


def recent_news(
    archive: list[dict[str, Any]],
    instrument_ids: tuple[str, ...],
    hours: int,
    now: datetime,
    limit: int = DASHBOARD_NEWS_LIMIT,
) -> list[dict[str, Any]]:
    """Новости по инструментам за последние ``hours`` часов, свежие первыми.

    На сортировку архива не полагаюсь: записи приходят из файла, который мог
    быть написан чем угодно.
    """
    since = (now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)) - timedelta(hours=hours)
    selected = []
    for item in archive:
        if len(selected) >= limit:
            break
        moment = datetime.fromisoformat(item["time"])
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        if moment < since:
            continue
        if not instrument_ids or any(instrument_id in item["instruments"] for instrument_id in instrument_ids):
            selected.append(item)
    return sorted(selected, key=lambda item: item["time"], reverse=True)


def _save(archive: list[dict[str, Any]], path: Path) -> None:
    """Атомарная запись: во временный файл, затем переименование."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps({"version": ARCHIVE_VERSION, "items": archive}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(temporary, path)
