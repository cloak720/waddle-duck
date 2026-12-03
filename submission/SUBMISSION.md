# Waddle: submission notes

## What changed and why

`waddle.py` is largely a rewrite. It keeps the parts that already worked well: the
Win32 layered window, DPI awareness, the tray via pystray, and the "never withdraw,
hide with a transparent frame" rule.

### 1. The duck is now a vector puppet, drawn fresh every frame
The old version cached sprites keyed on a handful of discrete values (8 walk frames,
3 wing angles, tilt in 3° steps), so motion stepped visibly. The new `DuckPainter` draws
each frame from a `Pose`: body, head, wing, tail, tuft, two-part bill and two feet,
each with its own affine transform. It draws at 3x and box-filters down, which takes
about 2 ms. The result is that every motion is continuous:

- **Feet that don't skate.** While walking, a planted foot moves backwards at exactly
  ground speed (`gait()`), then swings forward with a lift and a toe-up. The legs are
  live lines from the hips to the ankles, so they stretch and compress with the body.
  Running caps the cadence and adds speed lines and dust puffs.
- **Squash & stretch** on a bouncy spring: crouch before every hop, stretch going up,
  squash and wobble on landing, and the duck stays roughly the same volume.
- **Secondary motion on springs:** body lean (forward with speed, back when braking),
  head lag against the waddle sway, a jiggly tuft, tail wag, and a wing flap.
- **Turning** passes the facing scale through zero, so the duck turns around instead
  of snapping to a mirror image.
- **Life:** breathing, random single and double blinks, the eye following the mouse
  cursor, looking up at you during a reminder, and fidgets (hop, wave, head tilt, preen).
- **Expressions:** open, wide, half-closed, closed, happy ^ ^, sleepy and dizzy eyes;
  extra blush when happy; a hinged lower bill that opens to show a mouth.
- **Art direction:** a chubby white body with a cel-shaded belly, one shared navy
  outline across tail, body, neck and head, a small dot eye with a highlight, a pink
  blush, a rounded two-tone upturned bill and yellow feet (the far foot slightly
  darker for depth).

### 2. Behaviour is scripted, not a pile of timers
Each behaviour (`script_arrive`, `script_reminder`, `script_done`, `script_snooze`,
`script_visit`, `script_leave`) is a short generator that yields a wait time or a
condition. Reading one tells you the whole sequence, for example: run in, then
decelerate to a skid stop, turn toward the screen centre, hop with an "!", then
pop the bubble. Locomotion is accel/decel-limited, so arrivals and departures ease
in and out. Leaving has a crouch-and-lean anticipation beat before the dash.

### 3. The reminder card
- White card with a navy doodle outline, a soft blurred shadow and a curved tail
  that points at the duck's head.
- An icon badge (a water drop, or a steaming cup for breaks), a semibold title,
  muted subtitle text, and for water a row of drops showing today's progress
  toward the daily goal.
- Pill buttons with a bottom lip, hover and pressed states, and a check icon on the
  primary action. A button fires on release over the same button, like a native one.
- Shapes are drawn at 4x and downsampled. **Text is drawn at native physical
  resolution afterwards**, so it is as crisp as system text at 125%.
- The card pops in on a spring (scaling from the tail tip, with a fade) and shrinks
  away after you answer.
- The reactions are different for each answer: "I drank it" gives confetti, water
  drops, happy eyes and a "+1 glass · 4/8 today" pill, with a bigger celebration when
  you reach the goal. "Done" on a break is a big wing-up stretch with sparkles.
  "Snooze" is a sleepy double nod with a "z" and "back in 5 min".

### 4. Reliability
- **Scheduling** lives in a small `Schedule` class on a monotonic clock, so wall-clock
  changes can't fire reminders early. Snooze is `click + 5 min` exactly. Pausing
  freezes the countdowns and resuming carries on from where they stopped.
  If both reminders are due, they are asked one after the other without leaving
  the screen. A reminder never gets lost.
- **The tick loop** can't die silently under `pythonw`. Exceptions are logged to
  `%TEMP%\waddle.log` and the loop reschedules itself anyway. While hidden it only
  wakes every 250 ms and renders nothing.
- The window is `WS_EX_NOACTIVATE`, so clicking the duck never steals focus from
  your app. It re-asserts topmost every 3 s with `SetWindowPos` (no activation).
- Hit-testing uses the alpha of the frame that was actually rendered, so only the
  duck itself is grabbable. Everything else is click-through.
