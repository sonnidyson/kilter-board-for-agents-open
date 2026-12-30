import json
from datetime import datetime, timedelta

import pytest
from conftest import hold

from kilter_board import bluetooth, store
from kilter_board.cli import main


@pytest.fixture
def run(capsys):
    def go(*words, code=0):
        assert main([str(w) for w in words]) == code
        got = capsys.readouterr()
        return got.err if code else got.out

    return go


@pytest.fixture
def lit(monkeypatch):
    """A board that takes whatever it is sent."""
    sent = []

    def light(leds):
        sent.append(leds)
        return {"address": "AA:BB", "name": "Kilter Board#1@3", "api": 3}

    monkeypatch.setattr(bluetooth, "light", light)
    return sent


def test_first_steps(data, run):
    out = run("status")
    assert "Library: none yet" in out and "1. ./kilter library get" in out and "Log: empty" in out
    assert "./kilter library get" in run("search", "x", code=1)


def test_setup(library, run):
    assert "Pretend Board" in run("boards") and "Other Board" in run("boards")
    assert "not set up yet" in run("search", code=1)
    assert "Give both" in run("setup", "--size", 1, code=1)
    assert "8 climbs to choose from" in run("setup", "--size", 1, "--angle", 40)
    assert "1 climb to choose from" in run("setup", "--angle", 45)
    assert store.settings()["board"] == {"size": 1, "angle": 45, "sets": None}
    assert "Nothing is graded at 41 degrees. This board has climbs at 40, 45, 70." in run("setup", "--angle", 41)
    run("setup", "--angle", 40, "--sets", "big holds")
    assert store.settings()["board"]["sets"] == [1]
    run("setup", "--angle", 45)
    assert store.settings()["board"]["sets"] == [1]
    assert "Hold sets for that size are" in run("setup", "--sets", "nope", code=1)
    run("setup", "--sets", "all")
    assert store.settings()["board"]["sets"] is None
    assert "Pretend Board Full at 45 degrees" in run("status")


def test_library_use(library, data, tmp_path, run):
    moved = tmp_path / "my copy.db"
    library.close()
    (data / "kilter.db").rename(moved)
    assert "12 climbs" in run("library", "use", moved)
    assert "12 climbs" in run("status")
    assert "already have" in run("library", "get")
    assert "no climb library" in run("library", "use", tmp_path / "missing.db", code=1)


def test_search_show_light_log(board, run, lit):
    out = run("search", "--grade", "V4")
    assert out.splitlines()[1].endswith("Ladder benchmark") and "Ladder Two" in out
    out = run("show", "ladder")
    assert "S start" in out and "H1" in out and "Feet follow hands" in out
    assert "[" in run("light", "ladder")
    assert len(lit[0]) == 9
    assert "sent in 3 tries" in run("log", "--sent", "--tries", 3, "--note", "heel, then go")
    entry = store.read_log()[0]
    assert (entry["name"], entry["grade"], entry["angle"], entry["note"]) == ("Ladder", "6b/V4", 40, "heel, then go")
    assert "(sent)" in run("search", "ladder")
    assert "Ladder benchmark" not in run("search", "--unsent")
    assert "heel, then go" in run("show", "ladder")


def test_no_match_and_twins_are_pointed_out(board, run, lit):
    assert "no matching" in run("light", "sam's problem")
    assert "2 climbs have this name" in run("light", "twin")


def test_light_at_another_angle_logs_that_angle(board, run, lit):
    run("light", "ladder", "--angle", 45)
    run("log", "--tried")
    assert store.read_log()[0]["angle"] == 45 and store.read_log()[0]["grade"] == "6b+/V4"
    assert store.settings()["board"]["angle"] == 40


def test_a_failed_light_is_not_remembered(board, run, monkeypatch):
    from kilter_board import KilterError

    def no(_leds):
        raise KilterError("No Kilter Board found.")

    monkeypatch.setattr(bluetooth, "light", no)
    assert "No Kilter Board" in run("light", "ladder", code=1)
    assert "last" not in store.settings()
    assert "Which climb?" in run("log", "--sent", code=1)


def test_an_old_light_is_not_logged_by_accident(board, run):
    old = (datetime.now().astimezone() - timedelta(hours=13)).isoformat()
    climb = "11111100" + "0" * 24
    store.save_settings(last={"climb": climb, "angle": 40, "at": old})
    assert "Which climb?" in run("log", "--sent", code=1)


def test_test_and_clear(board, run, lit):
    assert "top left green" in run("test")
    assert len(lit[0]) == 4
    assert "is dark" in run("clear") and lit[1] == []


def test_scan(data, run, monkeypatch):
    boards = [{"address": "AA:BB", "name": "Kilter Board#1@3", "rssi": -50}, {"address": "CC:DD", "name": "Kilter Board#2@2", "rssi": -70}]
    monkeypatch.setattr(bluetooth, "scan", lambda: boards)
    assert "2 boards in range" in run("scan")
    assert "matches 2 boards" in run("scan", "--use", "kilter", code=1)
    run("scan", "--use", "#2")
    assert store.settings()["bluetooth"] == {"address": "CC:DD", "name": "Kilter Board#2@2", "api": 2}
    monkeypatch.setattr(bluetooth, "scan", lambda: [])
    assert "No Kilter Board found" in run("scan", code=1)


