# Waddle 🦆

A tiny duck that lives on top of your desktop, waddles along the taskbar, and
reminds you to **drink water** and **take breaks**.

- Always-on-top, transparent overlay — clicks pass through everywhere except the duck
- Water reminders (default every 30 min) with a daily glass counter
- Break reminders (default every 60 min) — stand up, stretch, rest your eyes
- Snooze for 5 minutes, or mark it done
- Drag the duck anywhere — it drops back down to the taskbar
- Click the duck to see today's water count
- Optional "Start with Windows"
- Zero dependencies — just Python's built-in `tkinter`

## Run

```powershell
pythonw waddle.py
```

(`python waddle.py` works too, it just keeps a console open.)

## Controls

| Action | What happens |
| --- | --- |
| Left-click duck | Quack + shows water progress |
| Drag duck | Move it; it falls back to the taskbar |
| Right-click duck | Menu: remind now, intervals, daily goal, pause, sound, start with Windows, quit |
| **Drank it! / Done!** | Logs it and resets the timer |
| **Snooze 5m** | Asks again in 5 minutes |

Settings and today's water count are saved to `~/.waddle_duck.json`.

## Build a standalone .exe

```powershell
./build.ps1
```

Produces `dist/WaddleDuck.exe`. Every push to `main` is also built automatically by
GitHub Actions (download it from the workflow run's artifacts), and pushing a tag like
`v1.0.0` publishes the exe as a release.

## License

MIT
