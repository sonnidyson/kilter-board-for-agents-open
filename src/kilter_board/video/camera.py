"""Where the phone was, worked out from the board, so a pixel becomes a point in front of the wall.

Board frame: x right along the wall, y up along the wall, z out of the wall toward the climber, in inches.
The focal length is searched for: the one that explains the board best wins. Assumes square pixels and an
uncropped picture, which holds for phone video.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class Camera:
    K: np.ndarray
    R: np.ndarray  # board to camera
    t: np.ndarray
    C: np.ndarray  # the camera's place in the board frame
    rms_px: float

    def on_plane(self, uv: np.ndarray, z: float) -> np.ndarray | None:
        """Where the line of sight through a pixel meets the plane z inches out from the wall."""
        d = self.R.T @ (np.linalg.inv(self.K) @ np.array([uv[0], uv[1], 1.0]))
        if abs(d[2]) < 1e-9:
            return None
        s = (z - self.C[2]) / d[2]
        return self.C + s * d if s > 0 else None


def solve(board_xy: np.ndarray, image_uv: np.ndarray, size: tuple[int, int]) -> Camera:
    w, h = size
    obj = np.column_stack([board_xy, np.zeros(len(board_xy))]).astype(np.float64)
    img = np.asarray(image_uv, np.float64)
    best = None
    for f in np.geomspace(0.45, 2.6, 60) * max(w, h):
        K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1.0]])
        ok, rvec, tvec = cv2.solvePnP(obj, img, K, None, flags=cv2.SOLVEPNP_IPPE)
        if not ok:
            continue
        ok, rvec, tvec = cv2.solvePnP(obj, img, K, None, rvec, tvec, True, cv2.SOLVEPNP_ITERATIVE)
        proj, _ = cv2.projectPoints(obj, rvec, tvec, K, None)
        err = float(np.sqrt(((proj.reshape(-1, 2) - img) ** 2).sum(axis=1).mean()))
        R, _ = cv2.Rodrigues(rvec)
        C = (-R.T @ tvec).ravel()
        if C[2] > 0 and (best is None or err < best.rms_px):  # the phone is on the climber's side of the wall
            best = Camera(K, R, tvec.ravel(), C, err)
    if best is None:
        raise RuntimeError("could not work out where the camera was")
    return best


def from_registration(reg, board) -> Camera:
    """Uses a grid of points across the whole board, so it is as good as the whole fit and not just the lit holds."""
    left, right, bottom, top = board.edges
    gx, gy = np.meshgrid(np.linspace(left + 8, right - 8, 9), np.linspace(bottom + 4, top - 4, 10))
    xy = np.column_stack([gx.ravel(), gy.ravel()])
    return solve(xy, reg.to_image(xy), reg.size)
