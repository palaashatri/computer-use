# computer-use

## Build / Run / Install

You need Windows 10 or 11 and Python 3.10 or newer. Run these in PowerShell:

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

Restart the client and ask for something, for example "open Notepad and write a haiku".

Run the tests:

```powershell
python tests\test_logic.py
```

## License

MIT. See [LICENSE](LICENSE).
