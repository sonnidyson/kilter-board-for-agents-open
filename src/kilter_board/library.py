"""The climb library: every published climb, its grade at each angle, and where each hold and light is.

It is the SQLite file that came inside the old Kilter Board app. It is never part of this repo: `./kilter library get`
has BoardLib fetch the user's own copy. It is only ever opened read-only.
"""

from __future__ import annotations

import os
import re
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from . import KilterError, store

ROLE_NAMES = {"start": "start", "middle": "hand", "finish": "finish", "foot": "foot"}
TABLES = {"climbs", "climb_stats", "placements", "holes", "leds", "layouts", "product_sizes", "product_sizes_layouts_sets", "sets"}
TABLES |= {"placement_roles", "difficulty_grades"}


@dataclass(frozen=True)
class Hold:
    id: int  # the library calls this a placement
    x: float  # inches from the left of the board's grid
    y: float  # inches up from the bottom of the board's grid
    led: int
    set_id: int


@dataclass(frozen=True)
class Role:
    id: int
    name: str
    colour: str


@dataclass(frozen=True)
class Board:
    layout: int
    size: int
    angle: int
    name: str
    edges: tuple[float, float, float, float]  # left, right, bottom, top
    sets: dict[int, str]  # the sets of holds that are bolted on
    holds: dict[int, Hold]
    roles: dict[int, Role]
    set_mask: int

    def role(self, name: str) -> Role:
        for r in self.roles.values():
            if r.name == name:
                return r
        raise KilterError(f"{self.name} has no light colour for a {name} hold.")


@dataclass
class Climb:
    id: str
    name: str
    setter: str
    angle: int
    grade: str | None  # "6b/V4"
    holds: list[tuple[int, int]]  # hold id, role id
    ascents: int = 0
    stars: float | None = None  # 1 to 3
    benchmark: bool = False
    no_match: bool = False
    note: str = ""
    own: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def short_id(self) -> str:
        return self.id if self.own else self.id[:8]


def parse_holds(frames: str) -> list[tuple[int, int]]:
    return [(int(p), int(r)) for p, r in re.findall(r"p(\d+)r(\d+)", frames)]


def plain(text: str) -> str:
    """For comparing names: case and curly quotes do not matter."""
    return " ".join(text.replace("\u2019", "'").replace("\u2018", "'").casefold().split())


