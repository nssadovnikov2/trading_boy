"""Локальный сервер пульта: раздаёт дашборд и принимает команды с кнопок.

Почему так: страница в браузере не может торговать сама — токен в браузер класть
нельзя, а API Т-Банка из браузера недоступен. Сервер принимает команды и
перенаправляет их туда, где живёт токен:

- немедленные действия (закрыть позицию, снять заявки) — ``gh workflow run``:
  выполняется в GitHub Actions, обычно за полминуты-минуту;
- постоянные настройки (выключатель торговли, список инструментов) — файл
  ``control.json``, который коммитится и пушится в репозиторий; следом сервер
  запускает ``tick``, чтобы настройка применилась сразу, а не со следующего часа.

Слушает только 127.0.0.1: пульт доступен с этого компьютера и ниоткуда больше.
Все git/gh-вызовы идут списком аргументов без оболочки и вынесены в ``runner``
— в тестах подменяются, сети не нужно.
"""

from __future__ import annotations

import json
import logging
import subprocess
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from .config import ConfigError
from .control import ControlState, load_control, update_control

logger = logging.getLogger(__name__)

WORKFLOW = "trade.yml"
ACTIONS_URL = "https://github.com/nssadovnikov2/trading_boy/actions/workflows/trade.yml"
# Команды, которые пульт может отправить в облако. Остальное — ошибка запроса.
COMMANDS = frozenset({"tick", "cancel-all", "close-position"})
# git commit для настройки: понятная история репозитория.
_COMMIT_HINTS = {
    "trading_enabled": "разрешение на вход в сделки",
    "instruments": "список инструментов",
}

Runner = Callable[[list[str]], str]
"""Выполняет внешнюю команду и возвращает stdout; при неудаче бросает исключение."""


def default_runner(args: list[str]) -> str:
    result = subprocess.run(args, check=True, capture_output=True, text=True)
    return result.stdout


def control_as_dict(control: ControlState) -> dict[str, Any]:
    return {
        "trading_enabled": control.trading_enabled,
        "instruments": list(control.instruments) if control.instruments is not None else None,
    }


def push_control(runner: Runner, message: str) -> None:
    """Коммитит и пушит ``control.json``. Конфликт с облаком — один rebase и повтор."""
    if not runner(["git", "status", "--porcelain", "--", "control.json"]).strip():
        return  # файла нет или не изменился: пушить нечего
    runner(["git", "add", "control.json"])
    try:
        runner(["git", "commit", "-m", f"Пульт: {message}"])
        runner(["git", "push"])
    except subprocess.CalledProcessError:
        # Облако успело закоммитить раньше нас (например, проход робота):
        # подтягиваем и повторяем один раз.
        runner(["git", "pull", "--rebase"])
        runner(["git", "push"])


def dispatch_workflow(runner: Runner, command: str, figi: str | None = None) -> None:
    args = ["gh", "workflow", "run", WORKFLOW, "-f", f"command={command}"]
    if figi:
        args += ["-f", f"figi={figi}"]
    runner(args)


def handle_control_update(payload: dict[str, Any], control_path: Path, runner: Runner) -> dict[str, Any]:
    """Обновляет настройки управления, пушит и применяет их немедленным тиком."""
    if not isinstance(payload, dict) or not payload:
        raise ValueError("ожидался объект с ключами trading_enabled и/или instruments")
    unknown = sorted(set(payload) - {"trading_enabled", "instruments"})
    if unknown:
        raise ValueError(f"неизвестные ключи: {', '.join(unknown)}")
    try:
        updated = update_control(
            control_path,
            trading_enabled=payload.get("trading_enabled"),
            instruments=payload.get("instruments"),
        )
    except ConfigError as exc:
        raise ValueError(str(exc)) from exc
    notes = [hint for key, hint in _COMMIT_HINTS.items() if key in payload]
    push_control(runner, ", ".join(notes))
    dispatch_workflow(runner, "tick")
    return {
        "ok": True,
        "control": control_as_dict(updated),
        "message": "Настройка сохранена и отправлена роботу — применится в течение минуты.",
    }


def handle_command(payload: dict[str, Any], runner: Runner) -> dict[str, Any]:
    """Отправляет немедленную команду в облако."""
    if not isinstance(payload, dict):
        raise ValueError("ожидался объект")
    command = payload.get("command")
    if command not in COMMANDS:
        raise ValueError(f"неизвестная команда {command!r}; доступны: {', '.join(sorted(COMMANDS))}")
    figi = payload.get("figi")
    if command == "close-position" and not figi:
        raise ValueError("для close-position нужен figi")
    dispatch_workflow(runner, command, figi)
    what = {"tick": "проход", "cancel-all": "снятие заявок", "close-position": "закрытие позиции"}[command]
    return {
        "ok": True,
        "message": f"Команда отправлена ({what}) — выполняется в Actions, обычно около минуты.",
        "actions_url": ACTIONS_URL,
    }


def make_handler(control_path: Path, runner: Runner) -> type[SimpleHTTPRequestHandler]:
    class PultHandler(SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            logger.debug("%s %s", self.address_string(), format % args)

        def end_headers(self) -> None:
            # Дашборд меняется при каждой правке: браузер не должен показывать старые файлы.
            self.send_header("Cache-Control", "no-store")
            super().end_headers()

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", 0))
            return json.loads(self.rfile.read(length) or b"{}")

        def do_GET(self):  # noqa: N802 — имя метода из http.server
            if self.path == "/api/control":
                control = load_control(control_path)
                self._send_json(200, {"ok": True, "control": control_as_dict(control)})
                return
            super().do_GET()

        def do_POST(self):  # noqa: N802
            if self.path == "/api/control":
                self._dispatch(lambda: handle_control_update(self._read_json(), control_path, runner))
                return
            if self.path == "/api/command":
                self._dispatch(lambda: handle_command(self._read_json(), runner))
                return
            self._send_json(404, {"ok": False, "message": "Нет такого запроса."})

        def _dispatch(self, action: Callable[[], dict[str, Any]]) -> None:
            """Одинаковые ошибки для всех запросов пульта: браузер всегда получает
            понятное сообщение, а сервер — продолжает работать."""
            try:
                self._send_json(200, action())
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(400, {"ok": False, "message": str(exc)})
            except subprocess.CalledProcessError as exc:
                reason = (exc.stderr or exc.stdout or "").strip().splitlines()
                hint = reason[-1] if reason else f"команда {exc.cmd[0]} завершилась с кодом {exc.returncode}"
                logger.warning("Пульт: внешняя команда не удалась — %s", hint)
                self._send_json(502, {"ok": False, "message": f"Не удалось выполнить: {hint}"})
            except FileNotFoundError as exc:
                self._send_json(502, {"ok": False, "message": f"Нужная программа не найдена: {exc}"})

    return PultHandler


def run_server(docs_dir: Path, control_path: Path, host: str, port: int, runner: Runner = default_runner) -> None:
    """Запускает сервер пульта. Блокирующий вызов; остановка — Ctrl+C."""
    handler = partial(make_handler(control_path, runner), directory=str(docs_dir))
    server = ThreadingHTTPServer((host, port), handler)
    print(f"Дашборд с пультом: http://{host}:{port}/  (Ctrl+C — остановить)")
    print("Пульт управляет облаком через git и gh; страница без него — просто зеркало.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлен.")
    finally:
        server.server_close()
