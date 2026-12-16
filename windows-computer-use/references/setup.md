# Setup

Requirements: Windows 10/11, Python 3.10+, `python -m pip install pillow comtypes`.

## As a skill (clients that read SKILL.md)

Copy the whole `windows-computer-use` folder into the client's skills directory:

| Client | Directory |
|---|---|
| Claude Code | `%USERPROFILE%\.claude\skills\` |
| Codex | `%USERPROFILE%\.agents\skills\` |
| OpenCode | `%USERPROFILE%\.config\opencode\skills\` |

Skill locations change between releases; check the client's documentation if it is not picked up.

## As an MCP server (any MCP client with a vision model)

```json
{"mcpServers": {"windows-computer-use": {
  "command": "python",
  "args": ["C:\\path\\to\\windows-computer-use\\scripts\\wcu.py", "mcp"]
}}}
```

The client must pass image tool results to the model. Set the client to ask before running tools: the
`confirm` prefix is something the model writes, so the client's approval prompt is the hard stop.

## Standalone, with any OpenAI-compatible vision model

```powershell
$env:OPENAI_API_KEY = "<your key>"
```

```powershell
python scripts\wcu.py agent "Open Notepad and write a haiku" --model <model-name>
```

`--base-url` points it elsewhere (a local server such as Ollama or LM Studio, or a hosted
OpenAI-compatible gateway). Use `--coords norm1000` for models that ground in 0-1000 coordinates, and
`--api-key-env NAME` if the key lives in another variable. In this mode confirmations are asked at your
console and the model cannot approve itself. Screenshots are sent to whatever endpoint you choose.

## Live video and voice (Gemini)

```powershell
python -m pip install google-genai sounddevice
```

```powershell
$env:GEMINI_API_KEY = "<your key>"
```

```powershell
python scripts\wcu.py agent "Help me tidy this spreadsheet" --model gemini-4-live
```

The screen is streamed at 1 frame per second and your microphone is streamed continuously; you can talk
over the model to redirect it. Replies are spoken and printed. `--no-voice` to type instead. Use
headphones. Add `--fallback-model <name>` to switch to screenshots if the live session cannot start.
`--media images` forces screenshots. Any model without "live" or "native-audio" in its Gemini name uses
screenshots and the accessibility tree automatically.

Live mode exists only in this standalone runner: skill and MCP clients pass models still images.
Everything you say and everything on the streamed screen or window goes to Google.

## Background mode

```powershell
python scripts\wcu.py agent "Fill in the form" --model <model-name> --window "Form title" --no-voice
```

`--window` locks to one window and unlocks on exit; it combines with live mode. It works best with classic
Win32 and WinForms apps. Browser, Electron, WPF and Store apps vary; some ignore background input or
jump to the front. Games cannot be driven this way. Some anti-cheat systems object to automation tools
running at all, so check your game's rules. Confirmation questions appear in the runner's terminal.

For a second pointer and keyboard, use the child desktop below.

## Browser and Electron apps

```powershell
python scripts\wcu.py browser https://example.com
```

Starts a separate headless Edge and attaches to it (`--visible` to see it, `--app chrome` for Chrome). For an
app already started with `--remote-debugging-port=9222`, use `attach`. While that port is open, any program
on the PC can control the app. `close` quits the attached browser.

## Child desktop

```powershell
python scripts\wcu.py child status
```

```powershell
python scripts\wcu.py child enable
```

`enable` is needed once, is machine-wide and raises the Windows administrator prompt. Then `child open`,
`child run see`, `child run do "..."` and `child close`; `child disable` turns the setting off. Agents run
these themselves. Opening is a new sign-in (possible password prompt, startup apps run again); closing ends
every program inside. Whether an edition can connect is up to Windows.

## Controls

- Move the mouse, click or press a key: the current batch stops.
- Press Esc twice: everything stops until `python scripts\wcu.py resume`.
- Takeover detection is active only while actions are running.
- Locked: your mouse and keyboard are ignored unless you switch to the locked window. Stop with
  Ctrl+Alt+End or `wcu.py stop`.

## Limits

- Cannot drive windows running as administrator, UAC prompts or the lock screen.
- Needs an unlocked, interactive desktop.
- Outside live mode there is no video or voice input. `watch` gives several frames; for voice, dictate into
  your client with Win+H.
- Games and custom-drawn apps expose no elements; use coordinates.
