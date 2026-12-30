"""The bytes a Kilter Board's LED box understands. Pure functions, no Bluetooth.

A message is one or more frames:   [1, length, checksum, 2, *payload, 3]
A payload is a command, then LEDs: API 3 uses 3 bytes per LED, API 2 uses 2 bytes per LED.
The box advertises its API level at the end of its name: "Kilter Board#12345@3". No "@" means API 2.
"""

from __future__ import annotations

import re

SERVICE = "4488b571-7806-4df6-bcff-a2897e4953ff"  # what the box advertises
WRITE_TO = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  # Nordic UART, the characteristic that takes the bytes
CHUNK = 20
MAX_PAYLOAD = 255

Led = tuple[int, str]  # position on the string of LEDs, colour as "RRGGBB"


def api_level(name: str) -> int:
    """API level from the advertised name. A box that gave no name is taken to be a current one."""
    if not name:
        return 3
    found = re.search(r"@(\d+)", name)
    return 3 if found and int(found[1]) >= 3 else 2


def _frame(payload: list[int]) -> bytes:
    checksum = ~sum(payload) & 0xFF
    return bytes([1, len(payload), checksum, 2, *payload, 3])


def encode(leds: list[Led], api: int = 3) -> bytes:
    """Bytes that light exactly these LEDs and turn the rest off. An empty list clears the board."""
    only, first, middle, last = (84, 82, 81, 83) if api >= 3 else (80, 78, 77, 79)
    payloads = [[middle]]
    for position, colour in leds:
        r, g, b = (int(colour[i : i + 2], 16) for i in (0, 2, 4))
        if api >= 3:
            if not 0 <= position <= 0xFFFF:
                raise ValueError(f"LED {position} is out of range")
            led = [position & 0xFF, position >> 8, (r >> 5) << 5 | (g >> 5) << 2 | b >> 6]
        else:
            if not 0 <= position <= 0x3FF:
                raise ValueError(f"LED {position} is out of range for an API 2 board")
            led = [position & 0xFF, (r >> 6) << 6 | (g >> 6) << 4 | (b >> 6) << 2 | position >> 8]
        if len(payloads[-1]) + len(led) > MAX_PAYLOAD:
            payloads.append([middle])
        payloads[-1] += led
    if len(payloads) == 1:
        payloads[0][0] = only
    else:
        payloads[0][0], payloads[-1][0] = first, last
    return b"".join(_frame(p) for p in payloads)


def chunks(data: bytes) -> list[bytes]:
    return [data[i : i + CHUNK] for i in range(0, len(data), CHUNK)]
