"""Video reading, on a drawn board and a made-up climber whose every move is known."""

import numpy as np
import pytest

pytest.importorskip("mediapipe")
cv2 = pytest.importorskip("cv2")

from conftest import hold  # noqa: E402

from kilter_board import KilterError, video  # noqa: E402
from kilter_board.cli import main  # noqa: E402
from kilter_board.video import camera, contacts, moves, register  # noqa: E402

FPS = 8.0
SIZE = (720, 1280)
COLOURS = {"start": (0, 255, 0), "hand": (255, 255, 0), "finish": (255, 0, 255), "foot": (0, 165, 255)}


@pytest.fixture
def scene(library, board, tmp_path):
    return Scene(board, library.find(board, "ladder"), tmp_path)


class Scene:
    """A phone standing off to one side, looking at the board."""

    def __init__(self, board, climb, folder):
        self.board, self.climb, self.folder = board, climb, folder
        self.holds = [(p, board.roles[r].name) for p, r in climb.holds]
        self.K = np.array([[1000.0, 0, 360], [0, 1000.0, 640], [0, 0, 1]])
        self.C = np.array([70.0, 45.0, 170.0])
        ahead = np.array([52.0, 58.0, 0.0]) - self.C
        ahead /= np.linalg.norm(ahead)
        right = np.cross(ahead, [0, 1, 0])
        right /= np.linalg.norm(right)
        self.R = np.stack([right, np.cross(ahead, right), ahead])

    def see(self, x, y, z=0.0):
        p = self.K @ (self.R @ (np.array([x, y, z], float) - self.C))
        return p[:2] / p[2]

    def at(self, p, z=0.0):
        return self.see(self.board.holds[p].x, self.board.holds[p].y, z)

    def draw(self, hidden=(), extra=()) -> np.ndarray:
        img = np.full((SIZE[1], SIZE[0], 3), 25, np.uint8)
        for p in self.board.holds:
            cv2.circle(img, tuple(int(round(v)) for v in self.at(p)), 7, (205, 205, 205), -1, cv2.LINE_AA)
        for p, role in self.holds:
            if p not in hidden:
                cv2.circle(img, tuple(int(round(v)) for v in self.at(p)), 10, COLOURS[role], 4, cv2.LINE_AA)
        for (x, y), role in extra:
            cv2.circle(img, (x, y), 9, COLOURS[role], -1, cv2.LINE_AA)
        return img

    def body(self, spots: dict) -> np.ndarray:
        """33 joints for someone whose limbs are at these places in inches. A limb left out is out of sight."""
        P = np.zeros((33, 3))
        known = np.array(list(spots.values()))
        mid = known.mean(axis=0)
        P[:, :2] = self.see(*mid, 12)
        P[:, 2] = 0.9
        P[0, :2] = self.see(mid[0], known[:, 1].max() + 2, 12)
        for limb, joints in {**contacts.HAND, **contacts.FOOT}.items():
            if limb not in spots:
                P[list(joints), 2] = 0.05
                continue
            x, y = spots[limb]
            for j, drop in zip(joints, (0, 0, 5, 15) if limb in contacts.HAND else (0, 4)):
                P[j, :2] = self.see(x, y - drop if limb in contacts.HAND else y + drop, 2)
        return P

    def film(self, plan: dict, seconds: float, hide=(), swap=()) -> tuple[list[str], list]:
        """plan: limb -> [(time it arrives, hold)]. hide: (limb, from, to). swap: moments the model mixes up the hands."""
        path = str(self.folder / "still.png")
        cv2.imwrite(path, self.draw())
        pose = []
        for i in range(int(seconds * FPS)):
            t, spots = i / FPS, {}
            for limb, steps in plan.items():
                now = [h for when, h in steps if when <= t]
                if now and not any(limb == who and a <= t < b for who, a, b in hide):
                    spots[limb] = (self.board.holds[now[-1]].x, self.board.holds[now[-1]].y)
            if any(abs(t - s) < 0.01 for s in swap) and {"lh", "rh"} <= set(spots):
                spots["lh"], spots["rh"] = spots["rh"], spots["lh"]
            pose.append(self.body(spots))
        return [path] * len(pose), pose

    def read(self, plan, seconds, outcome=None, offset=0.0, **how):
        paths, pose = self.film(plan, seconds, **how)
        return video.analyse(paths, pose, FPS, offset, "clip.mov", self.board, self.climb, outcome)


