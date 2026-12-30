"""A climb as moves. A move is one hand going to a new hold; the feet belong to the hand move they set up.

What is said about a move is only what held up when readings were checked against the video: which hand,
which hold, in what order, and how long was spent in the position before it (good to about a second).
"""

from __future__ import annotations

import math
from collections import Counter

from .contacts import LIMBS, Reading

LIMB = {"lh": "left hand", "rh": "right hand", "lf": "left foot", "rf": "right foot"}
LONGEST_REACH_S = 1.5  # a hand gone for longer was hidden from the camera, not reaching
SMALLEST_GAP_S = 3.0  # differences in time smaller than this are within what a video can measure


def _stance(r: Reading, t0: float, t1: float) -> dict[str, int | None]:
    """The hold each limb was on for most of a stretch of time. A moment's dropout does not change a position."""
    inside = [i for i in range(r.start, r.end + 1) if t0 <= i / r.fps <= t1]
    if not inside:
        inside = [min(range(r.start, r.end + 1), key=lambda i: abs(i / r.fps - t0))]
    out = {}
    for limb in LIMBS:
        count = Counter(r.on[limb][i] for i in inside)
        out[limb] = max(count, key=lambda h: (count[h], h is not None))
    return out


def _direction(dx: float, dy: float) -> str:
    up = "up" if dy >= 15 else "down" if dy <= -15 else ""
    side = "right" if dx >= 15 else "left" if dx <= -15 else ""
    return " and ".join(w for w in (up, side) if w)


def story(r: Reading, board, climb_holds: list[tuple[int, str]]) -> dict:
    """The start position, every move, and the last position, with hold ids and times in seconds of the clip read."""
    role = dict(climb_holds)
    start_t, end_t = r.start / r.fps, r.end / r.fps
    hands = [s for s in r.steps if s["limb"] in ("lh", "rh") and role[s["to"]] != "start" and s["from"] != s["to"]]
    feet = [s for s in r.steps if s["limb"] in ("lf", "rf") and s["from"] != s["to"]]

    def left_at(s: dict) -> float:
        return s["arrive"] - 0.3 if s["arrive"] - s["leave"] > LONGEST_REACH_S else s["leave"]

    first = left_at(hands[0]) if hands else end_t
    start = _stance(r, max(start_t, first - 0.8), max(start_t + 0.1, first - 0.02))
    moves = []
    for n, s in enumerate(hands, 1):
        limb, other = s["limb"], "rh" if s["limb"] == "lh" else "lh"
        since = hands[n - 2]["arrive"] if n > 1 else start_t
        left = max(since, left_at(s))
        next_left = left_at(hands[n]) if n < len(hands) else end_t
        before = _stance(r, max(since, left - 0.6), max(since, left - 0.02)) | {limb: s["from"]}
        after = _stance(r, s["arrive"] + 0.1, max(s["arrive"] + 0.2, min(s["arrive"] + 1, next_left - 0.05))) | {limb: s["to"]}
        move = {
            "n": n,
            "limb": limb,
            "from": s["from"],
            "to": s["to"],
            "match": s["to"] in (before[other], after[other]),
            "at": round(s["arrive"], 2),
            "wait": round(s["arrive"] - since, 2),
            "hidden": round(s["arrive"] - max(since, s["leave"]), 2) if s["arrive"] - s["leave"] > LONGEST_REACH_S else 0,
            "feet": [{"limb": f["limb"], "to": f["to"], "at": round(f["arrive"], 2)} for f in feet if since < f["arrive"] <= s["arrive"]],
            "after": after,
        }
        if s["from"] is not None:
            a, b = board.holds[s["from"]], board.holds[s["to"]]
            dx, dy = (b.x - a.x) * 2.54, (b.y - a.y) * 2.54
            move |= {"reach_cm": round(math.hypot(dx, dy)), "direction": _direction(dx, dy)}
        moves.append(move)
    return {"start_t": round(start_t, 2), "end_t": round(end_t, 2), "start": start, "moves": moves}


# ---------- in words ----------


def _secs(v: float) -> str:
    return f"{v:.1f} s"


def move_line(m: dict, name) -> str:
    text = f"{m['n']:>2}. {m['at']:>5.1f} s  {LIMB[m['limb']]} to {name(m['to'])}"
    text += " (match)" if m["match"] else ""
    if m.get("reach_cm"):
        text += f", {m['reach_cm']} cm{' ' + m['direction'] if m['direction'] else ''} from {name(m['from'])}"
    text += f". {_secs(m['wait'])} {'getting going' if m['n'] == 1 else 'in the position before it'}"
    last = {f["limb"]: f for f in m["feet"]}
    if last:
        text += "; feet as read: " + ", ".join(
            f"{LIMB[f['limb']]} to {name(f['to'])}" for f in sorted(last.values(), key=lambda f: f["at"])
        )
    if m["hidden"]:
        text += f". It was out of sight for {_secs(m['hidden'])} first, so it may have got there sooner"
    return text + "."


def ending(s: dict, outcome: str) -> str:
    n = len(s["moves"])
    count = f"{n} move{'' if n == 1 else 's'}"
    if outcome == "sent":
        return f"Topped after {count}."
    held = s["end_t"] - (s["moves"][-1]["at"] if n else s["start_t"])
    return f"Came off after {'move ' + str(n) if n else 'the start'}, {_secs(held)} after arriving there."


def pair(a: list[dict], b: list[dict]) -> list[tuple[dict | None, dict | None]]:
    """Two goes lined up: the longest run of moves, in order, where the same hand goes to the same hold."""

    def same(i: int, j: int) -> bool:
        return (a[i]["limb"], a[i]["to"]) == (b[j]["limb"], b[j]["to"])

    best = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in reversed(range(len(a))):
        for j in reversed(range(len(b))):
            best[i][j] = best[i + 1][j + 1] + 1 if same(i, j) else max(best[i + 1][j], best[i][j + 1])
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        if same(i, j):
            out.append((a[i], b[j]))
            i, j = i + 1, j + 1
        elif best[i + 1][j] >= best[i][j + 1]:
            out.append((a[i], None))
            i += 1
        else:
            out.append((None, b[j]))
            j += 1
    return out + [(m, None) for m in a[i:]] + [(None, m) for m in b[j:]]
