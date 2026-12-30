import shutil
import sqlite3
import sys
import types

import pytest
from conftest import LADDER, hold, make_library

from kilter_board import KilterError, store
from kilter_board import library as lib


def names(climbs):
    return [c.name for c in climbs]


def test_search_offers_only_what_will_light_up_properly(library, board):
    found = names(library.search(board, limit=100))
    assert sorted(found) == sorted(["Ladder", "Ladder Two", "Low", "Small Feet", "Sam\u2019s Problem", "Twin", "Twin", "Corner to Corner"])


def test_search_respects_size_sets_and_angle(library):
    assert names(library.search(library.board(2, 40))) == ["Low"]
    big_only = names(library.search(library.board(1, 40, [1]), limit=100))
    assert "Small Feet" not in big_only and "Low" in big_only
    assert names(library.search(library.board(1, 45))) == ["Ladder"]
    assert names(library.search(library.board(1, 70))) == ["Only Steep"]


def test_filters_and_order(library, board):
    def search(**k):
        return names(library.search(board, **k))

    assert search(limit=1) == ["Ladder"]
    assert search(grades=library.parse_grades("V6"), limit=9) == ["Twin", "Corner to Corner"]
    assert search(setter="BOB") == ["Small Feet"]
    assert search(benchmark=True) == ["Ladder"]
    assert search(min_ascents=80) == ["Ladder", "Twin"]
    assert search(order="newest", limit=1) == ["Small Feet"]
    assert search(order="stars", limit=1) == ["Sam\u2019s Problem"]
    assert len(search(order="random", limit=3)) == 3
    assert search(text="ladder") == ["Ladder", "Ladder Two"]
    first = library.search(board, limit=1)[0]
    assert "Ladder" not in search(text="ladder", skip={first.id})


def test_what_a_climb_knows(library, board):
    c = library.find(board, "ladder")
    assert (c.grade, c.ascents, c.stars, c.benchmark, c.no_match, c.note) == ("6b/V4", 500, 2.9, True, False, "Feet follow hands")
    assert c.holds == [(hold(x, y), r) for x, y, r in LADDER]
    assert lib.leds(board, c)[0] == (hold(4, 3) - 1000 + 200, "00FF00")
    assert lib.labels(board, c) == {
        hold(4, 3): "H1", hold(6, 3): "H2", hold(5, 5): "H3", hold(7, 7): "H4", hold(5, 9): "H5", hold(6, 12): "H6",
        hold(4, 0): "F1", hold(7, 1): "F2", hold(8, 4): "F3",
    }  # fmt: skip


def test_find_by_name_part_and_id(library, board):
    assert library.find(board, "sam's problem").no_match
    assert library.find(board, '"SMALL feet"').name == "Small Feet"
    assert library.find(board, "corner to").name == "Corner to Corner"
    c = library.find(board, "Small Feet")
    assert library.find(board, c.short_id.swapcase()).id == c.id
    twin = library.find(board, "twin")
    assert twin.ascents == 90 and "2 climbs" in twin.warnings[0]
    with pytest.raises(KilterError, match="Did you mean"):
        library.find(board, "e")


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("Elsewhere", "is for the Other Board"),
        ("Taken Down", "never published"),
        ("Moving Picture", "animated"),
        ("Only Steep", "graded at 70"),
        ("Odd Colours", "cannot be lit properly"),
        ("No Such Climb", "stops at 2025-06-01"),
        ("", "Which climb"),
    ],
)
def test_find_says_why_not(library, board, text, why):
    with pytest.raises(KilterError, match=why):
        library.find(board, text)


def test_find_says_when_it_does_not_fit(library):
    with pytest.raises(KilterError, match="does not fit"):
        library.find(library.board(2, 40), "Corner to Corner")
    with pytest.raises(KilterError, match="not on your board"):
        library.find(library.board(1, 40, [1]), "Small Feet")


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("V4", (18, 19)),
        ("4", (18, 19)),
        ("V3-V5", (16, 20)),
        ("V3 to V5", (16, 20)),
        ("6b+", (19, 19)),
        ("6a-6b", (16, 18)),
        ("6a/V3", None),
    ],
)
def test_grades(library, text, want):
    if want:
        assert library.parse_grades(text) == want
    else:
        with pytest.raises(KilterError, match="is not a grade"):
            library.parse_grades(text)


def test_bad_grades(library):
    for text in ("V99", "hard", "", "V5-V3"):
        with pytest.raises(KilterError):
            library.parse_grades(text)


def test_corners(library, board):
    want = [(0, 13), (11, 13), (0, 0), (11, 0)]
    assert [led for led, _ in lib.corner_leds(board)] == [hold(*c) - 1000 + 200 for c in want]


def test_usage(library, board):
    use = library.usage(board)
    assert use[hold(5, 5)] == {"hand": 3, "foot": 0, "grade": "6b/V4"}
    assert use[hold(4, 0)]["foot"] == 1 and use[hold(1, 1)]["grade"] is None


def test_unknown_size(library):
    with pytest.raises(KilterError, match="no board size 9"):
        library.board(9, 40)


def test_the_library_is_never_written_to(library):
    with pytest.raises(sqlite3.OperationalError):
        library.db.execute("delete from climbs")


def test_not_a_library(data):
    with pytest.raises(KilterError, match="library get"):
        lib.Library.open()
    with pytest.raises(KilterError, match="is a folder"):
        lib.Library(data)
    (data / "kilter.db").write_text("hello, this is not a database at all, not even close to one")
    with pytest.raises(KilterError, match="not a climb library"):
        lib.Library.open()
    (data / "kilter.db").unlink()
    sqlite3.connect(data / "kilter.db").execute("create table climbs (x)").connection.close()
    with pytest.raises(KilterError, match="not a Kilter climb library"):
        lib.Library.open()


def fake_boardlib(monkeypatch, download):
    for name in ("boardlib", "boardlib.db", "boardlib.db.aurora"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    sys.modules["boardlib.db.aurora"].download_database = download


def test_get_library(data, tmp_path, monkeypatch):
    make_library(tmp_path / "source.db")
    store.save_settings(library="/somewhere/else.db")
    fake_boardlib(monkeypatch, lambda board, out: shutil.copy(tmp_path / "source.db", out))
    assert lib.get_library() == data / "kilter.db"
    assert lib.Library.open().count() == (12, "2025-06-01")
    assert "library" not in store.settings()


def test_a_failed_fetch_leaves_the_old_library_alone(library, data, monkeypatch):
    def broken(_board, out):
        open(out, "w").write("<html>not found</html>" * 100)

    fake_boardlib(monkeypatch, broken)
    with pytest.raises(KilterError, match="could not be fetched"):
        lib.get_library()
    assert lib.Library.open().count()[0] == 12
    assert [p.name for p in data.iterdir() if "part" in p.name] == []
