"""The only code that touches Bluetooth. Runs as its own short-lived process (see bluetooth.py).

It is separate because macOS kills a process outright when the app it runs under may not use Bluetooth;
this way the command survives and can say what to do. Reads one JSON job on stdin, prints one JSON answer.

Two things were learned on a real board and are built in:
  1. The 20-byte chunks of a message go back to back. Pauses between them make the box drop long messages.
  2. The connection is held for a second after the last chunk. Leaving sooner loses a long message.
Each message is also sent twice, because a repeat is harmless and covers a dropped first one.
"""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass

from . import protocol

REPEATS = 2
GAP_S = 0.3
HOLD_S = 1.0


class Problem(Exception):
    """code is one of: none, many, missing, off, denied, connect, write, not_a_board."""

    def __init__(self, code: str, detail: str = "", boards: list | None = None):
        super().__init__(detail or code)
        self.code, self.detail, self.boards = code, detail, boards or []


@dataclass
class Seen:
    address: str
    name: str
    rssi: int
    device: object = None

    def public(self) -> dict:
        return {"address": self.address, "name": self.name, "rssi": self.rssi}


def is_board(name: str, services: list[str]) -> bool:
    return "kilter" in name.lower() or protocol.SERVICE in [s.lower() for s in services]


async def look(seconds: float, wanted: str | None = None) -> list[Seen]:
    """Boards in range, strongest first. Stops early once the wanted one is heard."""
    from bleak import BleakScanner

    seen: dict[str, Seen] = {}
    heard_wanted = asyncio.Event()

    def heard(device, adv) -> None:
        before = seen.get(device.address)
        name = adv.local_name or device.name or (before.name if before else "")
        if before or is_board(name, adv.service_uuids or []):
            seen[device.address] = Seen(device.address, name, adv.rssi, device)
            if wanted and device.address.lower() == wanted.lower():
                heard_wanted.set()

    async with BleakScanner(heard):
        try:
            await asyncio.wait_for(heard_wanted.wait(), seconds)
        except TimeoutError:
            pass
    return sorted(seen.values(), key=lambda s: -s.rssi)


def choose(boards: list[Seen], wanted: str | None) -> Seen:
    """The board to light. Never guesses between two: the wrong one may have someone on it."""
    if wanted:
        for b in boards:
            if b.address.lower() == wanted.lower():
                return b
        raise Problem("missing", boards=boards)
    if not boards:
        raise Problem("none")
    if len(boards) > 1:
        raise Problem("many", boards=boards)
    return boards[0]


def new_client(board: Seen):
    from bleak import BleakClient

    return BleakClient(board.device, timeout=20.0)


async def write(client, data: bytes, sleep) -> None:
    target = client.services.get_characteristic(protocol.WRITE_TO)
    if target is None:
        raise Problem("not_a_board")
    with_response = "write" in target.properties
    for _ in range(REPEATS):
        for chunk in protocol.chunks(data):
            await client.write_gatt_char(target, chunk, response=with_response)
        await sleep(GAP_S)
    await sleep(HOLD_S)


async def send(job: dict, look=look, new_client=new_client, sleep=asyncio.sleep) -> dict:
    board = choose(await look(job["seconds"], job.get("address")), job.get("address"))
    api = job.get("api") or protocol.api_level(board.name)
    data = protocol.encode([(p, c) for p, c in job["leds"]], api)
    for attempt in (1, 2):
        stage = "connect"
        try:
            async with new_client(board) as client:
                stage = "write"
                await write(client, data, sleep)
            return {**board.public(), "api": api}
        except Problem:
            raise
        except Exception as e:
            if attempt == 2:
                raise Problem(stage, f"{type(e).__name__}: {e}") from e
            await sleep(1.0)
    raise AssertionError("unreachable")


def blame(e: Exception) -> Problem:
    """Why Bluetooth itself would not start, as one of our codes."""
    text = f"{type(e).__name__}: {e} {getattr(e, 'reason', '')}".lower()
    if any(w in text for w in ("denied", "unauthorized", "not authorized", "restricted")):
        return Problem("denied", str(e))
    return Problem("off", str(e))


async def do(job: dict) -> dict:
    try:
        if job["do"] == "scan":
            return {"boards": [b.public() for b in await look(job["seconds"])]}
        return await send(job)
    except Problem:
        raise
    except Exception as e:
        raise blame(e) from e


def main() -> int:
    try:
        answer = {"ok": True, **asyncio.run(do(json.load(sys.stdin)))}
    except Problem as p:
        answer = {"ok": False, "code": p.code, "detail": p.detail, "boards": [b.public() for b in p.boards]}
    print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main())
