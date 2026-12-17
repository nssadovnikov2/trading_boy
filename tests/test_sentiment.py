import pytest
from trading_boy.sentiment import (
    NEUTRAL_BAND,
    Score,
    classify,
    normalize,
    score_news,
    score_text,
)


def test_normalize_lowercases_strips_punctuation_and_yo():
    assert normalize("Рост!") == "рост"
    assert normalize("«Сбербанк»") == "сбербанк"
    assert normalize("Ёлки-Палки,") == "елки-палки"
    assert normalize("") == ""


def test_positive_headline_scores_positive():
    score = score_text("Сбербанк отчитался о рекордной прибыли и выплатит дивиденды")
    assert score.value == pytest.approx(2.6)  # «рекордной прибыли» + «выплатит дивиденды»
    assert score.is_positive and not score.is_negative
    assert ("рекордной прибыли", 1.6) in score.matched
    assert ("выплатит дивиденды", 1.0) in score.matched
    # Отдельное «прибыли» не посчиталось дважды: фраза съела оба слова.
    assert ("прибыли", 0.6) not in score.matched


def test_negative_headline_scores_negative():
    score = score_text("Чистый убыток и новые санкции давят на бумаги")
    assert score.value == pytest.approx(-3.4)  # «чистый убыток» 1.8 + «новые санкции» 1.6
    assert score.is_negative
    assert ("чистый убыток", -1.8) in score.matched


def test_phrase_beats_single_words():
    score = score_text("Чистый убыток вырос")
    assert ("чистый убыток", -1.8) in score.matched
    assert ("убыток", -1.2) not in score.matched
    assert score.value == pytest.approx(-0.8)  # фраза -1.8, одиночное «вырос» +1.0


def test_amplifier_multiplies_the_next_match():
    plain = score_text("Прибыль упала")
    assert plain.value == pytest.approx(-0.4)  # прибыль +0.6, упала -1.0
    amplified = score_text("Прибыль резко упала")
    assert amplified.value == pytest.approx(-0.9)  # «упала» усилено «резко» ×1.5
    assert dict(amplified.matched)["упала"] == pytest.approx(-1.5)


def test_conflicting_phrases_win_over_words():
    score = score_text("Снижение дивидендов")
    assert score.value == pytest.approx(-1.5)
    assert ("снижение дивидендов", -1.5) in score.matched
    # Позитивное «дивидендов» не в счёте: фраза перекрыла.
    assert ("дивидендов", 0.6) not in score.matched


def test_neutral_text_stays_in_the_band():
    score = score_text("Сбербанк провел заседание совета директоров")
    assert score.value == 0.0
    assert not score.is_positive and not score.is_negative


def test_empty_and_blank_text():
    assert score_text("") == Score(0.0, ())
    assert score_text("   ") == Score(0.0, ())


def test_score_news_combines_title_and_summary():
    score = score_news("Убыток", "рынок в кризисе")
    assert score.value == pytest.approx(-2.6)  # убыток -1.2, кризисе -1.4


def test_classify_bands():
    assert classify(Score(0.0)) == "NEUTRAL"
    assert classify(Score(NEUTRAL_BAND)) == "NEUTRAL"  # граница — нейтрально
    assert classify(Score(0.31)) == "POSITIVE"
    assert classify(Score(-NEUTRAL_BAND)) == "NEUTRAL"
    assert classify(Score(-0.31)) == "NEGATIVE"


def test_priority_narrows_the_neutral_band():
    # Важная по версии брокера новость реже проходит как нейтральная.
    assert classify(Score(0.2)) == "NEUTRAL"
    assert classify(Score(0.2), priority=True) == "POSITIVE"
    assert classify(Score(-0.2), priority=True) == "NEGATIVE"
