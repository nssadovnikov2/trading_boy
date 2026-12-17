import pytest
from trading_boy.cli import main

COMMANDS = ("setup-sandbox", "check", "run", "status", "export-dashboard", "cancel-all", "backtest")


def isolated(tmp_path, monkeypatch, config_text='log_file = ""\n'):
    """Аргументы командной строки, ведущие во временную папку: тесты не трогают репозиторий."""
    config = tmp_path / "config.toml"
    config.write_text(config_text, encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")
    for name in ("TBANK_SANDBOX_TOKEN", "TBANK_REAL_TOKEN", "TBANK_ACCOUNT_ID"):
        monkeypatch.delenv(name, raising=False)
    return ["--config", str(config), "--env", str(env)]


def test_help_lists_commands(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])
    assert exit_info.value.code == 0
    output = capsys.readouterr().out
    for command in COMMANDS:
        assert command in output


def test_run_without_token_names_the_missing_variable(tmp_path, monkeypatch, capsys):
    assert main([*isolated(tmp_path, monkeypatch), "run"]) == 2
    assert "TBANK_SANDBOX_TOKEN" in capsys.readouterr().err


def test_missing_account_id_points_to_setup_sandbox(tmp_path, monkeypatch, capsys):
    args = isolated(tmp_path, monkeypatch)
    monkeypatch.setenv("TBANK_SANDBOX_TOKEN", "sandbox-token")
    assert main([*args, "run"]) == 2
    assert "setup-sandbox" in capsys.readouterr().err


def test_real_flag_needs_real_mode_in_config(tmp_path, monkeypatch, capsys):
    args = isolated(tmp_path, monkeypatch)
    monkeypatch.setenv("TBANK_REAL_TOKEN", "real-token")
    assert main([*args, "run", "--real"]) == 2
    assert "--real" in capsys.readouterr().err


def test_real_mode_in_config_needs_the_flag(tmp_path, monkeypatch, capsys):
    args = isolated(tmp_path, monkeypatch, 'mode = "real"\nlog_file = ""\n')
    monkeypatch.setenv("TBANK_REAL_TOKEN", "real-token")
    assert main([*args, "run"]) == 2
    assert "--real" in capsys.readouterr().err


def test_setup_sandbox_refuses_in_real_mode(tmp_path, monkeypatch, capsys):
    args = isolated(tmp_path, monkeypatch, 'mode = "real"\nlog_file = ""\n')
    monkeypatch.setenv("TBANK_SANDBOX_TOKEN", "sandbox-token")
    assert main([*args, "setup-sandbox"]) == 2
    assert "setup-sandbox" in capsys.readouterr().err


def test_backtest_rejects_too_short_period(tmp_path, monkeypatch, capsys):
    args = isolated(tmp_path, monkeypatch)
    monkeypatch.setenv("TBANK_SANDBOX_TOKEN", "sandbox-token")
    assert main([*args, "backtest", "--days", "1"]) == 2
    assert "--days" in capsys.readouterr().err


def test_unknown_config_key_is_reported(tmp_path, monkeypatch, capsys):
    args = isolated(tmp_path, monkeypatch, "intervals = \"1 hour\"\n")
    assert main([*args, "check"]) == 2
    assert "intervals" in capsys.readouterr().err


def test_export_dashboard_without_token_names_the_missing_variable(tmp_path, monkeypatch, capsys):
    args = isolated(tmp_path, monkeypatch)
    assert main([*args, "export-dashboard"]) == 2
    assert "TBANK_SANDBOX_TOKEN" in capsys.readouterr().err


def test_export_dashboard_out_path_is_accepted_by_the_parser(tmp_path, monkeypatch, capsys):
    args = isolated(tmp_path, monkeypatch)
    out = tmp_path / "fresh" / "data.json"
    assert main([*args, "export-dashboard", "--out", str(out)]) == 2  # нет токена — до записи не дойдёт
    assert not out.exists()
