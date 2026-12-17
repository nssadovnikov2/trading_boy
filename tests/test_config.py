from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from trading_boy.config import (
    ACCOUNT_ID_ENV,
    REAL_TOKEN_ENV,
    SANDBOX_TOKEN_ENV,
    AppConfig,
    ConfigError,
    Mode,
    NewsConfig,
    Secrets,
    find_account_id,
    load_config,
    parse_env_file,
    resolve_account_id,
    resolve_mode,
    resolve_token,
    set_env_value,
)
from trading_boy.risk import RiskLimits

REPO_ROOT = Path(__file__).resolve().parents[1]


def write_config(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_file_gives_defaults(tmp_path):
    config = load_config(tmp_path / "missing.toml")
    assert config == AppConfig()
    assert config.interval == timedelta(hours=1)


def test_example_config_in_repo_equals_defaults():
    assert load_config(REPO_ROOT / "config.example.toml") == AppConfig()


def test_full_config_is_parsed(tmp_path):
    path = write_config(
        tmp_path,
        """
mode = "real"
account_id = "123"
candle_interval = "15 min"
instruments = ["sber_tqbr", "LKOH_TQBR"]
state_path = "state/x.json"
log_file = ""

[strategy]
fast_period = 10
slow_period = 30

[risk]
order_lots = 2
max_order_lots = 4
max_position_rub = 15000.50

[sandbox]
pay_in_rub = 5000
account_name = "test"

[news]
enabled = false
window_hours = 12
min_score = 1.5
""",
    )
    config = load_config(path)
    assert config.mode is Mode.REAL
    assert config.account_id == "123"
    assert config.candle_interval == "15 min"
    assert config.instruments == ("SBER_TQBR", "LKOH_TQBR")
    assert config.state_path == Path("state/x.json")
    assert config.log_file is None
    assert (config.strategy.fast_period, config.strategy.slow_period) == (10, 30)
    assert config.limits == RiskLimits(
        order_lots=2, max_order_lots=4, max_position_rub=Decimal("15000.50")
    )
    assert config.sandbox.account_name == "test"
    assert config.sandbox.pay_in_rub == Decimal(5000)
    assert config.news == NewsConfig(enabled=False, window_hours=12, min_score=Decimal("1.5"))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('mode = "live"', "mode"),
        ('candle_interval = "2 hours"', "candle_interval"),
        ("instruments = []", "instruments"),
        ('instruments = ["SBER"]', "TICKER_CLASSCODE"),
        ('instruments = "SBER_TQBR"', "instruments"),
        ('acount_id = "1"', "acount_id"),
        ("[strategyy]\nfast_period = 1", "strategyy"),
        ("[strategy]\nfast_period = 10\nslow_period = 5", "fast_period < slow_period"),
        ('[strategy]\nfast_period = "10"', "fast_period"),
        ("[strategy]\nslow_period = 0", "slow_period"),
        ("[risk]\norder_lots = 0", "order_lots"),
        ("[risk]\norder_lots = 10\nmax_order_lots = 5", "max_order_lots"),
        ("[risk]\nmax_position_rub = -1", "max_position_rub"),
        ("[risk]\nmax_position_rub = nan", "max_position_rub"),
        ("[sandbox]\npay_in_rub = 0", "pay_in_rub"),
        ('[sandbox]\naccount_name = ""', "account_name"),
        ('[news]\nenabled = "yes"', "enabled"),
        ("[news]\nwindow_hours = 0", "window_hours"),
        ("[news]\nmin_score = 0", "min_score"),
        ("not valid toml =", "разобрать"),
    ],
)
def test_invalid_config_names_the_problem(tmp_path, text, message):
    with pytest.raises(ConfigError, match=message):
        load_config(write_config(tmp_path, text))


