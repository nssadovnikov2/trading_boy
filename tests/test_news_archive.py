import json
from datetime import UTC, datetime, timedelta

from trading_boy.models import NewsItem
from trading_boy.news_archive import (
    ARCHIVE_LOOKBACK,
    ARCHIVE_VERSION,
    MAX_ITEMS,
    archive_news,
    load_archive,
    recent_news,
)
from trading_boy.sentiment import classify, score_news

NOW = datetime(2026, 12, 17, 15, tzinfo=UTC)


class FakeNewsAPI:
    """Брокер без сети: только новости, запоминает параметры запроса."""

    def __init__(self, news):
        self.news = news
        self.calls = []

    def get_news(self, lookback, instrument_ids=()):
        self.calls.append((lookback, instrument_ids))
        return self.news


def item(id, hours_ago, title="Сбербанк провел заседание", instruments=("SBER_TQBR",), priority=False):
    return NewsItem(
        id=id,
        source="Т-Инвестиции",
        title=title,
        summary="",
        priority=priority,
        time=NOW - timedelta(hours=hours_ago),
        instruments=instruments,
    )


def test_archive_news_scores_and_saves(tmp_path):
    path = tmp_path / "news-archive.json"
    api = FakeNewsAPI([item(1, 1, "Новые санкции против банка"), item(2, 3, "Рекордная прибыль")])
    archive = archive_news(api, path)
    assert api.calls == [(ARCHIVE_LOOKBACK, ())]  # архив копит новости по всем инструментам
    assert len(archive) == 2
    first, second = archive  # свежие первыми
    assert (first["id"], second["id"]) == (1, 2)
    assert first["sentiment"]["class"] == "NEGATIVE"
    assert first["sentiment"]["value"] == score_news("Новые санкции против банка", "").value
    assert second["sentiment"]["class"] == "POSITIVE"
    assert "matched" in first["sentiment"]
    # Полный текст новости в архив не пишется — только то, по чему считалась оценка.
    assert set(first) == {"id", "time", "source", "title", "summary", "instruments", "priority", "sentiment"}
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved == {"version": ARCHIVE_VERSION, "items": archive}


def test_archive_merges_by_id_and_rescores(tmp_path):
    path = tmp_path / "news-archive.json"
    archive_news(FakeNewsAPI([item(1, 2, "Рекордная прибыль")]), path)
    stale = load_archive(path)[0]
    assert stale["sentiment"]["class"] == "POSITIVE"
    # Тот же id приходит с другим заголовком — запись обновляется, а не дублируется.
    archive = archive_news(FakeNewsAPI([item(1, 2, "Чистый убыток")]), path)
    assert len(archive) == 1
    assert archive[0]["sentiment"]["class"] == "NEGATIVE"
    assert archive[0]["title"] == "Чистый убыток"


def test_archive_caps_the_tail(tmp_path):
    path = tmp_path / "news-archive.json"
    # В архиве уже максимум записей; вливаемая свежая новость вытесняет самую старую.
    # id старых записей не пересекаются с новой, чтобы проверка была чистой.
    old = {
        "version": ARCHIVE_VERSION,
        "items": [
            {
                "id": 1_000_000 + index,
                "time": (NOW - timedelta(hours=100 + index)).isoformat(),
                "source": "",
                "title": f"старая {index}",
                "summary": "",
                "instruments": [],
                "priority": False,
                "sentiment": {"value": 0.0, "class": "NEUTRAL", "matched": []},
            }
            for index in range(MAX_ITEMS)
        ],
    }
    path.write_text(json.dumps(old), encoding="utf-8")
    archive = archive_news(FakeNewsAPI([item(999, 1)]), path)
    assert len(archive) == MAX_ITEMS
    assert archive[0]["id"] == 999  # свежая на месте
    # Вытеснена самая старая запись (последняя по времени), а не произвольная.
    assert all(entry["id"] != 1_000_000 + MAX_ITEMS - 1 for entry in archive)


def test_broken_archive_starts_fresh(tmp_path):
    path = tmp_path / "news-archive.json"
    path.write_text("{не json", encoding="utf-8")
    assert load_archive(path) == []
    archive = archive_news(FakeNewsAPI([item(1, 1)]), path)
    assert [entry["id"] for entry in archive] == [1]


def test_missing_archive_is_empty(tmp_path):
    assert load_archive(tmp_path / "missing.json") == []


def test_no_secrets_in_archive(tmp_path):
    path = tmp_path / "news-archive.json"
    archive_news(FakeNewsAPI([item(1, 1, "санкции")]), path)
    dumped = path.read_text(encoding="utf-8").lower()
    for secret in ("token", "bearer", "tbank_sandbox"):
        assert secret not in dumped


def test_recent_news_filters_by_instrument_window_and_limit():
    archive = [
        {"id": 1, "time": (NOW - timedelta(hours=1)).isoformat(), "instruments": ["SBER_TQBR"],
         "title": "свежая по Сбербанку", "source": "", "summary": "", "priority": False,
         "sentiment": {"value": 0.0, "class": "NEUTRAL", "matched": []}},
        {"id": 2, "time": (NOW - timedelta(hours=2)).isoformat(), "instruments": ["LKOH_TQBR"],
         "title": "по Лукойлу", "source": "", "summary": "", "priority": False,
         "sentiment": {"value": 0.0, "class": "NEUTRAL", "matched": []}},
        {"id": 3, "time": (NOW - timedelta(hours=30)).isoformat(), "instruments": ["SBER_TQBR"],
         "title": "старая за окном", "source": "", "summary": "", "priority": False,
         "sentiment": {"value": 0.0, "class": "NEUTRAL", "matched": []}},
        {"id": 4, "time": (NOW - timedelta(hours=3)).isoformat(), "instruments": [],
         "title": "новость без инструмента", "source": "", "summary": "", "priority": False,
         "sentiment": {"value": 0.0, "class": "NEUTRAL", "matched": []}},
    ]
    selected = recent_news(archive, ("SBER_TQBR",), hours=24, now=NOW)
    assert [entry["id"] for entry in selected] == [1]
    # Без фильтра по инструментам — все новости в окне.
    both = recent_news(archive, (), hours=24, now=NOW)
    assert [entry["id"] for entry in both] == [1, 2, 4]
    limited = recent_news(archive, (), hours=24, now=NOW, limit=2)
    assert [entry["id"] for entry in limited] == [1, 2]


def test_recent_news_naive_time_is_treated_as_utc():
    archive = [
        {"id": 1, "time": "2026-12-17T14:00:00", "instruments": ["SBER_TQBR"],
         "title": "", "source": "", "summary": "", "priority": False,
         "sentiment": {"value": 0.0, "class": "NEUTRAL", "matched": []}},
    ]
    selected = recent_news(archive, ("SBER_TQBR",), hours=24, now=NOW)
    assert [entry["id"] for entry in selected] == [1]
