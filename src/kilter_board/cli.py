"""The `kilter` command."""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from . import KilterError, __version__, bluetooth, store
from . import library as lib

CM = 2.54  # the library is in inches; people are told centimetres

# ---------- words ----------


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def headline(c: lib.Climb) -> str:
    bits = [c.grade or "no grade", f"{c.angle} degrees", f"by {c.setter}"]
    if not c.own:
        bits.append(plural(c.ascents, "ascent"))
        if c.stars:
            bits.append(f"{c.stars:.1f}/3 stars")
    if c.benchmark:
        bits.append("benchmark")
    if c.no_match:
        bits.append("no matching")
    return f"{c.name}  [{c.short_id}]\n{', '.join(bits)}"


def row(c: lib.Climb, tries: dict[str, str]) -> str:
    flags = "".join((" benchmark" if c.benchmark else "", f" ({tries[c.id]})" if c.id in tries else ""))
    count = "yours" if c.own else plural(c.ascents, "ascent")
    return f"{c.short_id:<8}  {c.grade or '?':<8}  {count:>15}  {f'{c.stars:.1f}*' if c.stars else '    '}  {c.name}{flags}"


def picture(board: lib.Board, climb: lib.Climb) -> str:
    """The board as text: every hole in its place, the climb's holds as letters."""
    marks = {"start": "S", "hand": "H", "finish": "T", "foot": "f"}
    lit = {p: marks.get(board.roles[r].name, "#") for p, r in climb.holds}
    xs = {x: i for i, x in enumerate(sorted({h.x for h in board.holds.values()}))}
    ys = sorted({h.y for h in board.holds.values()}, reverse=True)
    grid = {y: [" "] * len(xs) for y in ys}
    for h in board.holds.values():
        grid[h.y][xs[h.x]] = lit.get(h.id, ".")
    return "\n".join(" ".join(grid[y]).rstrip() for y in ys)


def hold_lines(board: lib.Board, climb: lib.Climb) -> str:
    names = lib.labels(board, climb)
    out = []
    for p, r in sorted(climb.holds, key=lambda h: (names[h[0]][0] == "F", int(names[h[0]][1:]))):
        h = board.holds[p]
        out.append(f"  {names[p]:<4} {board.roles[r].name:<7} {h.x * CM:>5.0f} cm across {h.y * CM:>5.0f} cm up   (hold {p})")
    return "\n".join(out)


def day(when: str) -> str:
    return datetime.fromisoformat(when).strftime("%Y-%m-%d")


def entry_line(e: dict) -> str:
    result = f"{e['result']} in {plural(e['tries'], 'try', 'tries')}" if e["result"] == "sent" else f"tried {plural(e['tries'], 'time')}"
    note = f'  "{e["note"]}"' if e.get("note") else ""
    number = f"#{e['id']}" if "id" in e else ""
    return f"{number:<4} {day(e['at'])}  {e.get('grade') or '?':<8}  {e['name']} at {e['angle']}, {result}{note}"


# ---------- setting up ----------


def cmd_status(_) -> str:
    s = store.settings()
    out, todo = [f"Kilter Board for Agents {__version__}. Your data is in {store.data_dir()}"], []
    library = None
    try:
        library = lib.Library.open()
        n, newest = library.count()
        out.append(f"Library: {n:,} climbs, up to {newest}")
    except KilterError as e:
        out.append(f"Library: none yet. {e}" if lib.library_path().exists() else "Library: none yet")
        todo.append("./kilter library get")
    if s.get("board") and library:
        board = lib.current_board(library)
        out.append(f"Board: {board.name} at {board.angle} degrees, with {' and '.join(board.sets.values())}")
    elif not s.get("board"):
        out.append("Board: not set")
        todo.append("./kilter boards, then ./kilter setup --size <number> --angle <degrees>")
    ble = s.get("bluetooth")
    out.append(f"Bluetooth: {ble['name'] or ble['address']}" if ble else "Bluetooth: no board used yet")
    if not ble:
        todo.append("./kilter test, standing at the board, to check the size is right")
    entries = store.read_log()
    sent = len({(e["climb"], e["angle"]) for e in entries if e["result"] == "sent"})
    out.append(f"Log: {plural(len(entries), 'entry', 'entries')}, {plural(sent, 'climb')} sent" if entries else "Log: empty")
    from . import video

    out.append("Video: ready" if video.ready() else "Video: not set up (optional). To add it: ./kilter video setup")
    if todo:
        out += ["", "Next:", *(f"  {i}. {t}" for i, t in enumerate(todo, 1))]
    return "\n".join(out)