H1, H2, H3, H4, H5, H6 = (hold(c, r) for c, r in ((4, 3), (6, 3), (5, 5), (7, 7), (5, 9), (6, 12)))
F1, F2, F3 = (hold(c, r) for c, r in ((4, 0), (7, 1), (8, 4)))
SEND = {
    "lh": [(0, H1), (3, H3), (8, H5), (13, H6)],
    "rh": [(0, H2), (5, H4), (10.5, H6)],
    "lf": [(0, F1), (7, H1)],
    "rf": [(0, F2), (6, F3)],
}
FALL = {"lh": [(0, H1), (3, H3)], "rh": [(0, H2), (9, H4)], "lf": [(0, F1)], "rf": [(0, F2)]}
SEND_MOVES = [("lh", H3, 3), ("rh", H4, 5), ("lh", H5, 8), ("rh", H6, 10.5), ("lh", H6, 13)]


def hand_moves(doc):
    return [(m["limb"], m["to"], m["at"]) for m in doc["moves"]]


def assert_moves(doc, want, within=0.3):
    assert [(limb, p) for limb, p, _ in hand_moves(doc)] == [(limb, p) for limb, p, _ in want]
    assert all(abs(got[2] - w[2]) <= within for got, w in zip(hand_moves(doc), want)), hand_moves(doc)


def board_error(scene, reg) -> float:
    xy = np.array([[h.x, h.y] for h in scene.board.holds.values()])
    true = np.array([scene.at(p) for p in scene.board.holds])
    return float(np.abs(reg.to_image(xy) - true).max())


def test_finds_the_board(scene):
    reg = register.register(scene.draw(), scene.board, scene.holds)
    assert board_error(scene, reg) < 1.5 and len(reg.matches) == len(scene.holds)
    cam = camera.from_registration(reg, scene.board)
    assert np.linalg.norm(cam.C - scene.C) < 8
    assert np.linalg.norm(cam.on_plane(scene.at(H4, 2.0), 2.0)[:2] - [64, 64]) < 0.7


def test_finds_the_board_with_lights_hidden_and_a_stray_one(scene):
    img = scene.draw(hidden=(H2, H4), extra=[((90, 1200), "hand"), ((650, 1240), "finish")])
    assert board_error(scene, register.register(img, scene.board, scene.holds)) < 2.5


def test_will_not_read_a_dark_board(scene):
    with pytest.raises(RuntimeError):
        register.register(scene.draw(hidden=[p for p, _ in scene.holds]), scene.board, scene.holds)


def test_reads_a_send(scene):
    doc = scene.read(SEND, 16)
    assert_moves(doc, SEND_MOVES)
    assert (doc["outcome"], doc["outcome_from"]) == ("sent", "video")
    assert doc["start"] == {"lh": H1, "rh": H2, "lf": F1, "rf": F2}
    assert doc["moves"][-1]["match"] and not doc["moves"][0]["match"]
    assert doc["moves"][2]["feet"][0]["limb"] == "rf" and doc["moves"][2]["feet"][0]["to"] == F3
    assert doc["moves"][0]["reach_cm"] == 45 and doc["moves"][0]["direction"] == "up and right"
    folder = video.store.data_dir() / "videos" / doc["id"]
    assert sorted(p.name for p in folder.iterdir()) == ["board.jpg", "moves-1.jpg", "reading.json"]
    assert video.load(doc["id"]) == doc


def test_reads_a_fall_and_takes_your_word_for_it(scene):
    doc = scene.read(FALL, 11)
    assert_moves(doc, [("lh", H3, 3), ("rh", H4, 9)])
    assert doc["outcome"] == "fell"
    assert scene.read(FALL, 11, outcome="sent")["outcome_from"] == "you"


def test_a_hidden_hand_stays_put_until_it_is_seen_elsewhere(scene):
    doc = scene.read(SEND, 16, hide=[("lh", 1.0, 3.5), ("lh", 5.5, 8.5)])
    assert_moves(doc, [("lh", H3, 3.5), *SEND_MOVES[1:2], ("lh", H5, 8.5), *SEND_MOVES[3:]])
    assert doc["moves"][0]["hidden"] == pytest.approx(2.5, abs=0.3) and not doc["moves"][1]["hidden"]


