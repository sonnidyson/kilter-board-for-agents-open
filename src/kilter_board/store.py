"""Everything that belongs to the user: settings, their own climbs and the climbing log.

Plain files in one folder, which git ignores. Set KILTER_DATA to keep them somewhere else.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

from . import KilterError


def _main_checkout(root: Path) -> Path:
    """The main copy of the repo, if this is a linked git worktree.

    Worktrees get thrown away, and a climbing log must not go with them.
    """
    pointer = root / ".git"
    if pointer.is_file():
        found = re.match(r"gitdir:\s*(.+)", pointer.read_text(encoding="utf-8"))
        if found:
            git_dir = (root / found[1].strip()).resolve()
            if git_dir.parent.name == "worktrees" and (git_dir.parents[2] / "pyproject.toml").exists():
                return git_dir.parents[2]
    return root


def data_dir() -> Path:
    if os.environ.get("KILTER_DATA"):
        return Path(os.environ["KILTER_DATA"]).expanduser().resolve()
    root = Path(__file__).resolve().parents[2]
    if (root / "pyproject.toml").exists():
        return _main_checkout(root) / "data"
    return Path.home() / ".kilter-board-for-agents-open"


def write_file(path: Path, text: str) -> None:
    """Write a file whole or not at all, so a crash cannot leave half a log behind."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        part.write_text(text, encoding="utf-8")
        os.replace(part, path)
    except OSError as e:
        raise KilterError(f"Could not write {path}: {e.strerror}. Set KILTER_DATA to a folder you can write to.") from e


def _read_json(path: Path, default):
    if not path.exists():
        return default
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise KilterError(f"{path} is not valid JSON ({e}). Fix it, or move it out of the way to start again.") from e
    if not isinstance(value, type(default)):
        raise KilterError(f"{path} does not hold what it should. Fix it, or move it out of the way to start again.")
    return value


# ---------- settings ----------


def settings() -> dict:
    return _read_json(data_dir() / "settings.json", {})


def save_settings(**changes) -> dict:
    """Change some settings and keep the rest. A value of None removes that setting."""
    now = {**settings(), **changes}
    now = {k: v for k, v in now.items() if v is not None}
    write_file(data_dir() / "settings.json", json.dumps(now, indent=2, ensure_ascii=False) + "\n")
    return now


# ---------- the user's own climbs ----------


def own_climbs() -> list[dict]:
    return _read_json(data_dir() / "my-climbs.json", [])


def save_own_climbs(climbs: list[dict]) -> None:
    write_file(data_dir() / "my-climbs.json", json.dumps(climbs, indent=1, ensure_ascii=False) + "\n")


# ---------- the log ----------


def log_path() -> Path:
    return data_dir() / "log.jsonl"


def read_log() -> list[dict]:
    """Every entry, oldest climb first. One JSON object per line, so it is easy to read or fix by hand."""
    path = log_path()
    if not path.exists():
        return []
    entries = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
            datetime.fromisoformat(entry["at"])
            if entry["result"] not in ("sent", "tried") or not isinstance(entry["tries"], int):
                raise ValueError("unknown result or tries")
            entry["climb"], entry["name"], entry["angle"]
        except (ValueError, KeyError, TypeError) as e:
            raise KilterError(f"Line {n} of {path} cannot be read ({e}). Fix or delete that line.") from e
        entries.append(entry)
    return sorted(entries, key=lambda e: datetime.fromisoformat(e["at"]))


def _write_log(entries: list[dict]) -> None:
    write_file(log_path(), "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries))


def add_entry(entry: dict) -> dict:
    entries = read_log()
    entry = {"id": max((e.get("id", 0) for e in entries), default=0) + 1, **entry}
    _write_log([*entries, entry])
    return entry


def _entry(entries: list[dict], number: int | None) -> dict:
    """The entry with this number, or the one added last, whatever date it is for."""
    if not entries:
        raise KilterError("The log is empty.")
    if number is None:
        return max(entries, key=lambda e: e.get("id", 0))
    for e in entries:
        if e.get("id") == number:
            return e
    raise KilterError(f"There is no entry #{number}. See the numbers with: ./kilter history")


def remove_entry(number: int | None = None) -> dict:
    entries = read_log()
    gone = _entry(entries, number)
    entries.remove(gone)
    _write_log(entries)
    return gone


def change_entry(number: int | None, changes: dict) -> dict:
    entries = read_log()
    entry = _entry(entries, number)
    entry.update(changes)
    _write_log(sorted(entries, key=lambda e: datetime.fromisoformat(e["at"])))
    return entry


def parse_when(text: str | None) -> datetime:
    """'2026-05-04', '2026-05-04 18:30', 'yesterday' or nothing, in local time."""
    now = datetime.now().astimezone().replace(microsecond=0)
    if not text or text.lower() == "today":
        return now
    if text.lower() == "yesterday":
        return now - timedelta(days=1)
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        raise KilterError(f'"{text}" is not a date that can be read. Use 2026-05-04, 2026-05-04 18:30 or yesterday.') from None
    if len(text) <= 10:
        when = when.replace(hour=12)
        if when.date() == now.date():
            return now
    when = when.astimezone() if when.tzinfo is None else when
    if when > now + timedelta(minutes=5):
        raise KilterError(f"{text} is in the future.")
    return when
