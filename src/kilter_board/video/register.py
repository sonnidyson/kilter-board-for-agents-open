"""Find the board in the picture: spot the lit holds, work out which is which, and line the whole board up.

The phone does not move, so one fit serves the whole clip. The lit holds are the landmarks: bright, coloured,
and at known places. Every pale hold on the board then sharpens the fit.
Pictures are expected at 1280 pixels on the long side; the distances in pixels below assume it.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import cv2
import numpy as np

# OpenCV hue runs from 0 to 179.
HUES = {"start": (45, 78), "hand": (79, 105), "finish": (135, 172), "foot": (10, 38)}
REACH_PX = {"foot": 16.0}  # how far a light may be from where its hold should be
DEFAULT_REACH_PX = 22.0


@dataclass
class Blob:
    role: str
    x: float
    y: float
    area: float
    strength: float


@dataclass
class Registration:
    H: np.ndarray  # board to image
    matches: list[tuple[int, Blob]]  # hold id and the light seen there
    size: tuple[int, int]

    def to_image(self, xy: np.ndarray) -> np.ndarray:
        return project(self.H, xy)


def project(H: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return cv2.perspectiveTransform(np.asarray(pts, np.float64).reshape(-1, 1, 2), H).reshape(-1, 2)


def detect_lights(img: np.ndarray) -> list[Blob]:
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    raw = []
    for role, (low, high) in HUES.items():
        sat, val = (95, 120) if role == "foot" else (110, 130)  # orange lights look duller on camera
        mask = ((h >= low) & (h <= high) & (s >= sat) & (v >= val)).astype(np.uint8) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        n, _, stats, centres = cv2.connectedComponentsWithStats(mask)
        for i in range(1, n):
            x0, y0, w, hh, area = stats[i]
            if area >= 8:
                strength = float(s[y0 : y0 + hh, x0 : x0 + w].mean()) * float(area) ** 0.5
                raw.append(Blob(role, float(centres[i][0]), float(centres[i][1]), float(area), strength))
    # One light often shows as two blobs, either side of its hold: join those that sit together.
    out: list[Blob] = []
    for b in sorted(raw, key=lambda b: -b.strength):
        near = next((o for o in out if o.role == b.role and np.hypot(o.x - b.x, o.y - b.y) < 26), None)
        if near:
            total = near.area + b.area
            near.x = (near.x * near.area + b.x * b.area) / total
            near.y = (near.y * near.area + b.y * b.area) / total
            near.area, near.strength = total, near.strength + b.strength
        else:
            out.append(b)
    return out


def detect_holds(img: np.ndarray) -> np.ndarray:
    """Centres of the pale holds on the dark board: hundreds of extra landmarks."""
    grey = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    mask = cv2.morphologyEx((grey > 120).astype(np.uint8) * 255, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, _, stats, centres = cv2.connectedComponentsWithStats(mask)
    keep = [centres[i] for i in range(1, n) if 40 <= stats[i, 4] <= 1600 and 0.35 < stats[i, 2] / max(1, stats[i, 3]) < 2.8]
    return np.array(keep, np.float64).reshape(-1, 2)


def corners(board) -> np.ndarray:
    left, right, bottom, top = board.edges
    return np.array([[left, bottom], [right, bottom], [right, top], [left, top]], np.float64)


def _plausible(H: np.ndarray, board, size: tuple[int, int]) -> np.ndarray:
    """For a stack of fits: is the board the right way up, the right way round, and a sensible size?"""
    c = np.column_stack([corners(board), np.ones(4)])
    p = np.einsum("nij,kj->nki", H.reshape(-1, 3, 3), c)
    in_front = (p[..., 2] > 1e-6).all(axis=1) | (p[..., 2] < -1e-6).all(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        q = p[..., :2] / p[..., 2:3]
    x, y = q[..., 0], q[..., 1]
    area = 0.5 * np.abs((x * np.roll(y, -1, axis=1) - np.roll(x, -1, axis=1) * y).sum(axis=1))
    upright = (y[:, 2] < y[:, 1]) & (y[:, 3] < y[:, 0]) & (x[:, 1] > x[:, 0]) & (x[:, 2] > x[:, 3])
    full = size[0] * size[1]
    return in_front & upright & np.isfinite(q).all(axis=(1, 2)) & (area > 0.05 * full) & (area < 4 * full)


def _four_point_fits(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Exact fits for many sets of four pairs at once. src (4, 2), dst (n, 4, 2), gives (n, 3, 3)."""
    s, d = src / 100.0, dst / 500.0
    n = len(d)
    A = np.zeros((n, 8, 8))
    x, y = s[:, 0], s[:, 1]
    u, v = d[..., 0], d[..., 1]
    A[:, 0::2, 0], A[:, 0::2, 1], A[:, 0::2, 2] = x, y, 1
    A[:, 1::2, 3], A[:, 1::2, 4], A[:, 1::2, 5] = x, y, 1
    A[:, 0::2, 6], A[:, 0::2, 7] = -u * x, -u * y
    A[:, 1::2, 6], A[:, 1::2, 7] = -v * x, -v * y
    A += 1e-10 * np.eye(8)
    b = np.zeros((n, 8, 1))
    b[:, 0::2, 0], b[:, 1::2, 0] = u, v
    h = np.linalg.solve(A, b)[..., 0]
    H = np.concatenate([h, np.ones((n, 1))], axis=1).reshape(n, 3, 3)
    return np.diag([500.0, 500.0, 1.0]) @ H @ np.diag([0.01, 0.01, 1.0])