- Settings are validated (type and range) and written atomically (temp file and
  `os.replace`).
- Automatic reminders wait while a full-screen D3D game or presentation is running.
  Manual "remind now" always works.
- Frames are paced at 60 fps with time-based motion (`dt`). Premultiplied BGRA comes
  straight from Pillow (`tobytes("raw", "BGRa")`). The median frame is about 5 ms.
- The quack is synthesised in memory (a falling buzzy tone shaped by two formants),
  which replaces the harsh `Beep` calls. No audio files are needed.
- The tray menu shows today's count, has radio submenus for the water and break
  intervals and the daily goal, and its tooltip shows live countdowns.
- The tray icon is the duck's head in a round badge, so it still reads at 16 px.

## How to run

```powershell
pip install -r requirements.txt     # pillow, pystray (unchanged)
pythonw waddle.py
```

Tests and assets:

```powershell
python submission/test_flow.py           # automated flow test (temp config, no sound)
python submission/make_contact_sheet.py  # pose sheets + walk/run GIFs
python submission/capture_screens.py     # real on-screen captures (ImageGrab)
```

## Test results (`submission/test_flow.py`)

The test drives the real app. It moves the reminder clock forward
(`waddle.CLOCK_OFFSET`) instead of waiting, and clicks the real bubble buttons with
mouse events on the window.

```
PASS  hidden at start  (mode=hidden, window at (-32000, -32000))
PASS  water: runs in from a screen edge  (first x=1603, screen 0..1536)
PASS  water: asks with two buttons  (reminder=water, label 'I drank it')
PASS  water: 'I drank it' is counted  (0 -> 1)
PASS  water: runs off and hides after 'I drank it'
PASS  water: next water reminder = interval  (1800.0s from click, expected 1800s)
PASS  water: does not come back 10 s before the interval
PASS  water: comes back when the interval is up
PASS  water: runs off and hides after 'Snooze 5m'
PASS  water: snooze = exactly 5 min  (300.0s from click)
PASS  water: not back at 4m50s
PASS  water: back after 5 min
PASS  break: runs in from a screen edge  (first x=1601, screen 0..1536)
PASS  break: asks with two buttons  (reminder=break, label 'Done')
PASS  break: 'Done' is counted  (0 -> 1)
PASS  break: runs off and hides after 'Done'
PASS  break: next break reminder = interval  (3600.0s from click, expected 3600s)
PASS  break: does not come back 10 s before the interval
PASS  break: comes back when the interval is up
PASS  break: runs off and hides after 'Snooze 5m'
PASS  break: snooze = exactly 5 min  (300.0s from click)
PASS  break: not back at 4m50s
PASS  break: back after 5 min
PASS  frame time comfortably under 16 ms (median)  (median 5.6 ms, p95 7.9 ms)
PASS  no layered-window update failures  (failed=0)

25/25 checks passed
RESULT: PASS
```

A separate smoke run also completed with no logged exceptions. It covered Show
Waddle (visit, then leave), clicking the duck, logging a glass from the tray,
changing an interval, a reminder arriving mid-visit, pause and resume, and "Go hide".

## Screenshots

| File | What |
| --- | --- |
| `contact_sheet_actual_size.png` | Poses, walk cycle and run cycle at the real 125% size, over light and dark |
| `contact_sheet_4x.png` | The same at 4x, to show the art |
| `walk_cycle.gif`, `run_cycle.gif` | Animated cycles |
| `screen_water_reminder.png` | Real on-screen capture: water reminder over the taskbar |
| `screen_water_reminder_hover.png` | The same, with the primary button hovered |
| `screen_drank_celebration.png` | Real capture, about 0.4 s after "I drank it" |
| `screen_break_reminder.png` | Real capture: break reminder |
| `screen_snooze_reaction.png` | Real capture: snooze reaction |
| `tray_icon.png` | Tray icon at 64, 32 and 16 px |

## Known limitations
- Primary monitor only. If the taskbar is on the side or top, or auto-hidden, the
  duck walks along the bottom of the work area instead.
- The process is system-DPI aware, not per-monitor. Moving between monitors with
  different scaling uses the primary monitor's scale.
- The on-screen captures show whatever was behind the duck on this machine.
- The full-screen check uses `SHQueryUserNotificationState`. Borderless
  "fullscreen" windows that Windows doesn't report as busy won't hold reminders back.
- Count and goal persist for the day. The countdowns themselves restart from a full
  interval each time the app launches.