def test_env_file_parsing(tmp_path):
    path = tmp_path / ".env"
    path.write_text(
        '# комментарий\n'
        "\n"
        "TBANK_SANDBOX_TOKEN=abc\n"
        'export TBANK_REAL_TOKEN="q uoted"\n'
        "TBANK_ACCOUNT_ID='123'\n"
        "СТРОКА_БЕЗ_ЗНАКА_РАВНО\n",
        encoding="utf-8",
    )
    assert parse_env_file(path) == {
        SANDBOX_TOKEN_ENV: "abc",
        REAL_TOKEN_ENV: "q uoted",
        ACCOUNT_ID_ENV: "123",
    }


def test_missing_env_file_is_not_an_error(tmp_path):
    assert Secrets(tmp_path / ".env").get(SANDBOX_TOKEN_ENV) == ""


def test_environment_variable_wins_over_env_file(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text(f"{SANDBOX_TOKEN_ENV}=from_file\n", encoding="utf-8")
    monkeypatch.setenv(SANDBOX_TOKEN_ENV, "from_environment")
    assert Secrets(path).get(SANDBOX_TOKEN_ENV) == "from_environment"


def test_sandbox_token_comes_from_file_when_environment_is_empty(tmp_path, monkeypatch):
    monkeypatch.delenv(SANDBOX_TOKEN_ENV, raising=False)
    path = tmp_path / ".env"
    path.write_text(f"{SANDBOX_TOKEN_ENV}=from_file\n", encoding="utf-8")
    assert resolve_token(Secrets(path), Mode.SANDBOX) == "from_file"


def test_missing_token_names_the_variable():
    with pytest.raises(ConfigError, match=SANDBOX_TOKEN_ENV):
        resolve_token(Secrets(None), Mode.SANDBOX)
    with pytest.raises(ConfigError, match=REAL_TOKEN_ENV):
        resolve_token(Secrets(None), Mode.REAL)


def test_real_mode_requires_config_and_flag_together():
    assert resolve_mode(AppConfig(), False) is Mode.SANDBOX
    assert resolve_mode(AppConfig(mode=Mode.REAL), True) is Mode.REAL
    with pytest.raises(ConfigError, match="--real"):
        resolve_mode(AppConfig(), True)
    with pytest.raises(ConfigError, match="--real"):
        resolve_mode(AppConfig(mode=Mode.REAL), False)


def test_account_id_prefers_env_over_config(tmp_path, monkeypatch):
    monkeypatch.delenv(ACCOUNT_ID_ENV, raising=False)
    path = tmp_path / ".env"
    path.write_text(f"{ACCOUNT_ID_ENV}=from_env\n", encoding="utf-8")
    config = AppConfig(account_id="from_config")
    assert resolve_account_id(Secrets(path), config) == "from_env"
    assert resolve_account_id(Secrets(None), config) == "from_config"


def test_missing_account_id_explains_how_to_get_one():
    with pytest.raises(ConfigError, match="setup-sandbox"):
        resolve_account_id(Secrets(None), AppConfig())
    assert find_account_id(Secrets(None), AppConfig()) == ""


def test_set_env_value_updates_existing_line_and_keeps_the_rest(tmp_path):
    path = tmp_path / ".env"
    path.write_text("# токены\nTBANK_SANDBOX_TOKEN=abc\nTBANK_ACCOUNT_ID=\n", encoding="utf-8")
    set_env_value(path, ACCOUNT_ID_ENV, "sb-1")
    assert path.read_text(encoding="utf-8") == "# токены\nTBANK_SANDBOX_TOKEN=abc\nTBANK_ACCOUNT_ID=sb-1\n"


def test_set_env_value_appends_when_the_key_is_absent(tmp_path):
    path = tmp_path / ".env"
    path.write_text("TBANK_SANDBOX_TOKEN=abc\n", encoding="utf-8")
    set_env_value(path, ACCOUNT_ID_ENV, "sb-1")
    assert parse_env_file(path) == {SANDBOX_TOKEN_ENV: "abc", ACCOUNT_ID_ENV: "sb-1"}


def test_set_env_value_creates_the_file(tmp_path):
    path = tmp_path / ".env"
    set_env_value(path, ACCOUNT_ID_ENV, "sb-1")
    assert parse_env_file(path) == {ACCOUNT_ID_ENV: "sb-1"}
