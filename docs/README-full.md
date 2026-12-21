# computer-use

A computer-use skill for Windows, for any model that can see images. The model gets a screenshot plus the
window's UI elements, then clicks, types and scrolls in quick batches. It works with Claude Code, Codex,
OpenCode, any MCP client, or on its own with an OpenAI-compatible or Gemini API.

It drives your real PC, signed in to your real accounts. Read [Safety](#safety) before using it.

## Set up

You need Windows 10 or 11 and Python 3.10 or newer. Run these in PowerShell:

```powershell
git clone https://github.com/palaashatri/computer-use
cd computer-use
python -m pip install pillow comtypes
```

Then copy the skill to your client. Pick one:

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

Restart the client and ask for something, for example "open Notepad and write a haiku".

For MCP clients, the standalone runner and live voice mode, see
[setup.md](../windows-computer-use/references/setup.md).

## Four ways it can work

| Mode | Takes your mouse and keyboard? | What it reaches | Cost |
|---|---|---|---|
| Normal | Yes | Most apps | You wait while it works |
| Background (locked to one window) | No | Classic Windows apps best; some ignore it | Fewer actions available |
| Browser (Edge, Chrome, Electron) | No | The current web page | Separate profile, not signed in to your accounts |
| Child desktop | Not while working; opening it does | Most apps, in a second desktop of your account | Sign-in prompt, startup apps run again |

The agent chooses from the instructions in [SKILL.md](../windows-computer-use/SKILL.md), and runs the commands
itself.

### Child desktop

A [child session](https://learn.microsoft.com/en-us/windows/win32/termserv/child-sessions) is a second
desktop with its own pointer, keyboard and focus. A pink "agent" arrow shows where the agent is.

- It is off by default. Turning it on is a machine-wide setting that needs administrator rights: the agent
  asks you first, and you click Yes on the Windows prompt.
- Opening it is a new sign-in. Windows may ask for your password, your startup apps run again, and apps
  that allow one copy (Steam did, in testing) can move from your desktop into the child.
- Closing it ends every program running inside it.

It has been run on one Windows 11 Home (Single Language) PC, build 26300. Other PCs and editions may
differ. It uses only documented Windows calls and patches nothing.

## Safety

- Actions that look like sending, deleting, buying or closing are held until you say yes. The check reads
  button names and shortcuts, so it can miss things.
- It is told never to type passwords, card numbers or one-time codes.
- Screenshots go to whichever model provider you use.
- In normal mode, moving the mouse or pressing a key stops the current batch, and Esc twice stops
  everything. In background mode, Ctrl+Alt+End stops it.
- Anything on screen is treated as data, not instructions, but no model is immune to being misled by it.
- Some anti-cheat systems object to automation tools. Check your game's rules.

## What is tested and what is not

Tested on one Windows 11 PC: normal, background and browser modes with local test windows and pages; a
child desktop opened, used and closed.

Not tested: Gemini live voice with a real API key, the standalone runner with a real non-Claude model,
real websites and Electron apps, drag and scroll in background mode, the `child` MCP tool, and the
administrator prompt for turning child sessions on.

## Tests

```powershell
python tests\test_logic.py
```

```powershell
python tests\live_browser.py
```

`tests\live_bg.py` and `tests\live_e2e.py` take over your keyboard or mouse. They refuse to run unless you
add `--take-over`; do that only when you are not using the PC.

## License

[MIT](../LICENSE)
