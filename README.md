# Waddle 🦆

A cartoon duck that lives on top of your desktop, zooms, hops, dances and moonwalks
along the taskbar, and reminds you to **drink water** and **take breaks**.

- Always-on-top, transparent overlay — clicks pass through everywhere except the duck
- Water reminders (default every 30 min) with a daily glass counter
- Break reminders (default every 60 min) — stand up, stretch, rest your eyes
- Snooze for 5 minutes, or mark it done
- Grab the duck and **throw it** — it bounces, squashes and gets dizzy
- Click the duck for a random trick (backflip, hearts, dance, zoom)
- Random behaviors: running, hopping, dancing, spinning, moonwalking, napping
- Confetti + splash celebration when you drink or finish a break
- Optional "Start with Windows"
- Smooth supersampled cartoon art (tkinter + Pillow)

## Run

```powershell
pip install -r requirements.txt
pythonw waddle.py
```

(`python waddle.py` works too, it just keeps a console open.)

## Controls

| Action | What happens |
| --- | --- |
| Left-click duck | Random trick + shows water progress |
| Drag & release | Throw the duck! |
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
