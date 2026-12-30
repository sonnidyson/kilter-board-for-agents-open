"""Talk to the board: runs the Bluetooth worker and turns whatever went wrong into something to do about it."""

from __future__ import annotations

import json
import subprocess
import sys

from . import KilterError, store
from .protocol import Led

SCAN_S = 8.0

CLOSE_APP = (
    "Stand closer, check the board has power, and close the Kilter app on every phone nearby: the board takes one connection at a time."
)
MAC_PERMISSION = (
    "macOS would not let this app use Bluetooth. Open System Settings, Privacy & Security, Bluetooth, and turn on the app "
    "you are running this from (Terminal, iTerm, Claude, Codex, VS Code), then quit and reopen that app. "
    "If it is not in the list, run the same command in the Terminal app and allow Bluetooth when asked. "
    "If an agent ran this in a sandbox, let it run this command outside the sandbox."
)


def _list(boards: list[dict]) -> str:
    return "\n".join(f"  {b['name'] or '(no name)'}   {b['address']}   {b['rssi']} dBm" for b in boards)


def explain(answer: dict) -> str:
    code, detail, boards = answer.get("code"), answer.get("detail", ""), answer.get("boards", [])
    if code == "none":
        return f"No Kilter Board found. {CLOSE_APP}"
    if code == "many":
        return (
            "More than one board is in range, and it is not safe to guess which is yours:\n"
            f"{_list(boards)}\nPick one with: ./kilter scan --use <part of its name or address>"
        )
    if code == "missing":
        others = (
            f"\nOther boards in range:\n{_list(boards)}\nTo switch: ./kilter scan --use <part of its name or address>" if boards else ""
        )
        return f"Your saved board was not found. {CLOSE_APP}{others}"
    if code == "denied":
        return (
            MAC_PERMISSION
            if sys.platform == "darwin"
            else f"This program may not use Bluetooth ({detail}). Allow it in your system settings."
        )
    if code == "off":
        return f"Bluetooth is not available: {detail or 'no adapter found'}. Turn Bluetooth on and try again."
    if code == "connect":
        return f"Found the board but could not connect ({detail}). {CLOSE_APP}"
    if code == "write":
        return f"Connected, but the board stopped listening part way ({detail}). Try again, and stand closer."
    if code == "not_a_board":
        return "Connected, but that device does not take LED messages, so it is not a Kilter Board. Pick another with: ./kilter scan"
    return f"Bluetooth failed: {detail or 'unknown error'}"


def _run(job: dict, timeout: float = 120) -> dict:
    try:
        done = subprocess.run(
            [sys.executable, "-P", "-m", "kilter_board.ble_worker"], input=json.dumps(job), capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        raise KilterError(
            "Bluetooth did not answer. If your computer is asking for permission to use Bluetooth, allow it and run this again."
        ) from None
    if done.returncode < 0 and sys.platform == "darwin":
        raise KilterError(MAC_PERMISSION)
    try:
        answer = json.loads(done.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        last = (done.stderr.strip().splitlines() or ["no output"])[-1]
        raise KilterError(f"Bluetooth failed: {last}") from None
    if not answer["ok"]:
        raise KilterError(explain(answer))
    return answer


def scan(seconds: float = SCAN_S) -> list[dict]:
    return _run({"do": "scan", "seconds": seconds})["boards"]


def remember(board: dict, api: int | None = None) -> dict:
    """Save the board to use from now on. A box that hides its API level this time keeps the one it gave before."""
    from .protocol import api_level

    before = store.settings().get("bluetooth") or {}
    same = before.get("address") == board["address"]
    name = board["name"] or (before.get("name", "") if same else "")
    known = before.get("api") if same and "@" not in board["name"] else None
    saved = {"address": board["address"], "name": name, "api": api or known or api_level(name)}
    if saved != before:
        store.save_settings(bluetooth=saved)
    return saved


def light(leds: list[Led]) -> dict:
    """Light these LEDs on the saved board, or on the only one in range. The lights stay on after we disconnect."""
    saved = store.settings().get("bluetooth") or {}
    answer = _run({"do": "send", "leds": leds, "address": saved.get("address"), "api": saved.get("api"), "seconds": SCAN_S})
    return remember(answer, answer["api"])
