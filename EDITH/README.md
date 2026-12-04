# E.D.I.T.H. — personal AI assistant for Windows

A voice-controlled desktop assistant with a sci-fi HUD, powered by Google Gemini
(Google AI Studio). Talk or type to it, and it acts on your PC.

## What it can do
| Area | Examples |
|---|---|
| Apps & system | "open VS Code", "close Chrome", "set volume to 40", "mute", "next song", "take a screenshot", "lock my PC", "how's my battery?" |
| Web & info | "weather in Bhubaneswar", "search Google for…", "play Arijit Singh on YouTube", "summarize this page: <url>" |
| Files & notes | "find my resume", "open the Downloads folder", "read notes.txt", "note: buy milk", "remind me in 10 minutes to stretch" |
| Memory | "remember my exam is on 12 Dec" (kept in `data/memory.json` across restarts) |
| Anything else | It writes and runs PowerShell commands, and asks you first |

## Setup
1. Get a free API key at <https://aistudio.google.com/apikey>.
2. Double-click `run_edith.bat`. The first run installs everything, then asks for your key.
   The key is saved in `.env`, which git ignores.

## Use
- Type in the box and press Enter, or click **TALK** (or press **Ctrl+Space**) and speak.
- **Esc** stops it talking. **NEW CHAT** clears the conversation (memory is kept).
- Settings are in `.env` (see `.env.example`): your name, model, voice on/off,
  and `EDITH_CONFIRM=auto` if you never want approval pop-ups (not recommended).

## Files
- `edith.py`: HUD window, threading, mic/voice wiring
- `brain.py`: Gemini chat with automatic function calling, plus speech transcription
- `tools.py`: every action E.D.I.T.H. can take (add a function there and list it in `ALL_TOOLS` to teach it a new skill)
- `voice.py`: mic recording with silence detection, and Windows text-to-speech
