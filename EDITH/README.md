# E.D.I.T.H. — personal AI assistant for Windows

A voice-controlled desktop assistant with a sci-fi HUD. It routes each request to the
best of eight AI engines, cloud or local, and acts on your PC.

## Talking to her (hands-free)
Open E.D.I.T.H. and just talk. She greets you and listens; after each reply she listens
again by herself. No buttons needed.

- She waits until she has finished speaking before listening, so she never hears herself.
- Silence is never sent anywhere. Only real speech is transcribed.
- **To stop:** say "stop", "goodbye", "go to sleep" or "that's all", or press **Ctrl+Space**.
  Press Ctrl+Space again to start talking.
- **To interrupt her** while she's speaking: press **Esc**.
- After 10 minutes with nobody speaking she goes quiet (`EDITH_IDLE_MINUTES`).
- You can still type at any time; she goes back to listening afterwards.

## Architecture

```
YOU ── voice / text ──> EDITH INTERFACE (edith.py, HUD)
                              |
                      SPEECH RECOGNITION        Gemini online · Windows offline recogniser
                              |
                       COMMAND ANALYSER         analyser.py: quick / coding / reasoning / general
                              |
                      INTELLIGENT ROUTER        brain.py
                 +------------+------------+
             INTERNET ON              INTERNET OFF
              CLOUD AI                  LOCAL AI
   Gemini · Qwen · Groq ·        Ollama Qwen · Ollama DeepSeek ·
   OpenRouter · NVIDIA            LM Studio
                 +------------+------------+
                              |
                        ACTION ENGINE           tools.py (38 tools)
        Browser control · Computer control · Files · Memory · Automation
                              |
                       EDITH RESPONSE ──> VOICE OUTPUT (voice.py)
```

### Which engine handles what (auto mode)
| Request type | Example | Cloud order | Offline order |
|---|---|---|---|
| quick | "open chrome", "volume 30" | Groq → Gemini → NVIDIA → OpenRouter → Qwen | Ollama Qwen → LM Studio → DeepSeek |
| coding | "fix the bug in calc.py" | Qwen → Gemini → OpenRouter → NVIDIA → Groq | Ollama Qwen → LM Studio → DeepSeek |
| reasoning | "why…", "compare…", "plan…" | Gemini → Qwen → NVIDIA → OpenRouter → Groq | DeepSeek → Ollama Qwen → LM Studio |
| general | chat, facts, web | Gemini → Groq → Qwen → OpenRouter → NVIDIA | Ollama Qwen → LM Studio → DeepSeek |

Engines that aren't set up are skipped. With the internet on, local engines are the last
backup. If an engine fails mid-task, the next one carries on with the same conversation.
Gemini also rotates through its own models, since each has a separate free daily quota.

The **🧠 BRAIN** button cycles AUTO → CLOUD → LOCAL → single engines. The lights show
which engines are reachable right now.

## Speed
| Layer | What it does | Typical time |
|---|---|---|
| ⚡ Instant command engine (`commands.py`) | "open chrome", "volume 40", "mute", "next song", "screenshot", "lock my pc", "what time is it", "battery", "weather in X", "play X on youtube"… handled on the PC with no AI | 0–2 s |
| Race | Two cloud engines start together; the first to answer wins and the other is cancelled before it can act | ~1.5 s to first words |
| Low thinking | Quick and general requests ask Gemini to think less | |
| Background checks | Engine availability is checked in the background, never while you wait | |
| Quota memory | Gemini models that ran out of free quota are skipped until they reset, even after a restart | |
| Warm local brain | When the internet drops, Ollama is pre-loaded so the first offline answer is quick | 20–35 s on CPU |

Each reply shows ⏱ time and which engine answered.

## Teamwork (🤝 TEAM button)
- **SMART** (default): engines race on quick/general requests; deep questions
  ("compare…", "in detail", "plan…") go to a **council**, where up to three engines draft
  answers in parallel and the lead engine combines the best of them.
- **MAX**: council on every reasoning and coding request. Strongest answers, uses more quota.
- **OFF**: one engine at a time. Saves quota.
- **Experts**: while working, any engine can call `ask_expert` for a second opinion
  (coder, reasoner, fast). Offline, Qwen leads and consults DeepSeek for hard reasoning.

Teamwork needs at least two cloud engines. With only Gemini, add a free Groq or
OpenRouter key to switch it on (Groq is also the fastest engine for quick requests).

## Modules
| Module | What it does |
|---|---|
| Brain | 8 engines, intent-based routing, automatic failover |
| Voice | Push-to-talk (Ctrl+Space), Gemini or offline Windows speech recognition, spoken replies |
| Memory | "remember…" facts kept across restarts, notes, last 20 exchanges of conversation |
| Vision | "what's on my screen?" (screenshot understood by Gemini) |
| Computer control | Open/close apps, volume, media keys, lock, type text, hotkeys, mouse clicks, scroll |
| Browser | Open sites, Google/YouTube, web search with results, read pages, tab control via hotkeys |
| Coding | Browse folders, read/edit/write files, search code, run PowerShell |
| Automation | "every day at 9 tell me the weather", "every 30 minutes remind me to drink water" |

Risky actions (running commands, closing apps, writing/deleting files, Alt+F4) ask you first.

## Setup
1. Double-click `run_edith.bat`. The first run installs everything and asks for a Gemini key
   (free at <https://aistudio.google.com/apikey>).
2. Optional extra engines: add their free keys to `.env` (see `.env.example` for links).
3. Offline brain: install [Ollama](https://ollama.com) and run `ollama pull qwen3:8b`
   (and `ollama pull deepseek-r1:8b` for offline reasoning).

## Files
- `edith.py`: HUD window, threading, voice wiring, scheduler start-up
- `commands.py`: instant command engine (common commands with no AI call)
- `analyser.py`: command analyser (intent rules and engine preferences)
- `brain.py`: engine registry, router, race / council / experts, persona, conversation memory
- `providers.py`: engines. Each runs the streaming agent loop (think → call tools → read
  results → repeat). Gemini via google-genai; everything else via the OpenAI-compatible API
- `tools.py`: the action engine (add a function and list it in `ALL_TOOLS` to teach her a skill)
- `automation.py`: scheduled and repeating tasks
- `voice.py`: mic recording, offline speech recognition, text-to-speech
