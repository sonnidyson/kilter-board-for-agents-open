"""Read the moves from a phone video of someone on a lit climb. Optional, and all on this computer.

The library says where every hold is and which ones the climb uses; the lights in the clip say where the board
is in the picture; a pose model says where the hands and feet are. Together: which hand went to which hold, when.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path

from .. import KilterError, store

MODEL_URL = "https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_heavy/float16/1/pose_landmarker_heavy.task"
MODEL_SHA256 = "64437af838a65d18e5ba7a0d39b465540069bc8aae8308de3e318aad31fcbc7b"
LONG_SIDE = 1280  # every picture is brought to this size, which the pixel distances in register.py assume
RATE = 8.0  # pictures read per second of clip
LONGEST_S = 150
HOW_TO_FILM = "Prop the phone up so it does not move, facing the board, with the whole board in shot and the climb lit."


def model_path() -> Path:
    custom = os.environ.get("KILTER_POSE_MODEL")
    return Path(custom).expanduser() if custom else store.data_dir() / "models" / "pose_landmarker_heavy.task"


def _packages() -> bool:
    return all(importlib.util.find_spec(m) for m in ("cv2", "mediapipe", "numpy"))


def ready() -> bool:
    return _packages() and model_path().exists()


def setup() -> str:
    """Install the extra packages, then fetch the pose model from Google and check it is the one expected."""
    if not _packages():
        print("Installing what video needs: 70 to 140 MB, then a 31 MB model.", file=sys.stderr, flush=True)
        root = Path(__file__).resolve().parents[3]
        in_repo, uv = (root / "pyproject.toml").exists(), shutil.which("uv")
        if in_repo and uv:
            command = [uv, "sync", "--project", str(root), "--no-dev", "--inexact", "--quiet", "--extra", "video"]
            env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
        else:
            wants = ["-e", f"{root}[video]"] if in_repo else ["mediapipe", "numpy", "opencv-contrib-python"]
            command, env = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", *wants], None
        if subprocess.run(command, env=env, stdout=sys.stderr).returncode:
            raise KilterError(
                "The video packages did not install. They need an Apple silicon Mac, Windows or 64-bit Linux. Everything else works without them."
            )
    path = model_path()
    if not path.exists():
        print("Fetching Google's pose model: 31 MB.", file=sys.stderr, flush=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        try:
            with urllib.request.urlopen(MODEL_URL, timeout=60) as r, part.open("wb") as f:
                shutil.copyfileobj(r, f)
            if hashlib.sha256(part.read_bytes()).hexdigest() != MODEL_SHA256:
                raise KilterError("the file is not the one expected")
            os.replace(part, path)
        except Exception as e:
            raise KilterError(f"The pose model could not be fetched: {e}. It comes from {MODEL_URL}") from e
        finally:
            part.unlink(missing_ok=True)
    return f"Video is ready. {HOW_TO_FILM}"


# ---------- reading a clip ----------


def _pictures(clip: Path, start: float, end: float | None):
    """Pictures from the clip, about eight a second, all the same size. Yields (seconds into the clip, picture)."""
    import cv2

    cap = cv2.VideoCapture(str(clip))
    try:
        fps, total = cap.get(cv2.CAP_PROP_FPS), int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if not cap.isOpened() or not fps or fps <= 0 or total < 2:
            raise KilterError(f"{clip.name} could not be read as a video.")
        long = total / fps
        stop = min(long, end if end is not None else long)
        if stop - start < 2:
            raise KilterError(f"That leaves {max(0, stop - start):.0f} seconds of a {long:.0f} second clip, which is too short to read.")
        if stop - start > LONGEST_S:
            raise KilterError(f"That is {stop - start:.0f} seconds. Read one go at a time, up to {LONGEST_S}: add --start and --end.")
        every = max(1, round(fps / RATE))
        yield fps / every
        i = -1
        while cap.grab():
            i += 1
            if i < start * fps or (i - round(start * fps)) % every:
                continue
            if i > stop * fps:
                break
            ok, img = cap.retrieve()
            if not ok:
                continue
            k = LONG_SIDE / max(img.shape[:2])
            if abs(k - 1) > 0.02:
                img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
            yield img
    finally:
        cap.release()


def _new_folder(name: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "climb"
    base = store.data_dir() / "videos"
    base.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        out = base / f"{datetime.now():%Y-%m-%d}-{slug}-{n}"
        try:
            out.mkdir()
            return out
        except FileExistsError:
            n += 1


def read(clip: Path, board, climb, outcome: str | None = None, start: float = 0.0, end: float | None = None, say=lambda s: None) -> dict:
    if not ready():
        raise KilterError("Video is not set up yet. Run: ./kilter video setup")
    if not clip.is_file():
        raise KilterError(f"There is no file at {clip}")
    import cv2

    from .pose import Follower, quiet

    with tempfile.TemporaryDirectory(prefix="kilter-") as tmp:
        pictures = _pictures(clip, start, end)
        fps = next(pictures)
        say("Finding the climber. This takes about as long as the clip, or a bit more.")
        paths, pose = [], []
        with quiet():
            follower = Follower(str(model_path()))
            try:
                for i, img in enumerate(pictures):
                    paths.append(str(Path(tmp) / f"{i:05d}.jpg"))
                    cv2.imwrite(paths[-1], img, [cv2.IMWRITE_JPEG_QUALITY, 92])
                    pose.append(follower.step(img))
            finally:
                follower.close()
        return analyse(paths, pose, fps, start, clip.name, board, climb, outcome, say)


def analyse(paths: list[str], pose: list, fps: float, offset: float, clip_name: str, board, climb, outcome, say=lambda s: None) -> dict:
    """From pictures and joints to a saved reading. Times in the result are seconds into the original clip."""
    import cv2

    from ..library import labels
    from .camera import from_registration
    from .contacts import read_contacts, topped
    from .moves import LIMB, story
    from .register import HUES, register_clip
    from .sheet import board_check, move_sheets

    seen = sum(p is not None for p in pose) / max(1, len(pose))
    if seen < 0.4:
        raise KilterError(f"The climber could only be followed for {seen:.0%} of the clip. {HOW_TO_FILM}")
    holds = [(p, board.roles[r].name) for p, r in climb.holds]
    if any(role not in HUES for _, role in holds):
        raise KilterError(f"Video does not work with the light colours of the {board.name}.")
    say("Finding the board from its lights.")
    try:
        reg, frame, fit, still = register_clip(paths, [p is not None for p in pose], board, holds)
        cam = from_registration(reg, board)
    except RuntimeError as e:
        raise KilterError(f'The board could not be found: {e}. Is "{climb.name}" the climb that was lit? {HOW_TO_FILM}') from e
    if fit < 0.45:
        raise KilterError(f"The board could not be lined up well enough to trust ({fit:.0%} of its holds matched). {HOW_TO_FILM}")
    say("Reading the moves.")
    r = read_contacts(pose, still, cam, board, holds, fps)
    if r is None:
        raise KilterError(f'Both hands were never seen on "{climb.name}" at once. Is that the climb in the clip?')
    told = story(r, board, holds)
    names = labels(board, climb)
    result = outcome or ("sent" if topped(r, {p for p, role in holds if role == "finish"}) else "fell")

    first = told["moves"][0]["at"] - told["moves"][0]["wait"] if told["moves"] else told["start_t"]
    moments = [(first + 0.2, f"start  {first + offset:.1f} s", None)]
    moments += [
        (m["at"] + 0.2, f"{m['n']}. {LIMB[m['limb']]} to {names[m['to']]}  {m['at'] + offset:.1f} s", m["to"]) for m in told["moves"]
    ]
    moments += [(told["end_t"], f"last hold  {told['end_t'] + offset:.1f} s", None)]
    shots = [(min(len(paths) - 1, max(0, round(t * fps))), caption, hold) for t, caption, hold in moments]

    out = _new_folder(climb.name)
    sheets = move_sheets(out, paths, pose, reg, board, holds, names, shots)
    board_check(out / "board.jpg", cv2.imread(paths[frame]), reg, board, holds, names)

    for m in told["moves"]:
        m["at"] = round(m["at"] + offset, 2)
        for f in m["feet"]:
            f["at"] = round(f["at"] + offset, 2)
    told["start_t"], told["end_t"] = round(told["start_t"] + offset, 2), round(told["end_t"] + offset, 2)
    doc = {
        "id": out.name,
        "clip": clip_name,
        "climb": {"id": climb.id, "name": climb.name, "grade": climb.grade, "angle": climb.angle, "board": board.name},
        "holds": {str(p): {"name": names[p], "role": role, "x": board.holds[p].x, "y": board.holds[p].y} for p, role in holds},
        "outcome": result,
        "outcome_from": "you" if outcome else "video",
        **told,
        "checks": {
            "board_fit": round(fit, 2),
            "lights_matched": len(reg.matches),
            "climber_seen": round(seen, 2),
            "phone_still": round(float(still.mean()), 2),
        },
        "pictures": [*sheets, "board.jpg"],
    }
    store.write_file(out / "reading.json", json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    return doc


# ---------- saved readings ----------


def runs() -> list[dict]:
    base = store.data_dir() / "videos"
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(base.glob("*/reading.json"))]


def load(run: str) -> dict:
    path = store.data_dir() / "videos" / Path(run).name / "reading.json"
    if not path.exists():
        raise KilterError(f'There is no reading called "{run}". See them with: ./kilter video list')
    return json.loads(path.read_text(encoding="utf-8"))


def _namer(doc: dict):
    return lambda p: doc["holds"][str(p)]["name"] if p is not None else "off"


def describe(doc: dict) -> str:
    from .moves import LIMB, ending, move_line

    name, c, folder = _namer(doc), doc["climb"], store.data_dir() / "videos" / doc["id"]
    said = "" if doc["outcome_from"] == "you" else " (read from the video; correct it with --sent or --fell)"
    started = ", ".join(f"{LIMB[limb]} {name(p)}" for limb, p in doc["start"].items() if p is not None)
    out = [
        f"{c['name']}, {c['grade'] or 'no grade'} at {c['angle']} degrees  [{doc['id']}]",
        f"{ending(doc, doc['outcome'])}{said} {doc['end_t'] - doc['start_t']:.0f} s on the wall.",
        "",
        f"Start: {started}",
        *(move_line(m, name) for m in doc["moves"]),
    ]
    stops = [(m["wait"], "getting going" if m["n"] == 1 else f"before move {m['n']}") for m in doc["moves"]]
    if doc["moves"] and doc["outcome"] == "fell":
        stops.append((doc["end_t"] - doc["moves"][-1]["at"], "on the last hold before coming off"))
    longest = sorted((s for s in stops if s[0] >= 3), reverse=True)[:3]
    if longest:
        out += ["", "Longest stops: " + ", ".join(f"{t:.1f} s {where}" for t, where in longest) + "."]
    checks = doc["checks"]
    out += [
        "",
        "This is a first draft: check each move against the pictures before leaning on it.",
        *(f"  {folder / p}" for p in doc["pictures"]),
        f"Checks: {checks['board_fit']:.0%} of the board's holds lined up, climber followed in {checks['climber_seen']:.0%} of the clip"
        + (f", phone still for only {checks['phone_still']:.0%} of it" if checks["phone_still"] < 0.9 else "")
        + ". Under 45% lined up is refused. Times count from the start of the clip and are good to about a second. Feet are often missed.",
    ]
    return "\n".join(out)


def compare(a: dict, b: dict) -> str:
    """Two goes on one climb: what they share, where they part, and where one waited much longer."""
    from .moves import LIMB, SMALLEST_GAP_S, ending, pair

    if a["climb"]["id"] != b["climb"]["id"]:
        raise KilterError(f"Those are different climbs: {a['climb']['name']} and {b['climb']['name']}.")
    name = _namer(a)
    pairs = pair(a["moves"], b["moves"])
    both = [(x, y) for x, y in pairs if x and y]
    out = [f"{a['climb']['name']}: first {a['id']}, second {b['id']}"]
    if a["climb"]["angle"] != b["climb"]["angle"]:
        out.append(f"The board was at {a['climb']['angle']} degrees, then {b['climb']['angle']}.")
    out += [f"First: {ending(a, a['outcome'])}", f"Second: {ending(b, b['outcome'])}", f"Moves in both, in order: {len(both)}", ""]
    for x, y in pairs:
        m = x or y
        what = f"{LIMB[m['limb']]} to {name(m['to'])}"
        if x and y:
            gap = x["wait"] - y["wait"]
            slow = (
                f"  <- {'first' if gap > 0 else 'second'} go waited {abs(gap):.1f} s longer"
                if abs(gap) >= SMALLEST_GAP_S and x["n"] > 1 and y["n"] > 1
                else ""
            )
            out.append(f"  {what}: {x['wait']:.1f} s before it, then {y['wait']:.1f} s{slow}")
        else:
            out.append(f"  {what}: only the {'first' if x else 'second'} go (move {m['n']}, {m['at']:.1f} s)")
    out += [
        "",
        f"Waits closer than {SMALLEST_GAP_S:.0f} seconds are not a real difference, and feet are not compared: a video from one side cannot tell.",
    ]
    return "\n".join(out)
