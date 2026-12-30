# Kilter Board for Agents

You are helping someone climb on a Kilter Board. Everything goes through one command, run from this folder: `./kilter`. It lights climbs over Bluetooth, searches the climb library, keeps a log, and can read the moves from a phone video. The user should not need to type commands; you run them and answer in plain words.

## Starting

Run `./kilter status` first. It says what is set up and lists what to do next. The first run of `./kilter` installs what it needs and takes about a minute.

If the user is new, get them to a lit climb. Each step needs the one before:

1. `./kilter library get` fetches the climb library, about 115 MB. Say so and get a yes first. BoardLib takes it from the last version of the old Kilter app.
2. Ask how big their board is and how steep it is. `./kilter boards` lists the sizes. "The normal gym one" is usually 12 x 12 with kickboard, but check. Homewall sizes also need the LED kit.
3. `./kilter setup --size <number> --angle <degrees>`
4. `./kilter test`, once they are at the board. It lights the four corner holds. Ask what they see. If the lights are not at the corners in the colours it names, the size is wrong.

If they are not at the board yet, carry on without the test: finding climbs works from the size and angle they gave. Run it before the first climb is lit.

When they change the angle of the board, run `./kilter setup --angle <degrees>`. Grades depend on it.

## Commands

- Find climbs: `./kilter search [part of name] --grade V4-V6 --setter x --benchmark --sort popular|stars|newest|random --unsent --new`
- See one: `./kilter show <name or id>`
- Light one: `./kilter light <name or id>`
- Turn the lights off: `./kilter clear`
- Pick between boards: `./kilter scan`, then `./kilter scan --use <part of name or address>`
- Log a send: `./kilter log --sent --tries 3 --note "..."`
- Log a session without a send: `./kilter log <name> --tried --tries 5`
- Correct an entry: `./kilter fix [number] --tries 5`, or remove it with `./kilter undo [number]`. Numbers are in `history`; with none it is the entry added last
- Look back: `./kilter history [name]`, `./kilter progress --days 30`
- Make a climb: `./kilter holds --used 20 --grade V2-V4`, then `./kilter set <name> --start .. --hand .. --finish .. --foot .. --grade V4`
- Read a video: `./kilter video setup`, `video read <clip>`, `video list`, `video show <id>`, `video compare <id> <id>`

Every command has `--help`. `log` and `video read` use the climb lit last if no name is given. `--angle` on most commands is for that command only, such as logging or reading a video of a climb done at another angle. Use `setup --angle` only when the board itself has moved.

## Rules

- **Light or clear the board only when the user asks for it.** It is a real wall and someone may be on it. Suggesting a climb is not a reason to light it. If they say "give me something at V5", offer two or three and light the one they pick, unless they asked you to light it.
- **Never pick a board for them.** If `scan` finds several, ask which is theirs.
- **Log only what they tell you.** Ask for the number of tries if they did not say. Do not log a send because a video looked like one.
- **Do not make up climbs, grades or beta.** If the library does not have it, say so. It stopped being updated in early 2026, so newer climbs are missing.
- Their data is in `data/`, which git ignores. Never commit it, and never put the climb library or anything copied from it in the repo, an issue or a pull request.

## Choosing climbs for someone

Read `./kilter progress` and `./kilter history` before suggesting anything. `--new` leaves out everything they have logged, and `--unsent` leaves out what they have sent. "Haven't tried" can only mean not in this log, so say so if the log is new or thin. For "nothing obscure", keep the default order or add `--min-ascents 100`. A session usually wants a few easy climbs first, then the hard ones, and rest between hard goes.

## Making climbs

`./kilter holds` lists each hold, where it is and how climbs use it. The whole board is hundreds of lines, so filter: `--used 20` for holds people really use, `--grade V2-V4` for holds common at that grade, `--near <hold> --within 75` for what is in reach (cm). Nothing records what a hold looks like or how good it is, so say that. The middle grade is that of the climbs that use it, not of the hold.

- One or two start holds, low down; one or two finish holds, near the top.
- Give feet: about one foot hold per hand move, 60 to 120 cm below the hands. Start and hand holds can be stood on too.
- Look at popular climbs near that grade with `show` for how far apart moves usually are.
- `set` saves it and draws it. Show them the drawing, and use `--replace` to change it. Call the grade a guess until someone has climbed it.

## Video

Optional. `./kilter video setup` downloads 100 to 170 MB, so ask first. Everything runs on this computer and the clip goes nowhere, except that you will look at pictures from it.

To film: the climb lit, the phone propped so it does not move, the whole board in shot, one go per clip.

After `video read`:

1. **Open the `moves-*.jpg` pictures and check every move** before you describe the climb. The thick circle is the hold the hand is said to be on; L and R are where the left and right hand were seen (left is the climber's left, and they face the wall). If a picture shows something else, trust the picture and tell the user.
2. Open `board.jpg` if anything looks off. The white dots should sit on the holds. If they do not, nothing in the reading can be used.
3. If it got the outcome wrong, read it again with `--sent` or `--fell`.
4. Ask if they want it logged, and how many goes it took: `./kilter log <name> --angle <degrees> --tried --tries 2 --video <id>`.

What it can tell: which hand went to which hold, in what order, and roughly how long was spent before each move. What it cannot: how hard they pulled, body tension, whether a foot cut, or why they fell. Feet are wrong about one time in five. Give coaching as a suggestion to try, from what you can see in the pictures, never as something that was measured.

If the board is not found, check in this order: is it the right climb, is the whole board in shot and lit, did the phone move. Then try `--start` and `--end` to cut out walking to and from the phone.

## When Bluetooth fails

The command says what to do; pass that on. The usual reasons:

- **macOS permission.** The app you run in needs Bluetooth turned on in System Settings, Privacy & Security, Bluetooth, and then to be quit and reopened. The user has to do this. If that app is the one you are in, tell them this conversation will close and can be reopened after.
- **Sandbox.** If you run commands in a sandbox, it may block Bluetooth, and the internet for setup. Ask to run `./kilter` outside it.
- **Another phone is connected.** A board takes one connection at a time, so the Kilter app must be closed on every phone nearby.
- **Bluetooth needs a computer next to the board.** A cloud session cannot light anything.

## Working on the code

- `src/kilter_board/`: `cli.py` commands, `library.py` climb library, `protocol.py` bytes for the board, `ble_worker.py` the only Bluetooth code (its own process), `store.py` settings and log, `video/` clip reading.
- Test with `uv run --extra video pytest`, and `uv run ruff check . && uv run ruff format --check .`
- Tests use an invented board. Never add real library data, not even one climb.
- The timing in `ble_worker.py` was found on a real board. Do not change it without one.