def _good_fours(xy: dict[int, np.ndarray]) -> list[tuple[int, ...]]:
    """Sets of four holds, spread wide, to start a fit from.

    Any two lights may be hidden behind the climber, so for every pair there is a set that does without it.
    """

    def spread(four) -> float:
        def area(a, b, c):
            return abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2

        return min(area(*(xy[p] for p in three)) for three in itertools.combinations(four, 3))

    ranked = sorted(((spread(f), f) for f in itertools.combinations(sorted(xy), 4)), reverse=True)
    ranked = [f for s, f in ranked if s > 40.0]
    picked = dict.fromkeys(ranked[:8])
    for hidden in itertools.chain(itertools.combinations(sorted(xy), 1), itertools.combinations(sorted(xy), 2)):
        picked |= dict.fromkeys(itertools.islice((f for f in ranked if not set(hidden) & set(f)), 1))
    return list(picked)


def _assignments(four, roles, xy, lights) -> np.ndarray:
    """Every way to give four holds a light of their own colour that keeps left, right, up and down the right way round."""
    grids = np.meshgrid(*(np.arange(len(lights[roles[p]])) for p in four), indexing="ij")
    pick = np.stack([g.ravel() for g in grids], axis=1)
    pts = np.stack([np.array([[b.x, b.y] for b in lights[roles[p]]])[pick[:, k]] for k, p in enumerate(four)], axis=1)
    ok = np.ones(len(pick), bool)
    for a, b in itertools.combinations(range(4), 2):
        if roles[four[a]] == roles[four[b]]:
            ok &= pick[:, a] != pick[:, b]
        dx, dy = xy[four[b]] - xy[four[a]]
        if abs(dx) > 24:
            ok &= (pts[:, b, 0] - pts[:, a, 0]) * np.sign(dx) > 0
        if abs(dy) > 24:
            ok &= (pts[:, b, 1] - pts[:, a, 1]) * np.sign(dy) < 0  # pixels count downward
    return pts[ok]


