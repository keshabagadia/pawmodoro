# Pawmodoro

A Pomodoro timer with a desktop pet that keeps you company while you focus.

During focus, a small companion sits in the corner. When break time hits, they walk on screen for a nap — then stroll off when it’s time to get back to work.

Right now the companion is a cat. Dogs (and other pals) are planned.

## Features

- Classic Pomodoro cycle (focus → short break → long break)
- Always-on-top timer window
- Corner companion during focus (grows as the session nears its end)
- Full-screen walk-in / nap / walk-out animations on breaks
- Adjustable focus, break, and session settings
- Windows `.exe` build via PyInstaller

## Requirements

- Windows
- Python 3.10+
- Dependencies in `requirements.txt`:
  - `opencv-python`
  - `Pillow`
  - `numpy`

## Run from source

```powershell
cd c:\git\fatcat-focus
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python main.py
```

## Build the exe

```powershell
pip install pyinstaller
pyinstaller FatCatFocus.spec
```

The built app lands in `dist/FatCatFocus.exe`. Config is saved next to the exe as `config.json`.

## Settings

Defaults (editable in-app under **Settings**):

| Setting | Default |
|---------|---------|
| Focus | 25 min |
| Short break | 5 min |
| Long break | 15 min |
| Sessions before long break | 4 |

## Project layout

```
main.py              # app entry point
requirements.txt
FatCatFocus.spec     # PyInstaller build (name still legacy)
icon.ico
neko1.webm           # walk animation
neko2.webm           # corner / nap animation
config.json          # local settings (not committed)
```

## Roadmap

- [ ] Rename leftover `FatCatFocus` bits to `Pawmodoro`
- [ ] Move companion videos under `assets/` (e.g. `assets/cat/`)
- [ ] Support multiple companions (dog next)
- [ ] Companion picker in settings

## Credits

Cat animations inspired by classic desktop neko-style companions. Walk/nap clips currently use assets referenced from [zokuzoku](https://zokuzoku.github.io/).

## License

Add a license when you publish (MIT is a common choice for small tools like this).
