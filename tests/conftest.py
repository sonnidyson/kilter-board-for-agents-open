"""An invented board and an invented library, so no real Kilter data is ever in this repo."""

import sqlite3

import pytest

from kilter_board import library as lib
from kilter_board import store

LETTERS = "0123456789abcdef"
ROLES = {1: ("start", "00FF00"), 2: ("middle", "00FFFF"), 3: ("finish", "FF00FF"), 4: ("foot", "FFA500")}


def hold(column: int, row: int) -> int:
    """The id of the hold in a column (0 to 11) and row (0 to 13) of the invented board."""
    return 1000 + row * 12 + column


# Holds as (column, row, role). LADDER goes up the middle; SMALL_FEET needs the second set of holds.
LADDER = [(4, 3, 1), (6, 3, 1), (5, 5, 2), (7, 7, 2), (5, 9, 2), (6, 12, 3), (4, 0, 4), (7, 1, 4), (8, 4, 4)]
SMALL_FEET = [(2, 2, 1), (4, 6, 2), (6, 10, 3), (3, 1, 4)]
EDGE = [(0, 0, 1), (5, 5, 2), (11, 13, 3)]


def frames(holds) -> str:
    return "".join(f"p{hold(c, r)}r{role}" for c, r, role in holds)


def second_set(column: int, row: int) -> bool:
    return column % 3 == 0 and row % 2 == 1


def make_library(path) -> None:
    db = sqlite3.connect(path)
    db.executescript("""
        create table layouts (id, name, product_id, is_listed);
        create table product_sizes (id, name, description, edge_left, edge_right, edge_bottom, edge_top, position, is_listed);
        create table sets (id, name, hsm);
        create table product_sizes_layouts_sets (product_size_id, layout_id, set_id, is_listed);
        create table holes (id, x, y);
        create table placements (id, hole_id, layout_id, set_id);
        create table leds (hole_id, product_size_id, position);
        create table placement_roles (id, name, led_color, product_id);
        create table difficulty_grades (difficulty, boulder_name, is_listed);
        create table climbs (uuid, name, setter_username, frames, layout_id, is_listed, is_draft, frames_count, hsm, is_nomatch,
                             edge_left, edge_right, edge_bottom, edge_top, created_at, description);
        create table climb_stats (climb_uuid, angle, display_difficulty, ascensionist_count, quality_average, benchmark_difficulty);
        insert into layouts values (1, 'Pretend Board', 1, 1), (2, 'Other Board', 2, 1);
        insert into product_sizes values (1, 'Full', 'Big', 0, 104, 0, 120, 1, 1), (2, 'Half', '', 0, 104, 0, 64, 2, 1),
                                         (3, 'Only', '', 0, 104, 0, 120, 3, 1);
        insert into sets values (1, 'Big Holds', 1), (2, 'Small Holds', 2);
        insert into product_sizes_layouts_sets values (1, 1, 1, 1), (1, 1, 2, 1), (2, 1, 1, 1), (2, 1, 2, 1), (3, 2, 1, 1);
        insert into difficulty_grades values (9, '3a/V0', 0), (16, '6a/V3', 1), (17, '6a+/V3', 1), (18, '6b/V4', 1), (19, '6b+/V4', 1),
                                             (20, '6c/V5', 1), (22, '7a/V6', 1);
    """)
    db.executemany("insert into placement_roles values (?, ?, ?, 1)", [(i, n, c) for i, (n, c) in ROLES.items()])
    for row in range(14):
        for column in range(12):
            h = hold(column, row)
            db.execute("insert into holes values (?, ?, ?)", (h, 8 + column * 8, 8 + row * 8))
            db.execute("insert into placements values (?, ?, 1, ?)", (h, h, 2 if second_set(column, row) else 1))
            db.execute("insert into leds values (?, 1, ?)", (h, h - 1000 + 200))
            if row < 6:
                db.execute("insert into leds values (?, 2, ?)", (h, h - 1000))

    def climb(n, name, holds, layout=1, listed=1, draft=0, count=1, setter="ann", made="2025-01-01", nomatch=0, raw=None, note=""):
        uuid = (LETTERS[n] * 6 + "00").ljust(32, "0")
        uuid = uuid.upper() if n % 2 else uuid
        xs, ys = [8 + c * 8 for c, _, _ in holds], [8 + r * 8 for _, r, _ in holds]
        mask = (1 if any(not second_set(c, r) for c, r, _ in holds) else 0) | (2 if any(second_set(c, r) for c, r, _ in holds) else 0)
        db.execute(
            "insert into climbs values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                uuid,
                name,
                setter,
                raw or frames(holds),
                layout,
                listed,
                draft,
                count,
                mask,
                nomatch,
                min(xs),
                max(xs),
                min(ys),
                max(ys),
                made,
                note,
            ),
        )
        return uuid

    def grade(uuid, angle, difficulty, ascents, stars=2.5, benchmark=None):
        db.execute("insert into climb_stats values (?, ?, ?, ?, ?, ?)", (uuid, angle, difficulty, ascents, stars, benchmark))

    ladder = climb(1, "Ladder", LADDER, note="Feet follow hands")
    grade(ladder, 40, 18.2, 500, 2.9, 18)
    grade(ladder, 45, 19.4, 50)
    grade(climb(2, "Small Feet", SMALL_FEET, setter="bob", made="2025-06-01"), 40, 20, 40)
    grade(climb(3, "Sam\u2019s Problem", LADDER[:6], nomatch=1), 40, 16, 5, 3.0)
    grade(climb(4, "Twin", LADDER[:6]), 40, 17, 30)
    grade(climb(5, "Twin", SMALL_FEET), 40, 22, 90)
    grade(climb(6, "Corner to Corner", EDGE), 40, 22, 25)
    grade(climb(7, "Elsewhere", EDGE, layout=2), 40, 18, 9)
    grade(climb(8, "Taken Down", LADDER, listed=0), 40, 18, 9)
    grade(climb(9, "Moving Picture", LADDER, count=3), 40, 18, 9)
    grade(climb(10, "Only Steep", LADDER), 70, 18, 9)
    grade(climb(11, "Odd Colours", LADDER, raw=frames(LADDER) + f"p{hold(1, 1)}r99"), 40, 18, 99)
    grade(climb(12, "Ladder Two", LADDER), 40, 18, 7)
    grade(climb(13, "Low", [(2, 1, 1), (3, 2, 2), (4, 4, 3)]), 40, 16, 3)
    db.commit()
    db.close()


@pytest.fixture
def data(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setenv("KILTER_DATA", str(folder))
    monkeypatch.delenv("KILTER_POSE_MODEL", raising=False)
    return folder


@pytest.fixture
def library(data):
    make_library(data / "kilter.db")
    return lib.Library.open()


@pytest.fixture
def board(library):
    store.save_settings(board={"size": 1, "angle": 40, "sets": None})
    return lib.current_board(library)
