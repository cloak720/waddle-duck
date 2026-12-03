# Waddle

A small doodle duck that reminds you to **drink water** and **take breaks**,
then gets out of your way.

Waddle stays hidden off-screen. When a reminder is due it runs in along the top of
the taskbar, hops, and asks. Tap **I drank it** / **Done** and it celebrates and runs
off until the next interval. Tap **Snooze 5m** and it comes back in exactly five minutes.

- Water reminders (default every 30 min) with a daily glass counter and goal
- Break reminders (default every 60 min): stand up, stretch, rest your eyes
- Hidden by default; it appears only for a reminder or when you pick **Show Waddle**
- Lives in the system tray between reminders (hover the icon for the countdowns)
- A tiny chubby duck, about taskbar height, animated as a little puppet: planted
  feet, waddle sway, squash & stretch, head and tuft follow-through, blinking,
  eyes that follow your cursor
- True per-pixel transparency: anti-aliased edges, soft shadows, and clicks pass
  through everywhere except the duck and its bubble. Sharp at any display scaling
- Stays quiet while a full-screen game or presentation is running
- Click the duck for a little trick, or pick it up and toss it
- Optional quack sound (synthesised, no audio files) and "Start with Windows"

## Run

```powershell
pip install -r requirements.txt
pythonw waddle.py
```

Windows 10/11 and Python 3.10+.

## Controls

| Where | What |
| --- | --- |
| Tray icon → **Show Waddle** (or left-click) | Call the duck over for a short visit |
| Tray icon menu | Remind now (water / break), log a glass, water & break intervals, daily goal, pause, quack sound, start with Windows, quit |
| Reminder → **I drank it** / **Done** | Logged; runs off until the next full interval |
| Reminder → **Snooze 5m** | Runs off; back in exactly 5 minutes |
| Click the duck | A little trick and today's glass count |
| Drag the duck | Pick it up and throw it |
| Right-click the duck | Remind now, log a glass, go hide, quit |

Settings and today's counts are saved to `~/.waddle_duck.json`.

## Tests

```powershell
python submission/test_flow.py
```

Drives the real app with a temporary settings file and a fast-forwarded reminder
clock, clicks the real buttons, and prints PASS/FAIL lines.

## Build a standalone .exe

```powershell
./build.ps1
```

Produces `dist/WaddleDuck.exe`.

## License

MIT
