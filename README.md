# Waddle

A small cartoon duck that reminds you to **drink water** and **take breaks** â€”
then gets out of your way.

Waddle stays hidden off-screen. When a reminder is due it runs in along the taskbar,
asks nicely, and runs back off the edge of the screen once you tap **I drank it** or **Snooze 5m**.

- Water reminders (default every 30 min) with a daily glass counter
- Break reminders (default every 60 min) â€” stand up, stretch, rest your eyes
- **I drank it** â†’ it leaves until the next water interval; **Snooze 5m** â†’ it leaves and comes back in exactly 5 minutes
- Lives in the system tray between reminders
- Tiny doodle-style duck (about taskbar height) with smooth cartoon animation
- True per-pixel transparency: anti-aliased edges, soft shadows, fading effects
- Click the duck for a little trick, or grab it and toss it
- Optional "Start with Windows"

## Run

```powershell
pip install -r requirements.txt
pythonw waddle.py
```

## Controls

| Where | What |
| --- | --- |
| Tray icon â†’ **Show Waddle** | Call the duck over for a quick visit |
| Tray icon menu | Remind now, log a glass, intervals, pause, sound, start with Windows, quit |
| Reminder â†’ **I drank it** / **Snooze 5m** | Runs off-screen; comes back at the next interval or in exactly 5 min |
| Click duck | Little trick + today's water count |
| Right-click duck | Same options as the tray, plus **Go hide** |

Settings and today's water count are saved to `~/.waddle_duck.json`.

## Build a standalone .exe

```powershell
./build.ps1
```

Produces `dist/WaddleDuck.exe`. Every push to `main` is built automatically by
GitHub Actions (download it from the workflow run's artifacts), and pushing a tag like
`v1.0.0` publishes the exe as a release.

## License

MIT