def cmd_library(a) -> str:
    if a.what == "use":
        if not a.path:
            raise KilterError("Where is it? ./kilter library use <path to the file>")
        path = Path(" ".join(a.path)).expanduser().resolve()
        library = lib.Library(path)
        store.save_settings(library=str(path))
    else:
        if lib.library_path().exists() and not a.again:
            library = lib.Library.open()
            return f"You already have the library: {library.count()[0]:,} climbs, up to {library.count()[1]}. To fetch it again: ./kilter library get --again"
        print("Fetching the climb library with BoardLib. It is about 115 MB, so give it a few minutes.", file=sys.stderr, flush=True)
        library = lib.Library(lib.get_library())
    n, newest = library.count()
    return f"Library ready: {n:,} climbs, up to {newest}."


def cmd_boards(_) -> str:
    out, board = [], None
    for s in lib.Library.open().sizes():
        if s["board"] != board:
            board = s["board"]
            out.append(board)
        about = f" ({s['about']})" if s["about"] else ""
        out.append(f"  {s['size']:>3}  {s['name']}{about}: {', '.join(s['sets'].values())}")
    return "\n".join(out) + "\nSizes are in feet, width x height. Save yours with: ./kilter setup --size <number> --angle <degrees>"


def cmd_setup(a) -> str:
    library = lib.Library.open()
    before = store.settings().get("board") or {}
    size = a.size if a.size is not None else before.get("size")
    angle = a.angle if a.angle is not None else before.get("angle")
    if size is None or angle is None:
        raise KilterError("Give both the size and the angle: ./kilter setup --size <number> --angle <degrees>. Sizes: ./kilter boards")
    sets = None if size != before.get("size") else before.get("sets")
    if a.sets:
        known = library.board(size, angle).sets
        wanted = [lib.plain(w) for w in re.split(r"[,;]", a.sets) if w.strip()]
        sets = [i for i, name in known.items() if lib.plain(name) in wanted or str(i) in wanted]
        if lib.plain(a.sets) == "all":
            sets = None
        elif len(sets) != len(wanted):
            raise KilterError(f"Hold sets for that size are: {', '.join(known.values())}. Separate them with commas, or use --sets all")
    board = library.board(size, angle, sets)
    store.save_settings(board={"size": size, "angle": angle, "sets": sets})
    n = sum(1 for _ in library._climbs(board))
    warn = ""
    if not n:
        warn = f"\nNothing is graded at {angle} degrees. This board has climbs at {', '.join(map(str, library.angles(board)))}."
    return f"Saved: {board.name} at {angle} degrees, with {' and '.join(board.sets.values())}. {plural(n, 'climb')} to choose from.{warn}"


def cmd_scan(a) -> str:
    boards = bluetooth.scan()
    if not boards:
        raise KilterError(bluetooth.explain({"code": "none"}))
    if a.use:
        want = a.use.lower()
        hits = [b for b in boards if want in b["name"].lower() or want in b["address"].lower()]
        if len(hits) != 1:
            raise KilterError(f'"{a.use}" matches {plural(len(hits), "board")} in range:\n{bluetooth._list(hits or boards)}')
        saved = bluetooth.remember(hits[0], a.api)
        return f"Saved {saved['name'] or saved['address']} as your board."
    more = "\nTo choose one: ./kilter scan --use <part of its name or address>" if len(boards) > 1 else ""
    return f"{plural(len(boards), 'board')} in range:\n{bluetooth._list(boards)}{more}"


# ---------- choosing and lighting ----------


def _history(entries: list[dict] | None = None) -> dict[str, str]:
    out: dict[str, str] = {}
    for e in store.read_log() if entries is None else entries:
        if out.get(e["climb"]) != "sent":
            out[e["climb"]] = e["result"]
    return out