class Library:
    def __init__(self, path: Path):
        self.path = path
        if not path.exists():
            raise KilterError(f"There is no climb library at {path}. Get it with: ./kilter library get")
        if not path.is_file():
            raise KilterError(f"{path} is a folder. Give the path to the library file itself.")
        try:
            self.db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        except sqlite3.Error as e:
            raise KilterError(f"{path} could not be opened ({e}).") from e
        try:
            have = {name for (name,) in self.db.execute("select name from sqlite_master where type = 'table'")}
        except sqlite3.DatabaseError as e:
            self.close()
            raise KilterError(f"{path} is not a climb library ({e}).") from e
        if TABLES - have:
            self.close()
            raise KilterError(f"{path} is not a Kilter climb library: it has no {', '.join(sorted(TABLES - have))}.")
        self.db.create_function("plain", 1, lambda t: plain(t or ""), deterministic=True)
        columns = {row[1] for row in self.db.execute("pragma table_info(climbs)")}
        self._no_match = "c.is_nomatch" if "is_nomatch" in columns else "0"
        self.grades = dict(self.db.execute("select difficulty, boulder_name from difficulty_grades order by difficulty"))

    @classmethod
    def open(cls) -> Library:
        return cls(library_path())

    def close(self) -> None:
        """Let go of the file. Windows will not move or delete one that is open."""
        self.db.close()

    def count(self) -> tuple[int, str]:
        """How many climbs, and the date of the newest one."""
        n, newest = self.db.execute("select count(*), max(created_at) from climbs where is_listed = 1 and is_draft = 0").fetchone()
        return n, (newest or "")[:10]

    # ---------- boards ----------

    def sizes(self) -> list[dict]:
        """Every board size the library knows, with the hold sets it can have."""
        rows = self.db.execute(
            "select z.id, l.id, l.name, z.name, coalesce(z.description, ''), group_concat(s.id || '=' || s.name, '|'), "
            "(select count(*) from climbs c where c.layout_id = l.id) as climbs "
            "from product_sizes_layouts_sets psls join product_sizes z on z.id = psls.product_size_id "
            "join layouts l on l.id = psls.layout_id join sets s on s.id = psls.set_id "
            "where psls.is_listed = 1 and l.is_listed = 1 and z.is_listed = 1 group by z.id, l.id order by climbs desc, l.id, z.position, z.id"
        )
        out = []
        for size, layout, board, name, about, sets, _ in rows:
            fitted = dict(sorted((int(i), n) for i, n in (s.split("=", 1) for s in sets.split("|"))))
            out.append({"size": size, "layout": layout, "board": board, "name": name, "about": about, "sets": fitted})
        return out

    def board(self, size: int, angle: int, sets: list[int] | None = None) -> Board:
        found = next((s for s in self.sizes() if s["size"] == size), None)
        if not found:
            raise KilterError(f"There is no board size {size}. See the list with: ./kilter boards")
        fitted = {i: n for i, n in found["sets"].items() if sets is None or i in sets}
        if not fitted:
            raise KilterError(f"{found['board']} {found['name']} does not come with those hold sets. See: ./kilter boards")
        layout = found["layout"]
        edges = self.db.execute("select edge_left, edge_right, edge_bottom, edge_top from product_sizes where id = ?", (size,)).fetchone()
        holds = {
            p: Hold(p, float(x), float(y), led, s)
            for p, x, y, led, s in self.db.execute(
                "select p.id, h.x, h.y, l.position, p.set_id from placements p join holes h on h.id = p.hole_id "
                "join leds l on l.hole_id = p.hole_id and l.product_size_id = ? where p.layout_id = ?",
                (size, layout),
            )
            if s in fitted
        }
        roles = {
            i: Role(i, ROLE_NAMES.get(name.lower(), name.lower()), colour)
            for i, name, colour in self.db.execute(
                "select r.id, r.name, r.led_color from placement_roles r join layouts l on l.product_id = r.product_id where l.id = ?",
                (layout,),
            )
        }
        marks = ",".join("?" * len(fitted))
        mask = sum(m for (m,) in self.db.execute(f"select distinct hsm from sets where id in ({marks})", list(fitted)))
        title = f"{found['board']} {found['name']}" + (f" ({found['about']})" if "Kit" in found["about"] else "")
        return Board(layout, size, angle, title, edges, fitted, holds, roles, mask)

    def angles(self, board: Board) -> list[int]:
        """Every angle at which this kind of board has graded climbs."""
        rows = self.db.execute(
            "select distinct s.angle from climb_stats s join climbs c on c.uuid = s.climb_uuid "
            "where c.layout_id = ? and c.is_listed = 1 and c.is_draft = 0 order by s.angle",
            (board.layout,),
        )
        return [a for (a,) in rows]

    # ---------- climbs ----------

    # A climb is only offered if it will light up properly and mean something: published, a single picture,
    # inside this size of board, made only of holds that are fitted, and graded at this angle.
    FITS = (
        "c.layout_id = :layout and c.is_listed = 1 and c.is_draft = 0 and c.frames_count = 1 "
        "and c.edge_left > :left and c.edge_right < :right and c.edge_bottom > :bottom and c.edge_top < :top and (c.hsm & ~:mask) = 0"
    )

    def _climbs(self, board: Board, where: str = "", order: str = "st.ascensionist_count desc, c.uuid", **params) -> Iterator[Climb]:
        left, right, bottom, top = board.edges
        rows = self.db.execute(
            f"select c.uuid, c.name, c.setter_username, c.frames, cast(round(st.display_difficulty) as integer), st.ascensionist_count, "
            f"st.quality_average, st.benchmark_difficulty is not null, {self._no_match}, c.description "
            f"from climbs c join climb_stats st on st.climb_uuid = c.uuid and st.angle = :angle where {self.FITS} {where} order by {order}",
            {
                "layout": board.layout,
                "angle": board.angle,
                "mask": board.set_mask,
                "left": left,
                "right": right,
                "bottom": bottom,
                "top": top,
            }
            | params,
        )
        for uuid, name, setter, frames, difficulty, ascents, stars, benchmark, no_match, note in rows:
            holds = parse_holds(frames)
            if not holds or any(r not in board.roles or p not in board.holds for p, r in holds):
                continue  # a few hundred old climbs use colours or holds this board does not have
            grade = self.grades.get(difficulty)
            yield Climb(
                uuid, name, setter, board.angle, grade, holds, ascents, stars, bool(benchmark), bool(no_match), (note or "").strip()
            )

    def search(
        self,
        board: Board,
        text: str = "",
        grades: tuple[int, int] | None = None,
        setter: str = "",
        benchmark: bool = False,
        min_ascents: int = 0,
        order: str = "popular",
        skip: set[str] | None = None,
        limit: int = 15,
    ) -> list[Climb]:
        where, params = "", {}
        if text:
            where += " and instr(plain(c.name), :text) > 0"
            params["text"] = plain(text)
        if setter:
            where += " and instr(plain(c.setter_username), :setter) > 0"
            params["setter"] = plain(setter)
        if grades:
            where += " and cast(round(st.display_difficulty) as integer) between :low and :high"
            params["low"], params["high"] = grades
        if benchmark:
            where += " and st.benchmark_difficulty is not null"
        if min_ascents:
            where += " and st.ascensionist_count >= :ascents"
            params["ascents"] = min_ascents
        orders = {
            "popular": "st.ascensionist_count desc, c.uuid",
            "stars": "st.quality_average desc, st.ascensionist_count desc, c.uuid",
            "newest": "c.created_at desc, c.uuid",
            "random": "random()",
        }
        out = []
        for climb in self._climbs(board, where, orders[order], **params):
            if skip and climb.id in skip:
                continue
            out.append(climb)
            if len(out) == limit:
                break
        return out

    def find(self, board: Board, text: str) -> Climb:
        """One climb from what someone typed: a name, part of a name, or an id. Says why when there is none to give."""
        text = text.strip().strip('"')
        if not text:
            raise KilterError("Which climb? Give its name or id.")
        for own in own_climbs(board):
            if text.lower() == own.id or plain(text) == plain(own.name):
                return own
        exact = list(self._climbs(board, "and plain(c.name) = :text", text=plain(text)))
        if exact:
            best = exact[0]
            if len(exact) > 1:
                best.warnings.append(
                    f"{len(exact)} climbs have this name. This is the most climbed one; see the others with: ./kilter search {best.name}"
                )
            return best
        if re.fullmatch(r"[0-9a-fA-F]{6,32}", text):
            by_id = list(self._climbs(board, "and upper(c.uuid) like :id", id=text.upper() + "%"))
            if len(by_id) > 1:
                raise KilterError("That id fits more than one climb:\n" + "\n".join(f"  {c.id}  {c.name}" for c in by_id))
            if by_id:
                return by_id[0]
        near = self.search(board, text, limit=8)
        if len(near) == 1:
            return near[0]
        if near:
            names = "\n".join(f"  {c.short_id}  {c.name}  {c.grade}  {c.ascents} ascents" for c in near)
            raise KilterError(f'No climb is called exactly "{text}". Did you mean one of these? Use its id.\n{names}')
        raise KilterError(self._why_not(board, text))

    def _why_not(self, board: Board, text: str) -> str:
        row = None
        tries = [("plain(c.name) = :v", plain(text)), ("instr(plain(c.name), :v) > 0", plain(text))]
        if re.fullmatch(r"[0-9a-fA-F]{6,32}", text):
            tries.insert(1, ("upper(c.uuid) like :v", text.upper() + "%"))
        for where, value in tries:
            row = self.db.execute(
                "select c.uuid, c.name, c.layout_id, l.name, c.is_listed, c.is_draft, c.frames_count, c.hsm, "
                "c.edge_left > :l and c.edge_right < :r and c.edge_bottom > :b and c.edge_top < :t from climbs c join layouts l on l.id = c.layout_id "
                f"where {where} order by (c.layout_id = :layout) desc, c.is_listed desc, "
                "(select sum(ascensionist_count) from climb_stats s where s.climb_uuid = c.uuid) desc limit 1",
                {"v": value, "layout": board.layout} | dict(zip("lrbt", board.edges)),
            ).fetchone()
            if row:
                break
        if not row:
            _, newest = self.count()
            return f'No climb called "{text}" in the library, which stops at {newest}. Newer climbs are only in the Kilter app.'
        uuid, name, layout, layout_name, listed, draft, frames_count, hsm, inside = row
        if layout != board.layout:
            return f'"{name}" is for the {layout_name}, and your board is the {board.name}.'
        if not listed or draft:
            return f'"{name}" was never published, or was taken down.'
        if frames_count != 1:
            return f'"{name}" is an animated climb, which cannot be played here.'
        if not inside:
            return f'"{name}" does not fit your board, the {board.name}.'
        if hsm & ~board.set_mask:
            return f'"{name}" uses holds that are not on your board (yours has {", ".join(board.sets.values())}).'
        angles = [a for (a,) in self.db.execute("select angle from climb_stats where climb_uuid = ? order by angle", (uuid,))]
        if angles and board.angle not in angles:
            return f'"{name}" has no grade at {board.angle} degrees. It is graded at {", ".join(map(str, angles))}. To use one: --angle {angles[0]}'
        return f'"{name}" cannot be lit properly on your board: it uses holds or colours the {board.name} does not have.'

    def usage(self, board: Board, min_ascents: int = 10) -> dict[int, dict]:
        """How climbers use each hold at this angle: how many climbs have it as a hand or foot, and their usual grade.

        There is no list of which holds are good. The usual grade of the climbs that use a hold is the nearest thing.
        """
        seen: dict[int, dict] = {p: {"hand": 0, "foot": 0, "grades": []} for p in board.holds}
        ranks = {label: d for d, label in self.grades.items()}
        for climb in self._climbs(board, "and st.ascensionist_count >= :n", n=min_ascents):
            for p, r in climb.holds:
                if board.roles[r].name == "foot":
                    seen[p]["foot"] += 1
                else:
                    seen[p]["hand"] += 1
                    if climb.grade:
                        seen[p]["grades"].append(ranks[climb.grade])
        for use in seen.values():
            ordered = sorted(use.pop("grades"))
            use["grade"] = self.grades[ordered[len(ordered) // 2]] if ordered else None
        return seen

    def parse_grades(self, text: str) -> tuple[int, int]:
        """'V4', 'V4-V6', '4-6', '6b+' or '6b-7a' as a range of difficulties."""

        listed = dict(self.db.execute("select difficulty, boulder_name from difficulty_grades where is_listed = 1 order by difficulty"))

        def one(part: str) -> list[int]:
            part = part.strip().lower()
            part = f"v{part}" if part.isdigit() else part
            return [d for d, label in listed.items() if part in label.lower().split("/")]

        ends = [one(p) for p in re.split(r"\s*(?:-|\u2013|\bto\b)\s*", text.strip(), maxsplit=1)]
        if not all(ends):
            labels = list(listed.values())
            raise KilterError(f'"{text}" is not a grade. Use V4, V4-V6, 6b+ or 6b-7a, from {labels[0]} to {labels[-1]}.')
        low, high = min(ends[0]), max(ends[-1])
        if low > high:
            raise KilterError(f'"{text}" is backwards. Put the easier grade first.')
        return low, high


# ---------- which library, which board ----------


def library_path() -> Path:
    saved = store.settings().get("library")
    return Path(saved) if saved else store.data_dir() / "kilter.db"


def get_library() -> Path:
    """Have BoardLib fetch the library, check it, and only then put it in place."""
    from boardlib.db.aurora import download_database

    path = store.data_dir() / "kilter.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name("kilter.db.part")
    try:
        download_database("kilter", str(part))
        fresh = Library(part)
        climbs, _ = fresh.count()
        fresh.close()
        if not climbs:
            raise KilterError("the file it sent has no climbs in it")
        os.replace(part, path)
    except Exception as e:
        raise KilterError(
            f"The library could not be fetched: {e}\n"
            "BoardLib takes it from the last version of the old Kilter app, and that download may have moved. Check for news at "
            "https://github.com/lemeryfertitta/BoardLib, or if you already have the file: ./kilter library use <path to it>"
        ) from e
    finally:
        part.unlink(missing_ok=True)
    store.save_settings(library=None)
    return path


def current_board(library: Library, angle: int | None = None) -> Board:
    saved = store.settings().get("board")
    if not saved:
        raise KilterError(
            "Your board is not set up yet. List them with `./kilter boards`, then: ./kilter setup --size <number> --angle <degrees>"
        )
    return library.board(saved["size"], saved["angle"] if angle is None else angle, saved.get("sets"))


def own_climbs(board: Board) -> list[Climb]:
    """The user's own climbs that can be lit on this board."""
    out = []
    for c in store.own_climbs():
        holds = [(p, board.role(r).id) for p, r in c["holds"]] if c["layout"] == board.layout else []
        if holds and all(p in board.holds for p, _ in holds):
            same = c["angle"] == board.angle
            climb = Climb(c["id"], c["name"], "you", board.angle, c.get("grade") if same else None, holds, note=c.get("note", ""), own=True)
            if not same:
                climb.warnings.append(f"You set this at {c['angle']} degrees and the board is at {board.angle}.")
            out.append(climb)
    return out


def labels(board: Board, climb: Climb) -> dict[int, str]:
    """Names to talk about holds with: H1, H2... from the bottom up for hands, F1, F2... for feet only."""
    out = {}
    for letter, foot in (("H", False), ("F", True)):
        ids = [p for p, r in climb.holds if (board.roles[r].name == "foot") == foot]
        ids.sort(key=lambda p: (board.holds[p].y, board.holds[p].x))
        out |= {p: f"{letter}{n}" for n, p in enumerate(ids, 1)}
    return out


def leds(board: Board, climb: Climb) -> list[tuple[int, str]]:
    return [(board.holds[p].led, board.roles[r].colour) for p, r in climb.holds]


def corner_leds(board: Board) -> list[tuple[int, str]]:
    """The four corner holds in four colours: if these light in the right corners, the size is right."""
    h = board.holds.values()
    corners = [
        min(h, key=lambda a: (-a.y, a.x)),
        min(h, key=lambda a: (-a.y, -a.x)),
        min(h, key=lambda a: (a.y, a.x)),
        min(h, key=lambda a: (a.y, -a.x)),
    ]
    return [(c.led, colour) for c, colour in zip(corners, ("00FF00", "00FFFF", "FF00FF", "FFA500"))]
