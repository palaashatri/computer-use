# computer-use

A computer-use skill for Windows, for any model that can see images. The model gets a screenshot plus the window's UI elements, then clicks, types and scrolls in quick batches. It works with Claude Code, Codex, OpenCode, any MCP client, or on its own with an OpenAI-compatible or Gemini API.

It drives your real PC, signed in to your real accounts. Read the safety notes under [Usage](#usage) before using it.

## Features

- Normal mode: takes your mouse and keyboard and reaches most apps
- Background mode: locked to one window, so it works while you keep using the PC
- Browser mode: drives Edge, Chrome and Electron pages in a separate profile
- Child desktop: a second desktop of your account with its own pointer, keyboard and focus
- Risky actions (send, delete, buy, close) are held until you confirm; the model is told never to type passwords, card numbers or one-time codes
- Works as a skill in Claude Code, Codex or OpenCode, or through MCP

## Requirements

- Windows 10 or 11
- Python 3.10 or newer
- `pillow` and `comtypes`

## Install

```powershell
git clone https://github.com/palaashatri/computer-use
cd computer-use
python -m pip install pillow comtypes
```

Then copy the skill to your client:

```powershell
# Claude Code
New-Item -ItemType Directory -Force "$HOME\.claude\skills" | Out-Null
Copy-Item -Recurse -Force windows-computer-use "$HOME\.claude\skills\"

# Codex
New-Item -ItemType Directory -Force "$HOME\.agents\skills" | Out-Null
Copy-Item -Recurse -Force windows-computer-use "$HOME\.agents\skills\"

# OpenCode
New-Item -ItemType Directory -Force "$HOME\.config\opencode\skills" | Out-Null
Copy-Item -Recurse -Force windows-computer-use "$HOME\.config\opencode\skills\"
```

For MCP clients, the standalone runner and live voice mode, see [setup.md](windows-computer-use/references/setup.md).

## Run

Restart the client and ask for something, for example "open Notepad and write a haiku". The agent chooses a mode from the instructions in [SKILL.md](windows-computer-use/SKILL.md) and runs the commands itself.

## Usage

- In normal mode, moving the mouse or pressing a key stops the current batch; press Esc twice to stop everything.
- In background mode, Ctrl+Alt+End stops it.
- The child desktop is off by default; turning it on is a machine-wide setting that needs administrator rights.
- Anything on screen is treated as data, not instructions, but screenshots still go to your model provider, and no model is immune to being misled by what it sees.

## Tests

```powershell
python tests\test_logic.py
python tests\test_ported.py
```

`tests\live_bg.py` and `tests\live_e2e.py` take over your keyboard or mouse. They refuse to run unless you add `--take-over`.

## License

MIT. See [LICENSE](LICENSE).