def cmd_search(a) -> str:
    library = lib.Library.open()
    board = lib.current_board(library, a.angle)
    grades = library.parse_grades(a.grade) if a.grade else None
    past = _history()
    skip = {c for c, r in past.items() if a.new or (a.unsent and r == "sent")}
    text = " ".join(a.text)
    least = a.min_ascents if a.min_ascents is not None else (20 if a.sort in ("random", "stars") else 0)
    found = library.search(board, text, grades, a.setter or "", a.benchmark, least, a.sort, skip, a.limit)
    if text and not (a.setter or a.benchmark):
        found = [c for c in lib.own_climbs(board) if lib.plain(text) in lib.plain(c.name)] + found
    if not found:
        return f"Nothing matches on {board.name} at {board.angle} degrees. Try a wider grade, or fewer filters."
    note = f", {least}+ ascents" if least else ""
    return f"{board.name} at {board.angle} degrees{note}\n" + "\n".join(row(c, past) for c in found[: a.limit])


def _pick(a) -> tuple[lib.Board, lib.Climb]:
    library = lib.Library.open()
    board = lib.current_board(library, a.angle)
    return board, library.find(board, " ".join(a.climb))


def _with_warnings(c: lib.Climb, text: str) -> str:
    return "\n".join([text, *(f"Note: {w}" for w in c.warnings)])


def cmd_show(a) -> str:
    board, climb = _pick(a)
    past = [f"  {entry_line(e)}" for e in store.read_log() if e["climb"] == climb.id]
    parts = [
        headline(climb),
        *([climb.note] if climb.note else []),
        "",
        picture(board, climb),
        "S start  H hand  T top  f foot only",
        "",
        hold_lines(board, climb),
    ]
    if past:
        parts += ["", "Your log:", *past]
    return _with_warnings(climb, "\n".join(parts))


def cmd_light(a) -> str:
    board, climb = _pick(a)
    lit = bluetooth.light(lib.leds(board, climb))
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    store.save_settings(last={"climb": climb.id, "angle": climb.angle, "at": now})
    return _with_warnings(climb, f"Lit on {lit['name'] or lit['address']}: {headline(climb)}")


def cmd_clear(_) -> str:
    lit = bluetooth.light([])
    return f"{lit['name'] or lit['address']} is dark."


def cmd_test(_) -> str:
    board = lib.current_board(lib.Library.open())
    lit = bluetooth.light(lib.corner_leds(board))
    return (
        f"Sent four lights to {lit['name'] or lit['address']}, set up as {board.name}.\n"
        "Look at the board. They should be the four corner holds: top left green, top right cyan, bottom left magenta, bottom right orange.\n"
        "If they are anywhere else, the size is wrong: pick another from `./kilter boards` and run `./kilter setup` again."
    )


def cmd_holds(a) -> str:
    library = lib.Library.open()
    board = lib.current_board(library, a.angle)
    usage = library.usage(board)
    holds = sorted(board.holds.values(), key=lambda h: (h.y, h.x))
    if a.near is not None:
        if a.near not in board.holds:
            raise KilterError(f"There is no hold {a.near} on {board.name}.")
        c = board.holds[a.near]
        holds = [h for h in holds if (h.x - c.x) ** 2 + (h.y - c.y) ** 2 <= (a.within / CM) ** 2]
    if a.used:
        holds = [h for h in holds if usage[h.id]["hand"] >= a.used]
    if a.grade:
        low, high = library.parse_grades(a.grade)
        rank = {label: d for d, label in library.grades.items()}
        holds = [h for h in holds if usage[h.id]["grade"] and low <= rank[usage[h.id]["grade"]] <= high]
    if not holds:
        return "No holds match. Try fewer filters."
    out = [
        f"{board.name} at {board.angle} degrees. Where each hold is, how many climbs use it (of those with 10+ ascents), "
        "and the middle grade of the climbs with it as a hand hold. That is not how hard the hold is."
    ]
    for h in holds:
        u = usage[h.id]
        out.append(
            f"hold {h.id}  {h.x * CM:.0f} cm across {h.y * CM:.0f} cm up  {board.sets[h.set_id]}  hand {u['hand']}  foot {u['foot']}  {u['grade'] or 'unused'}"
        )
    return "\n".join(out)