def test_mixed_up_hands_do_not_make_moves(scene):
    assert_moves(scene.read(SEND, 16, swap=[1.5, 4.0, 6.5, 7.0, 9.25, 12.0]), SEND_MOVES)


def test_times_are_in_the_original_clip(scene):
    doc = scene.read(SEND, 16, offset=60.0)
    assert_moves(doc, [(limb, p, t + 60) for limb, p, t in SEND_MOVES])
    assert doc["start_t"] == pytest.approx(60, abs=0.3)


def test_refuses_what_it_cannot_read(scene, library, board):
    with pytest.raises(KilterError, match="could only be followed"):
        video.analyse(["x"] * 10, [None] * 10, FPS, 0, "c", scene.board, scene.climb, None)
    with pytest.raises(KilterError, match="never seen"):
        scene.read({"lh": [(0, H1)], "lf": [(0, F1)], "rf": [(0, F2)]}, 6)
    paths, pose = scene.film(SEND, 6)
    with pytest.raises(KilterError, match="could not be"):
        video.analyse(paths, pose, FPS, 0, "c", board, library.find(board, "corner to corner"), None)


def test_describe_compare_and_the_commands(scene, capsys):
    a, b = scene.read(SEND, 16), scene.read(FALL, 11)
    assert a["id"] != b["id"]
    text = video.describe(a)
    assert "Topped after 5 moves" in text and "left hand to H6 (match)" in text and "moves-1.jpg" in text
    assert "Came off after move 2" in video.describe(b)
    assert "Longest stops: 6.0 s before move 2, 3.0 s getting going" in video.describe(b)
    text = video.compare(a, b)
    assert "Moves in both, in order: 2" in text and "second go waited 4.0 s longer" in text and "only the first go" in text
    assert main(["video", "list"]) == 0 and main(["video", "show", a["id"]]) == 0 and main(["video", "compare", a["id"], b["id"]]) == 0
    assert main(["log", "ladder", "--sent", "--video", a["id"]]) == 0
    capsys.readouterr()
    with pytest.raises(KilterError, match="different climbs"):
        video.compare(a, {**b, "climb": {**b["climb"], "id": "other", "name": "Other"}})


def test_pairs_moves_in_order():
    def go(text):
        return [{"limb": w[0], "to": w[1]} for w in text.split()]

    pairs = moves.pair(go("L1 R2 L3 R4"), go("L1 L9 R2 R4 L5"))
    assert [("".join(a.values()) if a else "-", "".join(b.values()) if b else "-") for a, b in pairs] == [
        ("L1", "L1"), ("-", "L9"), ("R2", "R2"), ("L3", "-"), ("R4", "R4"), ("-", "L5"),
    ]  # fmt: skip


def make_clip(path, seconds, fps=30.0, size=(540, 960)):
    out = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    for i in range(int(seconds * fps)):
        out.write(np.full((size[1], size[0], 3), i % 200, np.uint8))
    out.release()


def test_pictures_from_a_clip(tmp_path):
    clip = tmp_path / "go.mp4"
    make_clip(clip, 5)
    fps, *images = video._pictures(clip, 0, None)
    assert fps == pytest.approx(7.5) and len(images) == 38 and images[0].shape[:2] == (1280, 720)
    _, *part = video._pictures(clip, 1, 3.5)
    assert len(part) == 19
    assert abs(int(part[0].mean()) - 30) <= 4
    with pytest.raises(KilterError, match="too short"):
        list(video._pictures(clip, 4, None))
    (tmp_path / "not.mp4").write_text("no")
    with pytest.raises(KilterError, match="could not be read as a video"):
        list(video._pictures(tmp_path / "not.mp4", 0, None))


def test_long_clips_are_refused(tmp_path):
    clip = tmp_path / "long.mp4"
    make_clip(clip, 160, fps=5.0, size=(64, 64))
    with pytest.raises(KilterError, match="one go at a time"):
        list(video._pictures(clip, 0, None))


def test_read_needs_setting_up(scene, tmp_path):
    with pytest.raises(KilterError, match="video setup"):
        video.read(tmp_path / "x.mp4", scene.board, scene.climb)


def test_the_model_is_checked(data, monkeypatch, tmp_path):
    fake = tmp_path / "model"
    fake.write_bytes(b"not the model")
    monkeypatch.setattr(video, "MODEL_URL", fake.as_uri())
    with pytest.raises(KilterError, match="not the one expected"):
        video.setup()
    assert list((data / "models").iterdir()) == []
