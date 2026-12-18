import subprocess

import pytest
from trading_boy.control import ControlState, save_control
from trading_boy.serve import (
    COMMANDS,
    handle_command,
    handle_control_update,
    push_control,
)


class RunnerStub:
    """Запоминает команды; падает на указанной команде заданное число раз."""

    def __init__(self, outputs=None, fail_times=None):
        self.calls = []
        self.outputs = outputs or {}
        self.fail_times = fail_times or {}  # команда -> сколько раз упасть
        self.fail_on = {}  # оставлено для читаемости: считаем в __call__

    def __call__(self, args):
        self.calls.append(list(args))
        key = tuple(args)
        remaining = self.fail_times.get(key, 0)
        if remaining > 0:
            self.fail_times[key] = remaining - 1
            raise subprocess.CalledProcessError(1, args, stderr="rejected")
        return self.outputs.get(key, "")


STATUS_CMD = ("git", "status", "--porcelain", "--", "control.json")


def test_push_control_commits_and_pushes(tmp_path):
    path = tmp_path / "control.json"
    save_control(ControlState(trading_enabled=False), path)
    runner = RunnerStub(outputs={STATUS_CMD: " M control.json\n"})
    push_control(runner, "тест")
    assert runner.calls == [
        ["git", "status", "--porcelain", "--", "control.json"],
        ["git", "add", "control.json"],
        ["git", "commit", "-m", "Пульт: тест"],
        ["git", "push"],
    ]


def test_push_control_skips_commit_when_file_unchanged():
    runner = RunnerStub(outputs={STATUS_CMD: ""})  # чисто
    push_control(runner, "тест")
    assert runner.calls == [["git", "status", "--porcelain", "--", "control.json"]]


def test_push_control_retries_after_push_conflict():
    runner = RunnerStub(
        outputs={STATUS_CMD: " M control.json\n"},
        fail_times={("git", "push"): 1},  # первый push отвергнут, второй проходит
    )
    push_control(runner, "тест")
    commands = [tuple(call[:3]) for call in runner.calls]
    assert ("git", "pull", "--rebase") in commands  # после неудачи — rebase и повтор
    assert sum(1 for call in commands if call == ("git", "push",)) == 2


def test_handle_control_update_writes_commits_and_dispatches(tmp_path):
    path = tmp_path / "control.json"
    runner = RunnerStub(outputs={("git", "status"): " M control.json\n"})
    result = handle_control_update({"trading_enabled": False}, path, runner)
    assert result["ok"] is True
    assert result["control"]["trading_enabled"] is False
    # Файл обновлён, изменения запушены, следом — тик, чтобы применилось сразу.
    from trading_boy.control import load_control
    assert load_control(path).trading_enabled is False
    assert runner.calls[-1][:4] == ["gh", "workflow", "run", "trade.yml"]


def test_handle_control_update_instruments_sets_list(tmp_path):
    path = tmp_path / "control.json"
    runner = RunnerStub(outputs={("git", "status"): " M control.json\n"})
    result = handle_control_update({"instruments": ["sber_tqbr"]}, path, runner)
    assert result["control"]["instruments"] == ["SBER_TQBR"]


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({}, "объект"),
        ({"unknown": 1}, "unknown"),
        ({"trading_enabled": "да"}, "trading_enabled"),
        ({"instruments": ["SBER"]}, "TICKER_CLASSCODE"),
        ("не объект", "объект"),
    ],
)
def test_handle_control_update_rejects_bad_payloads(tmp_path, payload, message):
    with pytest.raises(ValueError, match=message):
        handle_control_update(payload, tmp_path / "control.json", RunnerStub())


def test_handle_command_maps_to_workflow_dispatch():
    runner = RunnerStub()
    result = handle_command({"command": "tick"}, runner)
    assert result["ok"] is True
    assert "Actions" in result["message"] or "actions" in result["actions_url"]
    assert runner.calls[0] == ["gh", "workflow", "run", "trade.yml", "-f", "command=tick"]


def test_handle_command_close_position_passes_figi():
    runner = RunnerStub()
    handle_command({"command": "close-position", "figi": "BBG1"}, runner)
    assert runner.calls[0] == [
        "gh", "workflow", "run", "trade.yml", "-f", "command=close-position", "-f", "figi=BBG1",
    ]


def test_handle_command_rejects_unknown_and_missing_figi():
    with pytest.raises(ValueError, match="неизвестная команда"):
        handle_command({"command": "buy-everything"}, RunnerStub())
    with pytest.raises(ValueError, match="figi"):
        handle_command({"command": "close-position"}, RunnerStub())


def test_command_whitelist():
    assert COMMANDS == frozenset({"tick", "cancel-all", "close-position"})
