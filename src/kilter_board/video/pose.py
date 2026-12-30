"""Where the climber's joints are in each picture, with Google's MediaPipe Pose Landmarker.

A climber filmed with the whole board in shot is small, so each picture is read twice: once whole to find
people, then again zoomed in on the climber. The zoom follows them from picture to picture. If they are lost,
the search widens in steps and keeps whoever best continues the track. The first pick, when several people are
in shot, is the one highest up, because the climber is the one off the ground.
"""

from __future__ import annotations

import os
from contextlib import contextmanager

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks import python as tasks
from mediapipe.tasks.python import vision


@contextmanager
def quiet():
    """MediaPipe's own C++ log goes straight to the terminal: dozens of lines that mean nothing to a climber."""
    saved, nowhere = os.dup(2), os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, 2)
    try:
        yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)
        os.close(nowhere)


def _box(pts: np.ndarray, w: int, h: int, pad: float = 0.35) -> tuple[int, int, int, int]:
    good = pts[pts[:, 2] > 0.3]
    if len(good) < 6:
        good = pts
    x0, y0, x1, y1 = good[:, 0].min(), good[:, 1].min(), good[:, 0].max(), good[:, 1].max()
    s = max(x1 - x0, y1 - y0) * pad + 20 * (pad > 0)
    return int(max(0, x0 - s)), int(max(0, y0 - s)), int(min(w, x1 + s)), int(min(h, y1 + s))


def _centre(b) -> np.ndarray:
    return np.array([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2])


def _grow(b, k: float, w: int, h: int) -> tuple[int, int, int, int]:
    c, hw, hh = _centre(b), (b[2] - b[0]) * k / 2, (b[3] - b[1]) * k / 2
    return int(max(0, c[0] - hw)), int(max(0, c[1] - hh)), int(min(w, c[0] + hw)), int(min(h, c[1] + hh))


class Follower:
    """Feed it pictures in order; it gives back the climber's 33 joints as (u, v, visibility), or None."""

    def __init__(self, model: str):
        options = vision.PoseLandmarkerOptions(
            base_options=tasks.BaseOptions(model_asset_path=model),
            running_mode=vision.RunningMode.IMAGE,
            num_poses=3,
            min_pose_detection_confidence=0.3,
            min_pose_presence_confidence=0.3,
        )
        self.detector = vision.PoseLandmarker.create_from_options(options)
        self.track = None  # where the climber was last seen
        self.height = None  # how tall they usually look, to tell them from someone else
        self.lost = 0

    def close(self) -> None:
        self.detector.close()

    def _detect(self, image: np.ndarray, ox: int = 0, oy: int = 0, k: float = 1.0) -> list[np.ndarray]:
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        ih, iw = image.shape[:2]
        found = self.detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
        return [np.array([[p.x * iw / k + ox, p.y * ih / k + oy, p.visibility] for p in person]) for person in found.pose_landmarks]

    def _zoom(self, img: np.ndarray, box, target: int = 720) -> list[np.ndarray]:
        x0, y0, x1, y1 = box
        crop = img[y0:y1, x0:x1]
        if min(crop.shape[:2]) < 8:
            return []
        k = min(4.0, target / max(crop.shape[:2]))
        if k > 1.05:
            return self._detect(cv2.resize(crop, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC), x0, y0, k)
        return self._detect(np.ascontiguousarray(crop), x0, y0)

    def _nearest(self, people: list[np.ndarray], w: int, h: int) -> np.ndarray | None:
        """Whoever best continues the track: close to it, and about the same size."""
        ref = self.track

        def cost(pts) -> float:
            b = _box(pts, w, h, 0.0)
            away = np.linalg.norm(_centre(b) - _centre(ref)) / max(ref[2] - ref[0], ref[3] - ref[1], 1)
            return float(away + abs(np.log(max(b[3] - b[1], 1) / max(self.height, 1))))

        best = min(people, key=cost, default=None)
        return best if best is not None and cost(best) < 2.5 else None

    def step(self, img: np.ndarray) -> np.ndarray | None:
        h, w = img.shape[:2]
        best = None
        if self.track is not None:
            for grow in (1.0, 1.8, 3.0):
                best = self._nearest(self._zoom(img, _grow(self.track, grow, w, h)), w, h)
                if best is not None:
                    break
            if best is None:  # the whole picture, in three overlapping bands
                bands = [p for y0 in (0, h // 4, h // 2) for p in self._zoom(img, (0, y0, w, min(h, y0 + h // 2)), 1100)]
                best = self._nearest(bands, w, h)
        else:
            people = self._detect(img)
            if people:
                best = min(people, key=lambda p: (p[23:25, 1].mean(), -np.ptp(p[:, 1])))
                ref = _centre(_box(best, w, h, 0.0))
                closer = self._zoom(img, _box(best, w, h))
                best = min(closer, key=lambda p: np.linalg.norm(_centre(_box(p, w, h, 0.0)) - ref), default=best)
        if best is None:
            self.lost += 1
            if self.lost > 60:  # gone for several seconds: start again
                self.track = self.height = None
            return None
        self.lost = 0
        self.track = _box(best, w, h)
        tight = _box(best, w, h, 0.0)
        tall = float(tight[3] - tight[1])
        self.height = tall if self.height is None else 0.8 * self.height + 0.2 * tall
        return best
