# Kilter Board for Agents

Run a Kilter Board from Claude Code or Codex. Say what you want to climb and it lights up. Say how it went and it goes in your log. If you film a go, it reads your moves.

## Start

You need a computer with Bluetooth, [Claude Code](https://claude.com/claude-code) or [Codex](https://openai.com/codex/), and [uv](https://docs.astral.sh/uv/) or Python 3.11 or newer.

```bash
git clone https://github.com/sonnidyson/kilter-board-for-agents-open.git
```

Open the folder in Claude Code or Codex and say:

> Set me up

It fetches the climb library (about 115 MB to download, 200 MB on disk), asks which board you have, and lights the four corners to check.

## Then just ask

- "Find me three V5s I haven't tried"
- "Light the second one"
- "Sent it, third go. Heel on the last move was the trick"
- "What have I done this month?"
- "Set me something around V4 that goes left to right"
- "Here's a video of that go. Where did I hang about?"

## Without an agent

It is one command, so you can type it yourself:

```bash
./kilter search --grade V4-V6 --new
```

```bash
./kilter light "name of the climb"
```

```bash
./kilter log --sent --tries 3
```

`./kilter --help` lists the rest.

## Video (optional)

You never need a camera: lighting, searching and logging work without one.

If you do want your moves read, prop your phone up with the whole board in shot, film one go on the lit climb, and hand over the clip. You get each hand move with its hold and time, pictures to check it against, and a side by side of two goes. It runs on your computer (Apple silicon Mac, Windows or 64-bit Linux) and needs another 100 to 170 MB of downloads.

What to expect: a first draft of what you did, not a measurement of how hard you pulled. So far it has been tuned and checked on two goes on one climb, on one board, where it got every hand move right and about four feet in five. Other boards, angles and lighting will be less tidy, so check the pictures.

## Good to know

- **Your data stays with you.** Settings, log, climbs and videos are in `data/`, which git ignores. If your agent looks at pictures from a video, those go to the agent like anything else you show it.
- **The library is frozen.** It comes from the last version of the old Kilter app, through [BoardLib](https://github.com/lemeryfertitta/BoardLib), and stops in early 2026. This does not log in to Kilter, so newer climbs and your old logbook are not here.
- **One phone at a time.** A board takes one Bluetooth connection, so close the Kilter app before lighting.
- **On a Mac,** the app you run this from needs Bluetooth turned on in System Settings, Privacy & Security, Bluetooth.
- **Permissions.** `.claude/settings.json` lets Claude Code run `./kilter` without asking each time. Delete it if you would rather be asked.
- **Mac first.** It was built and tried on a Mac. Linux and Windows run the same code but have not been tried at a real board. On Windows, use `uv run kilter` in place of `./kilter`.

## Credits

[BoardLib](https://github.com/lemeryfertitta/BoardLib) for the library, [Bleak](https://github.com/hbldh/bleak) for Bluetooth, and [MediaPipe](https://github.com/google-ai-edge/mediapipe) for finding people in video.

This project is not made by, affiliated with or endorsed by Kilter or Aurora Climbing. "Kilter Board" is their name for their product. No climbs or board data are included in this repo.

[MIT licence](LICENSE).
