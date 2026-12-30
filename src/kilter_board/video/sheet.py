"""Pictures to check a reading by eye: one per move, cropped around the climber.

The climb's holds are ringed and named. L and R sit where the model saw each hand.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .contacts import HAND, SEEN

COLOURS = {"start": (0, 255, 0), "hand": (255, 255, 0), "finish": (255, 0, 255), "foot": (0, 165, 255)}
TILE_W, TILE_H, CAPTION, ACROSS, PER_PAGE = 384, 480, 34, 4, 8


def crop_windows(pose: list, size: tuple[int, int]) -> tuple[int, int, np.ndarray]:
    """One crop size for the whole clip, big enough for a full reach, and a steady centre for each picture."""
    W, H = size
    n = len(pose)
    box = np.full((n, 4), np.nan)
    for i, pts in enumerate(pose):
        good = pts[pts[:, 2] > 0.3][:, :2] if pts is not None else []
        if len(good) >= 6:
            box[i] = [*good.min(axis=0), *good.max(axis=0)]
    seen = ~np.isnan(box[:, 0])
    if not seen.any():
        return int(min(W, 0.8 * H)), H, np.tile([W / 2, H / 2], (n, 1))
    h = min(H, 1.7 * np.percentile(np.maximum(box[seen, 3] - box[seen, 1], box[seen, 2] - box[seen, 0]), 90))
    w = 0.8 * h
    if w > W:
        w, h = W, min(H, W / 0.8)
    at, five = np.arange(n), np.ones(5) / 5
    centres = []
    for lo, hi, half, full in ((0, 2, w / 2, W), (1, 3, h / 2, H)):
        c = np.interp(at, at[seen], (box[seen, lo] + box[seen, hi]) / 2)
        centres.append(np.clip(np.convolve(np.pad(c, 2, mode="edge"), five, "valid"), half, full - half))
    return round(w), round(h), np.stack(centres, axis=1)


def _write(img: np.ndarray, text: str, at: tuple[int, int], scale: float = 0.5) -> None:
    cv2.putText(img, text, at, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 4, cv2.LINE_AA)
    cv2.putText(img, text, at, cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), 1, cv2.LINE_AA)


def move_sheets(
    out: Path, paths: list[str], pose: list, reg, board, climb_holds, names: dict[int, str], moments: list[tuple[int, str, int | None]]
) -> list[str]:
    """moments are (picture number, caption, hold to pick out). Gives the names of the files written."""
    w, h, centres = crop_windows(pose, reg.size)
    where = reg.to_image(np.array([[board.holds[p].x, board.holds[p].y] for p, _ in climb_holds]))
    tiles = []
    for i, caption, target in moments:
        img = cv2.imread(paths[i])
        x0 = int(np.clip(round(centres[i][0] - w / 2), 0, max(0, img.shape[1] - w)))
        y0 = int(np.clip(round(centres[i][1] - h / 2), 0, max(0, img.shape[0] - h)))
        crop = img[y0 : y0 + h, x0 : x0 + w]
        kx, ky = TILE_W / crop.shape[1], TILE_H / crop.shape[0]
        tile = cv2.resize(crop, (TILE_W, TILE_H), interpolation=cv2.INTER_CUBIC if kx > 1 else cv2.INTER_AREA)
        for (p, role), (u, v) in zip(climb_holds, where):
            x, y = round((u - x0) * kx), round((v - y0) * ky)
            if 0 <= x < TILE_W and 0 <= y < TILE_H:
                cv2.circle(tile, (x, y), 13, COLOURS[role], 3 if p == target else 1, cv2.LINE_AA)
                _write(tile, names[p], (min(x + 14, TILE_W - 28), max(14, y - 8)))
        for limb, letter in (("lh", "L"), ("rh", "R")):
            little, index = HAND[limb][:2]
            if pose[i] is not None and min(pose[i][little, 2], pose[i][index, 2]) >= SEEN:
                u, v = (pose[i][little, :2] + pose[i][index, :2]) / 2
                _write(tile, letter, (int((u - x0) * kx) - 8, int((v - y0) * ky) + 9), 0.9)
        bar = np.zeros((CAPTION, TILE_W, 3), np.uint8)
        _write(bar, caption, (8, 23), 0.6)
        tiles.append(np.vstack([bar, tile]))
    files = []
    for page, k in enumerate(range(0, len(tiles), PER_PAGE), 1):
        some = tiles[k : k + PER_PAGE]
        some += [np.zeros_like(tiles[0])] * (-len(some) % ACROSS)
        sheet = np.vstack([np.hstack(some[r : r + ACROSS]) for r in range(0, len(some), ACROSS)])
        files.append(f"moves-{page}.jpg")
        cv2.imwrite(str(out / files[-1]), sheet, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return files


def board_check(path: Path, img: np.ndarray, reg, board, climb_holds, names: dict[int, str]) -> None:
    """Every hold drawn where the fit says it is. If the dots sit on the holds, the fit is right."""
    out = img.copy()
    for u, v in reg.to_image(np.array([[h.x, h.y] for h in board.holds.values()])):
        cv2.circle(out, (round(u), round(v)), 3, (255, 255, 255), 1, cv2.LINE_AA)
    for p, role in climb_holds:
        u, v = reg.to_image(np.array([[board.holds[p].x, board.holds[p].y]]))[0]
        cv2.circle(out, (round(u), round(v)), 13, COLOURS[role], 2, cv2.LINE_AA)
        _write(out, names[p], (int(u) + 15, int(v) - 8))
    cv2.imwrite(str(path), out, [cv2.IMWRITE_JPEG_QUALITY, 85])
