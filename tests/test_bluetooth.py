import asyncio
import json
import subprocess
from types import SimpleNamespace

import pytest

from kilter_board import KilterError, ble_worker, bluetooth, protocol, store
from kilter_board.ble_worker import Problem, Seen

BOARD = Seen("AA:BB", "Kilter Board#1@3", -50)
OTHER = Seen("CC:DD", "Kilter Board#2@2", -70)
LEDS = [(i, "00FF00") for i in range(100)]


class Client:
    """Stands in for a board: keeps every byte it is sent."""

    def __init__(self, properties=("write",), fail_connects=0, fail_writes=0, has_target=True):
        self.properties, self.fail_connects, self.fail_writes = properties, fail_connects, fail_writes
        self.has_target, self.sent, self.connects, self.open = has_target, [], 0, False
        target = SimpleNamespace(properties=list(properties))
        self.services = SimpleNamespace(get_characteristic=lambda uuid: target if has_target and uuid == protocol.WRITE_TO else None)

    async def __aenter__(self):
        self.connects += 1
        if self.connects <= self.fail_connects:
            raise OSError("no answer")
        self.open = True
        return self

    async def __aexit__(self, *_):
        self.open = False

    async def write_gatt_char(self, _target, chunk, response):
        assert self.open
        if self.fail_writes:
            self.fail_writes -= 1
            raise OSError("gone")
        self.sent.append((bytes(chunk), response))


def send(client, boards=(BOARD,), address=None, api=None, leds=LEDS):
    pauses = []

    async def look(_seconds, _wanted):
        return list(boards)

    async def sleep(s):
        pauses.append((s, client.open))

    job = {"leds": leds, "seconds": 1, "address": address, "api": api}
    return asyncio.run(ble_worker.send(job, look, lambda _b: client, sleep)), pauses


def test_sends_the_whole_message_twice_and_waits_before_leaving():
    client = Client()
    answer, pauses = send(client)
    assert b"".join(c for c, _ in client.sent) == protocol.encode(LEDS, 3) * 2
    assert all(len(c) <= 20 and response for c, response in client.sent)
    assert pauses == [(0.3, True), (0.3, True), (1.0, True)]
    assert answer == {"address": "AA:BB", "name": BOARD.name, "rssi": -50, "api": 3}


def test_uses_the_boards_own_api_level_unless_told():
    client = Client(properties=("write-without-response",))
    send(client, [OTHER])
    assert b"".join(c for c, _ in client.sent) == protocol.encode(LEDS, 2) * 2
    assert not any(response for _, response in client.sent)
    client = Client()
    send(client, [OTHER], api=3)
    assert b"".join(c for c, _ in client.sent) == protocol.encode(LEDS, 3) * 2


def test_tries_once_more():
    client = Client(fail_connects=1)
    send(client)
    assert client.connects == 2 and client.sent
    with pytest.raises(Problem) as e:
        send(Client(fail_connects=2))
    assert e.value.code == "connect"
    with pytest.raises(Problem) as e:
        send(Client(fail_writes=2))
    assert e.value.code == "write"


def test_never_guesses_a_board():
    client = Client()
    for boards, address, code in (([], None, "none"), ([BOARD, OTHER], None, "many"), ([OTHER], "AA:BB", "missing")):
        with pytest.raises(Problem) as e:
            send(client, boards, address)
        assert e.value.code == code
    assert not client.connects
    answer, _ = send(client, [OTHER, BOARD], "aa:bb")
    assert answer["address"] == "AA:BB"


def test_not_a_board():
    with pytest.raises(Problem) as e:
        send(Client(has_target=False))
    assert e.value.code == "not_a_board"


def test_blame():
    from bleak.exc import BleakBluetoothNotAvailableError
    from bleak.exc import BleakBluetoothNotAvailableReason as Why

    assert ble_worker.blame(BleakBluetoothNotAvailableError("no", Why.DENIED_BY_USER)).code == "denied"
    assert ble_worker.blame(BleakBluetoothNotAvailableError("no", Why.POWERED_OFF)).code == "off"


def test_is_board():
    assert ble_worker.is_board("KILTER BOARD", [])
    assert ble_worker.is_board("", [protocol.SERVICE.upper()])
    assert not ble_worker.is_board("Headphones", ["1234"])


@pytest.mark.parametrize("code", ["none", "many", "missing", "denied", "off", "connect", "write", "not_a_board", "new"])
def test_every_problem_is_explained(code):
    text = bluetooth.explain({"code": code, "detail": "why", "boards": [BOARD.public(), OTHER.public()]})
    assert len(text) > 20 and "None" not in text
    if code == "many":
        assert "AA:BB" in text and "CC:DD" in text


def done(returncode=0, stdout="", stderr=""):
    return lambda *a, **k: subprocess.CompletedProcess(a, returncode, stdout, stderr)


def test_worker_killed_by_macos(data, monkeypatch):
    monkeypatch.setattr(bluetooth.sys, "platform", "darwin")
    monkeypatch.setattr(bluetooth.subprocess, "run", done(-6))
    with pytest.raises(KilterError, match="Privacy & Security"):
        bluetooth.scan()


def test_worker_crash_and_silence(data, monkeypatch):
    monkeypatch.setattr(bluetooth.subprocess, "run", done(1, "", "Traceback\nImportError: nope"))
    with pytest.raises(KilterError, match="ImportError: nope"):
        bluetooth.scan()

    def slow(*_a, **_k):
        raise subprocess.TimeoutExpired("x", 1)

    monkeypatch.setattr(bluetooth.subprocess, "run", slow)
    with pytest.raises(KilterError, match="did not answer"):
        bluetooth.scan()


def test_light_remembers_the_board(data, monkeypatch):
    jobs = []

    def run(_command, input, **_k):
        jobs.append(json.loads(input))
        return subprocess.CompletedProcess([], 0, json.dumps({"ok": True, **BOARD.public(), "api": 3}), "")

    monkeypatch.setattr(bluetooth.subprocess, "run", run)
    bluetooth.light([(1, "00FF00")])
    assert jobs[0]["address"] is None
    assert store.settings()["bluetooth"] == {"address": "AA:BB", "name": BOARD.name, "api": 3}
    bluetooth.light([])
    assert jobs[1]["address"] == "AA:BB" and jobs[1]["api"] == 3


def test_a_name_heard_without_its_level_keeps_the_known_one(data):
    bluetooth.remember({"address": "CC:DD", "name": "Kilter Board#2@3"})
    assert bluetooth.remember({"address": "CC:DD", "name": "Kilter Board"})["api"] == 3
    assert bluetooth.remember({"address": "EE:FF", "name": "Kilter Board"})["api"] == 2


def test_the_worker_starts_and_answers():
    """The real process, with a job it refuses before it touches Bluetooth."""
    import sys

    out = subprocess.run(
        [sys.executable, "-P", "-m", "kilter_board.ble_worker"], input="not json", capture_output=True, text=True, timeout=60
    )
    assert "JSONDecodeError" in out.stderr