def test_own_climbs(board, run, lit):
    good = ["--start", hold(2, 2), hold(3, 2), "--hand", f"{hold(4, 5)},{hold(5, 8)}", "--finish", hold(6, 11), "--foot", hold(2, 0)]
    assert "Saved" in run("set", "My", "One", *good, "--grade", "V4", "--note", "slopey")
    assert "already have" in run("set", "my one", *good, code=1)
    assert "yours" in run("search", "my one")
    run("light", "my one")
    assert len(lit[0]) == 6
    assert "6b/V4" in run("log", "--sent")
    assert "You set this at 40 degrees" in run("show", "my one", "--angle", 45)
    run("set", "My One", *good, "--replace")
    assert [c["id"] for c in store.own_climbs()] == ["own-1"]
    assert "Deleted" in run("set", "my one", "--delete")
    assert "no climb of your own" in run("set", "my one", "--delete", code=1)
    assert "My One" in run("history")


@pytest.mark.parametrize(
    ("holds", "why"),
    [
        (["--start", 5, "--finish", hold(1, 9)], "Not on Pretend Board"),
        (["--start", hold(1, 1), "--finish", hold(1, 1)], "Used twice"),
        (["--start", hold(1, 1)], "one or two --finish"),
        (["--start", hold(1, 1), hold(2, 1), hold(3, 1), "--finish", hold(1, 9)], "one or two --start"),
        (["--start", "big", "--finish", hold(1, 9)], "by number"),
        (["--start", hold(1, 1), "--finish", hold(1, 9), "--grade", "V3-V5"], "one grade"),
    ],
)
def test_bad_own_climbs(board, run, holds, why):
    assert why in run("set", "Bad", *holds, code=1)
    assert store.own_climbs() == []


def test_holds(board, run):
    assert len(run("holds").splitlines()) == 1 + 12 * 14
    near = run("holds", "--near", hold(5, 5), "--within", 21).splitlines()
    assert len(near) == 1 + 5
    assert len(run("holds", "--used", 3).splitlines()) == 1 + 1
    assert "No holds match" in run("holds", "--used", 1000)
    assert f"hold {hold(5, 5)}" in run("holds", "--grade", "V4") and f"hold {hold(5, 5)}" not in run("holds", "--grade", "V6")
    assert "no hold 5" in run("holds", "--near", 5, code=1)


def test_progress(board, run):
    assert "Nothing logged yet" in run("progress")
    run("log", "ladder", "--tried", "--tries", 4, "--when", "2025-01-05")
    run("log", "ladder", "--sent", "--tries", 1, "--when", "2025-01-07")
    run("log", "small feet", "--sent", "--when", "2025-01-07 18:30")
    run("log", "twin", "--tried", "--tries", 2, "--when", "yesterday")
    out = run("progress")
    assert "Since 2025-01-05: 3 days on the board, 8 goes, 2 climbs sent" in out
    assert "Flashed: 1 of 2" in out
    assert "Hardest: Small Feet, 6c/V5 at 40, on 2025-01-07" in out
    assert "Twin, 7a/V6 at 40: 2 goes over 1 day" in out
    recent = run("progress", "--days", 30)
    assert "0 climbs sent" in recent and "Twin" in recent
    assert [line.split()[3] for line in run("history").splitlines()] == ["Twin", "Small", "Ladder", "Ladder"]
    assert len(run("history", "ladder").splitlines()) == 2


def test_undo(board, run):
    assert "log is empty" in run("undo", code=1)
    run("log", "ladder", "--sent")
    run("log", "twin", "--tried", "--when", "2025-01-05")
    assert "Twin" in run("undo")
    assert [e["name"] for e in store.read_log()] == ["Ladder"]


def test_fix_and_remove_any_entry(board, run):
    run("log", "ladder", "--tried", "--tries", 4, "--note", "slipped", "--when", "2025-01-05")
    run("log", "twin", "--tried")
    assert "#1" in run("history", "ladder")
    assert "sent in 5 tries" in run("fix", "#1", "--sent", "--tries", 5)
    entry = store.read_log()[0]
    assert (entry["result"], entry["tries"], entry["note"], entry["name"]) == ("sent", 5, "slipped", "Ladder")
    run("fix", "--when", "2025-01-01")
    assert [e["name"] for e in store.read_log()] == ["Twin", "Ladder"]
    assert "Say what to change" in run("fix", 1, code=1)
    assert "no entry #9" in run("fix", 9, "--sent", code=1)
    assert "Ladder" in run("undo", 1)
    assert [e["name"] for e in store.read_log()] == ["Twin"]


def test_bad_log_entries(board, run):
    assert "in the future" in run("log", "ladder", "--sent", "--when", "2999-01-01", code=1)
    assert "not a date" in run("log", "ladder", "--sent", "--when", "last week", code=1)
    assert "1 or more" in run("log", "ladder", "--sent", "--tries", 0, code=1)
    assert "no reading called" in run("log", "ladder", "--sent", "--video", "nope", code=1)
    with pytest.raises(SystemExit):
        main(["log", "ladder"])
    assert store.read_log() == []


def test_a_broken_log_is_reported_not_overwritten(board, data, run):
    run("log", "ladder", "--sent")
    with (data / "log.jsonl").open("a") as f:
        f.write("{oops\n")
    before = (data / "log.jsonl").read_text()
    assert "Line 2" in run("log", "twin", "--sent", code=1)
    assert (data / "log.jsonl").read_text() == before


def test_emoji_and_quotes_survive(board, data, run):
    run("log", "ladder", "--sent", "--note", 'felt "easy" \U0001f525')
    assert json.loads((data / "log.jsonl").read_text(encoding="utf-8"))["note"] == 'felt "easy" \U0001f525'
    assert "\U0001f525" in run("history")
