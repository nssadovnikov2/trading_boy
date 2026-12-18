import pytest
from trading_boy.config import ConfigError
from trading_boy.control import (
    CONTROL_PATH,
    CONTROL_VERSION,
    ControlState,
    load_control,
    save_control,
    update_control,
)


def test_missing_file_gives_defaults(tmp_path):
    control = load_control(tmp_path / "control.json")
    assert control == ControlState()
    assert control.trading_enabled is True
    assert control.instrument_list is None


def test_roundtrip_preserves_fields(tmp_path):
    path = tmp_path / "control.json"
    save_control(ControlState(trading_enabled=False, instruments=("SBER_TQBR", "LKOH_TQBR")), path)
    loaded = load_control(path)
    assert loaded == ControlState(trading_enabled=False, instruments=("SBER_TQBR", "LKOH_TQBR"))
    assert loaded.instrument_list == ("SBER_TQBR", "LKOH_TQBR")
    assert not path.with_name("control.json.tmp").exists()


def test_instruments_are_normalized(tmp_path):
    path = tmp_path / "control.json"
    save_control(ControlState(instruments=("sber_tqbr",)), path)
    assert load_control(path).instrument_list == ("SBER_TQBR",)


def test_broken_file_falls_back_to_defaults(tmp_path):
    path = tmp_path / "control.json"
    path.write_text("{не json", encoding="utf-8")
    assert load_control(path) == ControlState()


@pytest.mark.parametrize(
    "raw",
    [
        "[]",
        '{"version": 2}',
        '{"trading_enabled": "да"}',
        '{"instruments": "SBER"}',
        '{"instruments": [1]}',
        '{"instruments": []}',
        '{"unknown": 1}',
        '{"instruments": ["SBER"]}',
        "{не json",
    ],
)
def test_invalid_file_falls_back_to_defaults(tmp_path, raw):
    # Контракт для робота: что бы ни было в файле, load_control не бросает —
    # сломанное управление не должно останавливать торговлю.
    path = tmp_path / "control.json"
    path.write_text(raw, encoding="utf-8")
    assert load_control(path) == ControlState()


def test_update_control_rejects_bad_ticker(tmp_path):
    path = tmp_path / "control.json"
    with pytest.raises(ConfigError, match="TICKER_CLASSCODE"):
        update_control(path, instruments=["SBER"])
    # Некорректное значение не попало в файл.
    assert load_control(path) == ControlState()


def test_update_control_changes_only_given_fields(tmp_path):
    path = tmp_path / "control.json"
    save_control(ControlState(instruments=("SBER_TQBR",)), path)
    updated = update_control(path, trading_enabled=False)
    assert updated == ControlState(trading_enabled=False, instruments=("SBER_TQBR",))
    # Ни одно поле не указано — файл не меняется, но перезаписывается без ошибки.
    same = update_control(path)
    assert same == updated


def test_update_control_empty_instrument_list_restores_config(tmp_path):
    path = tmp_path / "control.json"
    save_control(ControlState(instruments=("SBER_TQBR",)), path)
    updated = update_control(path, instruments=[])
    assert updated.instruments is None
    assert updated.instrument_list is None


def test_version_constant_is_exported():
    assert CONTROL_VERSION == 1
    assert CONTROL_PATH.name == "control.json"