def register(img: np.ndarray, board, climb_holds: list[tuple[int, str]]) -> Registration:
    """Line the board up with one picture, from the lit holds of a known climb."""
    size = (img.shape[1], img.shape[0])
    roles = dict(climb_holds)
    want: dict[str, list[int]] = {}
    for p, r in climb_holds:
        want.setdefault(r, []).append(p)
    lights: dict[str, list[Blob]] = {r: [] for r in want}
    for b in sorted(detect_lights(img), key=lambda b: -b.strength):
        if b.role in want and len(lights[b.role]) < max(7, len(want[b.role]) + 3):
            lights[b.role].append(b)
    xy = {p: np.array([board.holds[p].x, board.holds[p].y]) for p in roles}

    # Feet are left out of the starting fits when they can be: their orange is easy to mistake for the board's own trim.
    usable = [p for p, r in climb_holds if lights[r] and r != "foot"]
    if len(usable) < 4:
        usable = [p for p, r in climb_holds if lights[r]]
    if len(usable) < 4:
        raise RuntimeError("fewer than four lit holds could be seen")

    ids = [p for p in roles if lights[roles[p]]]
    board_pts = np.column_stack([np.array([xy[p] for p in ids]), np.ones(len(ids))])
    pools = [np.array([[b.x, b.y] for b in lights[roles[p]]]) for p in ids]
    reach = np.array([REACH_PX.get(roles[p], DEFAULT_REACH_PX) for p in ids])
    hopefuls: list[tuple[float, np.ndarray]] = []
    for four in _good_fours({p: xy[p] for p in usable}):
        pts = _assignments(four, roles, xy, lights)
        if not len(pts):
            continue
        H = _four_point_fits(np.array([xy[p] for p in four]), pts)
        H = H[_plausible(H, board, size)]
        if not len(H):
            continue
        q = np.einsum("nij,kj->nki", H, board_pts)
        q = q[..., :2] / q[..., 2:3]
        miss = np.stack([np.linalg.norm(q[:, k, None] - pool[None], axis=2).min(axis=1) for k, pool in enumerate(pools)], axis=1)
        score = np.clip(1 - (miss / (2 * reach)) ** 2, 0, None).sum(axis=1)
        for i in np.argsort(-score)[:4]:
            hopefuls.append((float(score[i]), H[i]))

    def explain(H: np.ndarray) -> list[tuple[int, Blob]]:
        """The lights this fit accounts for, one per hold."""
        out = []
        for role, pids in want.items():
            at = project(H, np.array([xy[p] for p in pids]))
            pairs = sorted((float(np.hypot(b.x - q[0], b.y - q[1])), i, j) for j, q in enumerate(at) for i, b in enumerate(lights[role]))
            used, done = set(), set()
            for d, i, j in pairs:
                if d <= REACH_PX.get(role, DEFAULT_REACH_PX) and i not in used and j not in done:
                    used.add(i)
                    done.add(j)
                    out.append((pids[j], lights[role][i]))
        return out

    best = None
    for _, H in sorted(hopefuls, key=lambda t: -t[0])[:40]:
        for _ in range(3):  # fit, see what else that explains, fit again
            seen = explain(H)
            if len(seen) < 5:
                break
            src, dst = np.array([xy[p] for p, _ in seen]), np.array([[b.x, b.y] for _, b in seen])
            H2, _ = cv2.findHomography(src, dst, 0)
            if H2 is None or not _plausible(H2, board, size)[0]:
                break
            H = H2
            err = float(np.sqrt(((project(H, src) - dst) ** 2).sum(axis=1).mean()))
            if best is None or (len(seen), -err) > best[0]:
                best = ((len(seen), -err), H, seen)
    if best is None:
        raise RuntimeError("the lights seen do not match the climb")
    _, H, seen = best

    # Sharpen on every hold on the board. The lit ones count for more, because there is no doubt which they are.
    pale = detect_holds(img)
    every = np.array([[h.x, h.y] for h in board.holds.values()])
    src_lit, dst_lit = np.array([xy[p] for p, _ in seen]), np.array([[b.x, b.y] for _, b in seen])
    if len(pale) >= 40:
        for gate in (16.0, 12.0, 9.0, 7.0):
            d = np.linalg.norm(project(H, every)[:, None] - pale[None], axis=2)
            j = d.argmin(axis=1)
            ok = (d[np.arange(len(every)), j] < gate) & (d.argmin(axis=0)[j] == np.arange(len(every)))
            if ok.sum() < 30:
                break
            H2, _ = cv2.findHomography(np.vstack([every[ok]] + [src_lit] * 4), np.vstack([pale[j[ok]]] + [dst_lit] * 4), cv2.RANSAC, 6.0)
            if H2 is not None and _plausible(H2, board, size)[0]:
                H = H2
    return Registration(H, seen, size)


def fit_quality(pale: np.ndarray, reg: Registration, board) -> float:
    """Share of the board's holds that land on something pale: a check that does not use the lights."""
    if not len(pale):
        return 0.0
    at = reg.to_image(np.array([[h.x, h.y] for h in board.holds.values()]))
    return float((np.linalg.norm(at[:, None] - pale[None], axis=2).min(axis=1) < 8.0).mean())


def register_clip(paths: list[str], found: list[bool], board, climb_holds, tries: int = 12, sample_every: int = 20):
    """The one fit that suits most of the clip.

    The phone is often still being propped up as recording starts, and picked up before it stops, so pictures
    from all through the clip are tried and each fit is scored over the whole of it. Gives the fit, the picture
    it came from, its score, and for each picture whether the phone was still where the fit says it was.
    """
    n = len(paths)
    empty = [i for i, f in enumerate(found) if not f]
    pick = sorted({round(k) for k in np.linspace(0, n - 1, tries)} | set(empty[:: max(1, len(empty) // 6)]))
    sample = list(range(0, n, sample_every))
    pale = [detect_holds(cv2.imread(paths[j])) for j in sample]
    best = None
    for i in pick:
        try:
            reg = register(cv2.imread(paths[i]), board, climb_holds)
        except RuntimeError:
            continue
        q = np.array([fit_quality(p, reg, board) for p in pale])
        if best is None or float(np.median(q)) > best[2]:
            best = (reg, i, float(np.median(q)), q)
    if best is None:
        raise RuntimeError("the board could not be found in any picture")
    reg, i, score, q = best
    still = np.interp(np.arange(n), sample, q) > 0.5 * float(np.percentile(q, 75))
    return reg, i, score, still
