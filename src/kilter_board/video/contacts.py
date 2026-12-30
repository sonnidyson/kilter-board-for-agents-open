"""Which hold each hand and foot is on, picture by picture, and so the moves.

The joints say roughly where a hand is; the climb says where hands can be. The most likely run of holds
through the clip is found with the Viterbi algorithm, then tidied with a few things that are true of climbing.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np

from .camera import Camera

LIMBS = ("lh", "rh", "lf", "rf")
SEEN = 0.35  # a joint the model is less sure of than this is not used
HOLD_DEPTH = 2.0  # inches a hand or toe sits out from the wall
SPREAD = {"lh": 4.5, "rh": 4.5, "lf": 5.0, "rf": 5.0}  # inches a hand or foot reads from the middle of its hold
OFF = 1.4  # the price of being on no hold, the same as being about 1.7 spreads from one
WORST = 2.5  # the most one picture can say against a hold: the model sometimes swaps arms for a moment
CHANGE = 3.0  # the price of changing hold
GET_ON = 3.0  # the extra price of a hand joining the climb anywhere but a start hold
# MediaPipe joint numbers
HAND = {"lh": (17, 19, 15, 13), "rh": (18, 20, 16, 14)}  # little finger, index, wrist, elbow
FOOT = {"lf": (31, 27), "rf": (32, 28)}  # toe, ankle


@dataclass
class Reading:
    fps: float
    on: dict[str, list[int | None]]  # hold id for each limb in each picture
    seen: dict[str, np.ndarray]  # whether each limb was in sight in each picture
    start: int  # first picture with both hands on
    end: int  # last picture with a hand on
    steps: list[dict]  # every time a hand or foot arrives on a new hold


def smooth(pose: list, still: np.ndarray) -> np.ndarray:
    """(pictures, 33, 3) of u, v and visibility, calmed by a median of three, with gaps of up to three pictures filled."""
    n = len(pose)
    P = np.full((n, 33, 3), np.nan)
    for i, pts in enumerate(pose):
        if pts is not None and still[i]:
            P[i] = pts
    at = np.arange(n)
    for j in range(33):
        ok = ~np.isnan(P[:, j, 0])
        if ok.sum() < 3:
            continue
        since = at - np.maximum.accumulate(np.where(ok, at, -n))
        until = np.minimum.accumulate(np.where(ok, at, 2 * n)[::-1])[::-1] - at
        bridge = ~ok & (since + until - 1 <= 3)
        for k in range(2):
            x = P[:, j, k].copy()
            three = np.stack([x[:-2], x[1:-1], x[2:]])
            calm = x.copy()
            whole = ~np.isnan(three).any(axis=0)
            calm[1:-1][whole] = np.median(three[:, whole], axis=0)
            calm[bridge] = np.interp(at[bridge], at[ok], calm[ok])
            P[:, j, k] = calm
        P[bridge, j, 2] = 0.5
    return P


def _tip(P: np.ndarray, i: int, limb: str) -> np.ndarray | None:
    """The pixel where the limb meets the wall: knuckles for a hand, toe for a foot."""

    def seen(j: int) -> bool:
        return bool(P[i, j, 2] >= SEEN)  # false for NaN

    if limb in HAND:
        little, index, wrist, elbow = HAND[limb]
        if seen(little) and seen(index):
            return (P[i, little, :2] + P[i, index, :2]) / 2
        if seen(wrist):
            return P[i, wrist, :2] + (0.3 * (P[i, wrist, :2] - P[i, elbow, :2]) if seen(elbow) else 0)
        return None
    toe, ankle = FOOT[limb]
    return P[i, toe, :2] if seen(toe) else P[i, ankle, :2] if seen(ankle) else None


def viterbi(dist: np.ndarray, spread: float, starts: np.ndarray | None = None) -> np.ndarray:
    """The likeliest hold in each picture, or -1 for none. dist is (pictures, holds) in inches, NaN where the limb was not seen.

    starts marks the start holds, for hands: a hand gets onto the climb there, so joining it anywhere else costs more.
    """
    n, k = dist.shape
    cost = np.zeros((n, k + 1))
    seen = ~np.isnan(dist).any(axis=1)
    cost[seen, :k] = np.minimum(dist[seen] ** 2 / (2 * spread**2), WORST)
    cost[seen, k] = OFF
    step = np.where(np.eye(k + 1, dtype=bool), 0.0, CHANGE)
    if starts is not None:
        step[k, :k] += np.where(starts, 0.0, GET_ON)
    # Out of sight, every path costs the same. A limb is then taken to stay on its hold until it is seen elsewhere,
    # and one that was on nothing to have got on as soon as it was lost from sight.
    tie = np.where(np.eye(k + 1, dtype=bool), 0.0, -1e-6)
    tie[k, :k] = 1e-6
    total, came = cost[0].copy(), np.zeros((n, k + 1), int)
    for i in range(1, n):
        ways = total[:, None] + step
        came[i] = np.argmin(ways + tie, axis=0)
        total = ways[came[i], np.arange(k + 1)] + cost[i]
    path = np.zeros(n, int)
    path[-1] = int(np.argmin(total))
    for i in range(n - 1, 0, -1):
        path[i - 1] = came[i, path[i]]
    path[path == k] = -1
    return path


def runs(track: list) -> list[tuple]:
    """(hold, first picture, picture after the last) for each stretch on one hold, or on none."""
    out, i = [], 0
    while i < len(track):
        j = i
        while j < len(track) and track[j] == track[i]:
            j += 1
        out.append((track[i], i, j))
        i = j
    return out


def _drop_short(track: list, seen: np.ndarray, least: int) -> None:
    """A limb passing a hold is not using it: it has to be there a while, and be seen there more than once."""
    for hold, i, j in runs(track):
        if hold is not None and (j - i < least or seen[i:j].sum() < 2):
            track[i:j] = [None] * (j - i)


def _tidy(track: list, seen: np.ndarray, fps: float) -> None:
    least, blink = max(2, round(0.4 * fps)), round(0.8 * fps)
    # Nobody goes from A to B and back to A in under 0.8 s: the hand was hidden or swapped for a moment.
    for _ in range(3):
        held = [r for r in runs(track) if r[0] is not None]
        for a, b, c in zip(held, held[1:], held[2:]):
            brief = b[2] - b[1] <= blink or seen[b[1] : b[2]].sum() < least
            if a[0] == c[0] != b[0] and brief and c[1] - a[2] <= 2 * blink:
                track[a[2] : c[1]] = [a[0]] * (c[1] - a[2])
    _drop_short(track, seen, least)
    held = [r for r in runs(track) if r[0] is not None]
    for a, b in itertools.pairwise(held):  # lost from sight for a moment, on the same hold
        if a[0] == b[0] and b[1] - a[2] <= blink and seen[a[2] : b[1]].mean() < 0.5:
            track[a[2] : b[1]] = [a[0]] * (b[1] - a[2])


def read_contacts(pose: list, still: np.ndarray, cam: Camera, board, climb_holds: list[tuple[int, str]], fps: float) -> Reading | None:
    """None when both hands are never on the climb at once."""
    n = len(pose)
    P = smooth(pose, still)
    role = dict(climb_holds)
    feet = list(role)
    hands = [p for p in role if role[p] != "foot"]
    height = {p: board.holds[p].y for p in feet}
    on: dict[str, list] = {}
    seen: dict[str, np.ndarray] = {}
    for limb in LIMBS:
        tips = np.full((n, 2), np.nan)
        for i in range(n):
            uv = _tip(P, i, limb)
            at = cam.on_plane(uv, HOLD_DEPTH) if uv is not None else None
            if at is not None:
                tips[i] = at[:2]
        ids = hands if limb in HAND else feet
        places = np.array([[board.holds[p].x, board.holds[p].y] for p in ids])
        starts = np.array([role[p] == "start" for p in ids]) if limb in HAND else None
        path = viterbi(np.linalg.norm(tips[:, None] - places[None], axis=2), SPREAD[limb], starts)
        on[limb] = [ids[j] if j >= 0 else None for j in path]
        seen[limb] = ~np.isnan(tips[:, 0])
        _tidy(on[limb], seen[limb], fps)
    # A foot above both hands is the model mixing up arms and legs.
    for i in range(n):
        top = max((height[on[h][i]] for h in HAND if on[h][i] is not None), default=None)
        for f in FOOT:
            if top is not None and on[f][i] is not None and height[on[f][i]] >= top:
                on[f][i] = None
    for f in FOOT:
        _drop_short(on[f], seen[f], max(2, round(0.4 * fps)))

    both = [i for i in range(n) if on["lh"][i] is not None and on["rh"][i] is not None]
    if not both:
        return None
    start = both[0]
    end = max(i for i in range(n) if on["lh"][i] is not None or on["rh"][i] is not None)

    steps = []
    for limb in LIMBS:
        track, last, held = on[limb], None, start  # held: the last picture it was seen on its hold
        for i in range(start, end + 1):
            hold = track[i]
            if hold is None:
                continue
            if hold != last and (last is not None or i > start):
                steps.append({"limb": limb, "from": last, "to": hold, "leave": min(i, held + 1) / fps, "arrive": i / fps})
            if hold != last or seen[limb][i]:
                held = i
            last = hold
    steps.sort(key=lambda s: s["arrive"])
    return Reading(fps, on, seen, start, end, steps)


def topped(r: Reading, finish: set[int]) -> bool:
    """Both hands on the finish, or one there for a second."""
    window = range(r.start, r.end + 1)
    either = sum(r.on["lh"][i] in finish or r.on["rh"][i] in finish for i in window)
    matched = sum(r.on["lh"][i] in finish and r.on["rh"][i] in finish for i in window)
    return matched >= 2 or either / r.fps >= 1.0