def _ids(words: list[str] | None) -> list[int]:
    try:
        return [int(w) for word in words or [] for w in word.replace(",", " ").split()]
    except ValueError:
        raise KilterError("Holds are given by number. See them with: ./kilter holds") from None


def cmd_set(a) -> str:
    name = " ".join(a.name).strip()
    if not name:
        raise KilterError("Give the climb a name.")
    mine = store.own_climbs()
    old = next((c for c in mine if lib.plain(c["name"]) == lib.plain(name)), None)
    if a.delete:
        if not old:
            raise KilterError(f'You have no climb of your own called "{name}".')
        store.save_own_climbs([c for c in mine if c is not old])
        return f'Deleted your climb "{old["name"]}". Anything you logged on it is still in the log.'
    if old and not a.replace:
        raise KilterError(f'You already have a climb called "{old["name"]}". Add --replace to change it.')
    library = lib.Library.open()
    board = lib.current_board(library, a.angle)
    holds = [[p, role] for role in ("start", "hand", "finish", "foot") for p in _ids(getattr(a, role))]
    ids = [p for p, _ in holds]
    count = Counter(role for _, role in holds)
    if missing := [p for p in ids if p not in board.holds]:
        raise KilterError(f"Not on {board.name}: {', '.join(map(str, missing))}. See the holds with: ./kilter holds")
    if double := [p for p, n in Counter(ids).items() if n > 1]:
        raise KilterError(f"Used twice: {', '.join(map(str, double))}. Each hold gets one colour.")
    if not (1 <= count["start"] <= 2 and 1 <= count["finish"] <= 2):
        raise KilterError("A climb needs one or two --start holds and one or two --finish holds.")
    grade = None
    if a.grade:
        low, high = library.parse_grades(a.grade)
        if library.grades[low].split("/")[-1] != library.grades[high].split("/")[-1]:
            raise KilterError("Give one grade, like V4 or 6b+.")
        grade = library.grades[low]
    number = max((int(c["id"].removeprefix("own-")) for c in mine), default=0) + 1
    new = {
        "id": old["id"] if old else f"own-{number}",
        "name": name,
        "layout": board.layout,
        "angle": board.angle,
        "grade": grade,
        "note": a.note or "",
        "holds": holds,
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    store.save_own_climbs([c for c in mine if c is not old] + [new])
    climb = next(c for c in lib.own_climbs(board) if c.id == new["id"])
    return f"Saved.\n{headline(climb)}\n\n{picture(board, climb)}\n\nLight it with: ./kilter light {name}"


# ---------- the log ----------


def cmd_log(a) -> str:
    library = lib.Library.open()
    if a.climb:
        board = lib.current_board(library, a.angle)
        climb = library.find(board, " ".join(a.climb))
    else:
        last = store.settings().get("last")
        if not last or datetime.now().astimezone() - datetime.fromisoformat(last["at"]) > timedelta(hours=12):
            raise KilterError("Which climb? Nothing has been lit in the last 12 hours. Give its name: ./kilter log <name> --sent")
        board = lib.current_board(library, last["angle"] if a.angle is None else a.angle)
        climb = library.find(board, last["climb"])
    if a.tries < 1:
        raise KilterError("Tries must be 1 or more.")
    if a.video:
        from . import video

        video.load(a.video)
    entry = store.add_entry(
        {
            "at": store.parse_when(a.when).isoformat(),
            "climb": climb.id,
            "name": climb.name,
            "grade": climb.grade,
            "angle": climb.angle,
            "board": board.name,
            "result": "sent" if a.sent else "tried",
            "tries": a.tries,
        }
        | ({"note": a.note} if a.note else {})
        | ({"video": a.video} if a.video else {})
    )
    return _with_warnings(climb, f"Logged: {entry_line(entry)}\nWrong? ./kilter fix, or ./kilter undo")


def _number(text: str) -> int:
    if not text.lstrip("#").isdigit():
        raise argparse.ArgumentTypeError(f"{text} is not an entry number. See them with: ./kilter history")
    return int(text.lstrip("#"))


def cmd_undo(a) -> str:
    return f"Removed: {entry_line(store.remove_entry(a.entry))}"


def cmd_fix(a) -> str:
    changes = {}
    if a.sent or a.tried:
        changes["result"] = "sent" if a.sent else "tried"
    if a.tries is not None:
        if a.tries < 1:
            raise KilterError("Tries must be 1 or more.")
        changes["tries"] = a.tries
    if a.note is not None:
        changes["note"] = a.note
    if a.when:
        changes["at"] = store.parse_when(a.when).isoformat()
    if not changes:
        raise KilterError("Say what to change: --sent, --tried, --tries, --note or --when.")
    return f"Fixed: {entry_line(store.change_entry(a.entry, changes))}"


def cmd_history(a) -> str:
    entries = store.read_log()
    if a.climb:
        text = lib.plain(" ".join(a.climb))
        entries = [e for e in entries if text in lib.plain(e["name"]) or e["climb"].lower().startswith(text)]
    if not entries:
        return "Nothing logged yet." if not a.climb else "Nothing in the log for that."
    return "\n".join(entry_line(e) for e in reversed(entries[-a.limit :]))


def cmd_progress(a) -> str:
    entries = store.read_log()
    if a.days:
        since = datetime.now().astimezone() - timedelta(days=a.days)
        entries = [e for e in entries if datetime.fromisoformat(e["at"]) >= since]
    if not entries:
        return "Nothing logged" + (
            f" in the last {plural(a.days, 'day')}." if a.days else " yet. After a climb: ./kilter log --sent --tries 3"
        )
    goes: dict[tuple, list[dict]] = {}
    for e in entries:
        goes.setdefault((e["climb"], e["angle"]), []).append(e)
    first_ever: dict[tuple, dict] = {}
    for e in store.read_log():
        first_ever.setdefault((e["climb"], e["angle"]), e)
    sent = {k: next(e for e in v if e["result"] == "sent") for k, v in goes.items() if any(e["result"] == "sent" for e in v)}
    flashed = {k for k, e in sent.items() if e["tries"] == 1 and first_ever[k]["id"] == e["id"]}
    projects = {k: v for k, v in goes.items() if k not in sent}
    days = {day(e["at"]) for e in entries}
    title = f"Last {a.days} days" if a.days else f"Since {day(entries[0]['at'])}"
    out = [
        f"{title}: {plural(len(days), 'day')} on the board, {plural(sum(e['tries'] for e in entries), 'go', 'goes')}, {plural(len(sent), 'climb')} sent"
    ]

    def rank(label: str | None) -> tuple:
        font, _, v = (label or "").partition("/")
        return (int(v[1:]) if v[1:].isdigit() else -1, font.rstrip("+"), "+" in font)

    if sent:
        out.append(f"Flashed: {len(flashed)} of {len(sent)}")
        out += ["", "Sent, by grade and angle"]
        table = Counter((e["grade"], e["angle"]) for e in sent.values())
        for (grade, angle), n in sorted(table.items(), key=lambda t: (rank(t[0][0]), t[0][1]), reverse=True):
            out.append(f"  {grade or 'no grade':<8} at {angle}: {n}")
        best = max(sent.values(), key=lambda e: rank(e["grade"]))
        out.append(f"Hardest: {best['name']}, {best['grade'] or 'no grade'} at {best['angle']}, on {day(best['at'])}")
    if projects:
        out += ["", "Not sent yet"]
        for v in sorted(projects.values(), key=lambda v: v[-1]["at"], reverse=True)[:10]:
            total, on = sum(e["tries"] for e in v), len({day(e["at"]) for e in v})
            out.append(
                f"  {v[-1]['name']}, {v[-1]['grade'] or 'no grade'} at {v[-1]['angle']}: {plural(total, 'go', 'goes')} over {plural(on, 'day')}, last {day(v[-1]['at'])}"
            )
        if len(projects) > 10:
            out.append(f"  and {len(projects) - 10} more")
    return "\n".join(out)


# ---------- video ----------


def cmd_video_setup(_) -> str:
    from . import video

    return video.setup()


def cmd_video_read(a) -> str:
    from . import video

    library = lib.Library.open()
    if a.climb:
        board = lib.current_board(library, a.angle)
        climb = library.find(board, a.climb)
    else:
        last = store.settings().get("last")
        if not last:
            raise KilterError('Which climb is it? ./kilter video read <clip> --climb "<name>"')
        board = lib.current_board(library, last["angle"] if a.angle is None else a.angle)
        climb = library.find(board, last["climb"])
    outcome = "sent" if a.sent else "fell" if a.fell else None
    result = video.read(
        Path(a.clip).expanduser(), board, climb, outcome, a.start, a.end, say=lambda s: print(s, file=sys.stderr, flush=True)
    )
    return _with_warnings(climb, video.describe(result))


def cmd_video_list(_) -> str:
    from . import video

    runs = video.runs()
    return (
        "\n".join(
            f"{r['id']}  {r['climb']['name']} at {r['climb']['angle']}, {r['outcome']}, {plural(len(r['moves']), 'move')}" for r in runs
        )
        or "No videos read yet."
    )


def cmd_video_show(a) -> str:
    from . import video

    return video.describe(video.load(a.id))


def cmd_video_compare(a) -> str:
    from . import video

    return video.compare(video.load(a.first), video.load(a.second))


# ---------- the command line ----------


def seconds(text: str) -> float:
    try:
        parts = [float(p) for p in text.split(":")]
        return sum(p * 60**i for i, p in enumerate(reversed(parts)))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text} is not a time. Use 12.5 or 1:05") from None


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="./kilter", description="Light climbs on a Kilter Board, keep a log, and read the moves from a phone video."
    )
    top.add_argument("--version", action="version", version=__version__)
    subs = top.add_subparsers(dest="command", required=True, metavar="command")

    def add(name: str, run, about: str, into=subs):
        p = into.add_parser(name, help=about, description=about)
        p.set_defaults(run=run)
        return p

    def angle(p) -> None:
        p.add_argument("--angle", type=int, help="degrees, if not the saved angle")

    add("status", cmd_status, "what is set up, and what to do next")
    p = add("library", cmd_library, "get the climb library (`get`), or point to a copy you have (`use <path>`)")
    p.add_argument("what", choices=["get", "use"])
    p.add_argument("path", nargs="*")
    p.add_argument("--again", action="store_true", help="fetch it even if you have it")
    add("boards", cmd_boards, "list board sizes and their numbers")
    p = add("setup", cmd_setup, "save your board's size and angle")
    p.add_argument("--size", type=int, help="number from `./kilter boards`")
    p.add_argument("--angle", type=int, help="degrees of overhang")
    p.add_argument("--sets", help='hold sets that are fitted, if not all of them: "Bolt Ons"')
    p = add("scan", cmd_scan, "list Kilter Boards in Bluetooth range")
    p.add_argument("--use", help="save the board whose name or address contains this")
    p.add_argument("--api", type=int, choices=[2, 3], help="only if the lights come out wrong: force the board's API level")
    add("test", cmd_test, "light the four corners, to check the size is right")

    p = add("search", cmd_search, "find climbs that fit your board at its angle")
    p.add_argument("text", nargs="*", help="part of the name")
    p.add_argument("--grade", help="V4, V4-V6, 6b+ or 6b-7a")
    p.add_argument("--setter")
    p.add_argument("--benchmark", action="store_true", help="benchmarks only")
    p.add_argument("--min-ascents", type=int, help="default 0, or 20 when sorting by random or stars")
    p.add_argument("--sort", choices=["popular", "stars", "newest", "random"], default="popular")
    p.add_argument("--unsent", action="store_true", help="leave out climbs you have sent")
    p.add_argument("--new", action="store_true", help="leave out climbs you have ever logged")
    p.add_argument("--limit", type=int, default=15)
    angle(p)
    for name, run, about in (
        ("show", cmd_show, "show a climb as a picture and a list of holds"),
        ("light", cmd_light, "light a climb on the board"),
    ):
        p = add(name, run, about)
        p.add_argument("climb", nargs="+", help="name or id")
        angle(p)
    add("clear", cmd_clear, "turn all the lights off")

    p = add("holds", cmd_holds, "list your board's holds, where they are and how climbs use them")
    p.add_argument("--near", type=int, help="only holds around this one")
    p.add_argument("--within", type=float, default=75, help="how far around, in cm (default 75)")
    p.add_argument("--used", type=int, help="only holds at least this many climbs use as a hand hold")
    p.add_argument("--grade", help="only holds whose climbs have a middle grade in this range, like V2-V4")
    angle(p)
    p = add("set", cmd_set, "save a climb of your own, by hold number")
    p.add_argument("name", nargs="+")
    for role in ("start", "hand", "finish", "foot"):
        p.add_argument(f"--{role}", nargs="+", metavar="HOLD")
    p.add_argument("--grade")
    p.add_argument("--note")
    p.add_argument("--replace", action="store_true")
    p.add_argument("--delete", action="store_true")
    angle(p)

    p = add("log", cmd_log, "log a climb (the one lit last, if you give no name)")
    p.add_argument("climb", nargs="*", help="name or id")
    how = p.add_mutually_exclusive_group(required=True)
    how.add_argument("--sent", action="store_true", help="you got to the top")
    how.add_argument("--tried", action="store_true", help="you did not, yet")
    p.add_argument("--tries", type=int, default=1, help="goes it took this session, counting the send")
    p.add_argument("--note")
    p.add_argument("--when", help="2026-05-04, 2026-05-04 18:30 or yesterday (default now)")
    p.add_argument("--video", help="id of a video you have read")
    angle(p)
    p = add("fix", cmd_fix, "change a log entry (the one added last, if you give no number)")
    p.add_argument("entry", nargs="?", type=_number, help="number from `history`")
    how = p.add_mutually_exclusive_group()
    how.add_argument("--sent", action="store_true")
    how.add_argument("--tried", action="store_true")
    p.add_argument("--tries", type=int)
    p.add_argument("--note")
    p.add_argument("--when")
    p = add("undo", cmd_undo, "remove a log entry (the one added last, if you give no number)")
    p.add_argument("entry", nargs="?", type=_number, help="number from `history`")
    p = add("history", cmd_history, "your log, newest first")
    p.add_argument("climb", nargs="*", help="only this climb")
    p.add_argument("--limit", type=int, default=20)
    p = add("progress", cmd_progress, "sends by grade, flashes and projects")
    p.add_argument("--days", type=int, help="only the last this many days")

    p = subs.add_parser(
        "video",
        help="read the moves from a phone video (optional)",
        description="Read the moves from a phone video of you on the lit climb.",
    )
    v = p.add_subparsers(dest="video_command", required=True, metavar="command")
    add("setup", cmd_video_setup, "install what video needs", v)
    p = add("read", cmd_video_read, "read the moves from a clip", v)
    p.add_argument("clip")
    p.add_argument("--climb", help="name or id (default: the climb lit last)")
    how = p.add_mutually_exclusive_group()
    how.add_argument("--sent", action="store_true", help="you topped it")
    how.add_argument("--fell", action="store_true", help="you came off")
    p.add_argument("--start", type=seconds, default=0.0, help="where in the clip to start, like 5 or 0:05")
    p.add_argument("--end", type=seconds, help="where in the clip to stop")
    angle(p)
    add("list", cmd_video_list, "videos you have read", v)
    p = add("show", cmd_video_show, "show a reading again", v)
    p.add_argument("id")
    p = add("compare", cmd_video_compare, "line two goes on the same climb up, move against move", v)
    p.add_argument("first")
    p.add_argument("second")
    return top


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")  # climb names hold emoji; a Windows console may not
    a = parser().parse_args(argv)
    if getattr(a, "limit", 1) < 1:
        print("--limit must be 1 or more", file=sys.stderr)
        return 2
    try:
        print(a.run(a))
        return 0
    except KilterError as e:
        print(e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 130
