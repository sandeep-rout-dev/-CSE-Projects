# E.D.I.T.H. — personal AI assistant for Windows

**Version 3.4.0 "Explorer"** (5 Dec 2026) · see [CHANGELOG.md](CHANGELOG.md)

A voice-controlled desktop assistant with a sci-fi HUD. It routes each request to the
best of eight AI engines, cloud or local, and acts on your PC.

## The app (v2)
`run_edith.bat` opens EDITH (`app.py` + `ui/index.html`, drawn by Windows' WebView2):
- **The AI core** fills the screen: a liquid glowing core, rotating HUD rings, a circular
  voice wave that reacts to you and to her, orbiting particles and a starfield. Teal when
  idle, green while listening, purple while thinking, blue while speaking.
- **Live captions** under the core: what you said, then her answer as she speaks it.
- **Chat on demand**: 💬 or **Ctrl+K** slides the conversation in; it opens by itself when
  she sends a file or code.
- **HUD read-outs**: time, CPU, memory, battery, brain mode, team mode, language.
- **⚙ Settings**: brain, teamwork, language, voice (and interrupting), permissions,
  engines, memory list.
- Works fully offline (no web fonts or libraries). The older Tkinter window: `python edith.py`.

## Memory
- **Facts about you** (`data/memory.json`): she saves lasting facts on her own (college,
  exams, birthday, goals, likes) and you can delete any in ⚙ Settings → Memory.
- **Past conversations** (`data/conversations/`): every exchange is saved. After a restart
  she picks up where you left off, and she can search older chats ("what was that website
  you told me about last week?").

## Files (📎)
Attach files with the 📎 button, by **dragging them onto the window**, or by **pasting** an
image or screenshot (Ctrl+V). Up to 30 MB each.

- **She reads**: images (she actually sees them: photos, screenshots, handwritten notes,
  diagrams), PDF, Word, Excel/CSV, PowerPoint, code and text.
- **She makes**: PDFs, Word documents, Excel spreadsheets, edited images (resize, crop,
  rotate, flip, black & white, brightness/contrast, compress, convert), images → PDF,
  merged PDFs, and PDFs with selected pages.
- New files are saved in **Documents\EDITH Files** and appear in the chat with
  **Open** and **Show in folder** buttons. Originals are never changed.
- Image *generation* needs a Gemini key with billing enabled (the free tier has no image quota).

## Languages
Talk or type in any of 22 languages. EDITH understands you, replies in the same language,
and speaks it with a **native female voice**:

| | | | |
|---|---|---|---|
| English (your voice) | हिन्दी Hindi (Swara) | বাংলা Bengali | தமிழ் Tamil |
| తెలుగు Telugu | मराठी Marathi | ગુજરાતી Gujarati | ಕನ್ನಡ Kannada |
| മലയാളം Malayalam | اردو Urdu | Español | Français |
| Deutsch | Italiano | Português | Русский |
| العربية Arabic | 日本語 | 한국어 | 中文 |

- Odia (ଓଡ଼ିଆ) and Punjabi (ਪੰਜਾਬੀ) are understood and answered in text: no voice exists for them yet.
- Hinglish works: she replies in natural Hindi and keeps English words like app names.
- Hindi voice controls: "बस", "रुको", "बंद करो", "अलविदा" end the conversation; "हाँ" / "नहीं" answer approvals.
- ⚙ Settings → Language: **Auto** (reply in the language you speak) or always one language.

## Live conversation (fast)
Spoken conversations use **Gemini Live**: your speech streams to Gemini while you talk and her
voice streams back as it's generated, instead of record → upload → transcribe → answer →
synthesise → play.

| | Classic pipeline | **Live** |
|---|---|---|
| She reacts ("Mm-hm.", "One sec.") | — | **~0.5 s after you stop** |
| Full answer starts | ~6 s after you stop | **~3 s** (Google needs ~2.5 s to understand speech) |
| Tool questions (battery, weather, open app) | ~8-12 s | **~3-4 s** |
| Interrupting her | needs a gap | **talk over her any time** (she stops in ~0.25 s) |
| Voice | Emma (English) + native voice per language | one voice for every language, incl. Hindi |

How it stays fast:
- **EDITH decides when you've finished** (0.54 s of quiet, `EDITH_END_SILENCE` × 0.6) and tells
  Google "your turn" at once, instead of waiting for Google's own, slower silence detector. Only
  your speech is sent: no room noise, never her own voice (streaming it all made Google fall
  seconds behind).
- **Instant reaction**: the moment you stop she says a quick "Mm-hm." / "One sec." in her own
  voice (recorded once into `data/acks`; Hindi ones when you speak Hindi) while the answer is
  on its way. ⚙ Settings → Voice → *Instant reaction* to turn it off (`EDITH_QUICK_ACK`).
- **She talks faster** with the same voice and pitch: Normal / **Fast (1.25×, default)** /
  Faster (1.4×) in ⚙ Settings → Voice (`EDITH_SPEECH_SPEED`).
- The voice model's "thinking" step is off (it delayed her by ~1 s); `EDITH_LIVE_THINKING=on`
  brings it back.

- Her own voice coming out of the speakers can't interrupt her: while she talks, only clearly
  louder, sustained speech (you) counts.
- If Google drops the connection she reconnects and keeps the conversation (session resumption).
  If a session ever freezes (no sign of an answer 12 s after you stop), she reconnects and sends
  your words again by herself.
- Typed messages during a live conversation go into the same session.
- If Live isn't available (offline, quota), she switches to the classic pipeline by herself.
- ⚙ Settings → Voice: **Live · instant** or **Classic · Emma**, and the Live voice (▶ preview).
- In Live mode, approvals for destructive actions use the on-screen Allow / Don't allow buttons.

## The internet
- **Quick facts and news** (prices, scores, "what happened today"): in voice conversations she
  uses Google Search built into the Live model; answers start in ~2-3 s.
- **Research** ("look into…", "compare…", "find out everything about…"): `research_web`
  searches, reads several pages in parallel, follows up, and answers with sources (~10-25 s).
  She says the gist out loud; the full write-up with links appears in the chat. Depth:
  quick / normal / deep. If your Gemini key has Google Search quota it is used directly;
  otherwise EDITH searches and reads the pages herself and Gemini only writes the summary.
- **Free browsing**: `browse_page` opens any page and returns its text plus its links, so she
  can keep clicking through a site (articles, docs, next pages, download pages).
- `show_search_results` / `open_website` open things in your own browser for you to see.

## Computer vision (camera, faces, objects)
Say "what do you see?", "what am I holding?", "detect the objects on my desk", "how many faces
are in this photo?" or "open the live camera".
- `camera_look`: one webcam photo + Gemini's answer. The camera is only on while she looks.
- `detect_objects`: labelled boxes on a copy of a photo or the camera view.
- `detect_faces`: face boxes and a count. Offline with OpenCV's YuNet model
  (`data/models/face_detection_yunet_2023mar.onnx`, 227 KB, from
  https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet), otherwise via
  Gemini. It never identifies who someone is.
- `live_camera`: a live window with face boxes and landmarks (needs the YuNet model); Esc closes.
Results are saved in Documents\EDITH Files\Vision and shown in the chat.

## Full power: no confirmations, admin without prompts
- ⚙ Settings → Permissions → **No limits**: she doesn't ask before deleting, changing,
  installing or running commands. Deleted files still go to the Recycle Bin and changed files
  are backed up (`restore_backup`), so mistakes can be undone. Only shutdown/restart, wiping
  drives and disabling security still need your OK (a misheard request once shut the PC down).
- Admin commands without a UAC prompt each time: run `.venv\Scripts\python make_admin_task.py`
  once and click **Yes** on the Windows prompt. It creates the scheduled task "EDITH Admin"
  (highest privileges, only while you're logged in); `run_as_admin` hands commands to it via
  `admin_runner.pyw`. Remove it with `make_admin_task.py remove`. Note: any program running as
  you could use this task too, so only keep it on your own PC.

## Shortcut: Ctrl + Alt + E
Run `.venv\Scripts\python make_shortcut.py` once. It adds an **EDITH** shortcut to the Start
Menu and the desktop, and **Ctrl + Alt + E** from anywhere starts her, or brings her window to
the front if she's already open (`start_edith.pyw`). Another key: `make_shortcut.py "CTRL+ALT+J"`.

## Talking to her (hands-free)
Open E.D.I.T.H. and just talk. She greets you and listens; after each reply she listens
again by herself. No buttons needed.

- She waits until she has finished speaking before listening, so she never hears herself.
- Silence is never sent anywhere. Only real speech is transcribed.
- **To stop:** say "stop", "goodbye", "go to sleep" or "that's all", or press **Ctrl+Space**.
  Press Ctrl+Space again to start talking.
- **To interrupt her**: just start talking while she speaks and she stops to listen
  (or press **Esc**). Turn it off in ⚙ Settings → Voice if she ever cuts herself off.
- After 10 minutes with nobody speaking she goes quiet (`EDITH_IDLE_MINUTES`).
- Fast turns (classic mode): your voice goes straight to Gemini, which writes down what you said
  and answers in one call (about 2.5× faster than transcribing first, and half the quota). She
  answers 0.9 s after you stop talking (`EDITH_END_SILENCE`). Steady noise (fans, static, hum) is
  ignored, so it can't be mistaken for a command.
- You can still type at any time; she goes back to listening afterwards.

## Architecture

```
YOU ── voice / text ──> EDITH INTERFACE (app.py + ui/)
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

### Permissions (⚙ Settings → Permissions)
- **Full access** (default): EDITH runs commands, installs software, edits and organises files,
  controls apps, windows, clipboard and brightness without asking. She only pauses for
  truly destructive actions (wiping drives, deleting whole folders, shutdown, registry
  deletes, disabling antivirus/firewall, running downloaded scripts). In a voice
  conversation you can just say "yes" or "no".
- **Ask first**: she also confirms commands, closing apps and file changes.
- Safety nets: every changed file is backed up to `data/backups` ("undo my last change to X"
  restores it), deletions go to the Recycle Bin, and every action is logged in
  `data/actions_log.txt`.
- Admin commands (`run_as_admin`) still show Windows' own UAC prompt; no app can skip it.

## Setup
1. Double-click `run_edith.bat`. The first run installs everything and asks for a Gemini key
   (free at <https://aistudio.google.com/apikey>).
2. Optional extra engines: add their free keys to `.env` (see `.env.example` for links).
3. Offline brain: install [Ollama](https://ollama.com) and run `ollama pull qwen3:8b`
   (and `ollama pull deepseek-r1:8b` for offline reasoning).

## Files
- `app.py` + `ui/index.html`: the modern app window and its Python bridge
- `edith.py`: classic Tkinter window (fallback)
- `commands.py`: instant command engine (common commands with no AI call)
- `analyser.py`: command analyser (intent rules and engine preferences)
- `brain.py`: engine registry, router, race / council / experts, persona, conversation memory
- `providers.py`: engines. Each runs the streaming agent loop (think → call tools → read
  results → repeat). Gemini via google-genai; everything else via the OpenAI-compatible API
- `live.py`: Gemini Live real-time voice engine (EDITH's own turn detection, instant reactions,
  interruptions, sped-up voice, reconnects and stall recovery)
- `web.py`: internet research (search → read pages → summarise with sources) and free browsing
- `timestretch.py`: speeds her voice up without changing its pitch (streaming WSOLA)
- `memory.py`: saved conversations and search across them
- `files.py`: file connector (read images/Office/PDF, create PDF/Word/Excel, edit images)
- `tools.py`: the action engine (add a function and list it in `ALL_TOOLS` to teach her a skill)
- `automation.py`: scheduled and repeating tasks
- `voice.py`: mic recording, offline speech recognition, text-to-speech
