# Changelog

All notable changes to E.D.I.T.H. Versions follow [Semantic Versioning](https://semver.org):
MAJOR for big redesigns, MINOR for new features, PATCH for fixes.

## [3.4.0] - 2026-12-06
### Added
- **Computer vision** (`vision.py`, OpenCV + Gemini):
  - `camera_look`: look through the webcam and answer ("what am I holding?").
  - `detect_objects`: label things in a photo or the camera view, boxes drawn on a copy.
  - `detect_faces`: count faces with boxes (offline YuNet model if present, else Gemini);
    detection only, never identifies people.
  - `live_camera`: live camera window with face boxes and landmarks (Esc closes).
  Pictures are saved in Documents\EDITH Files\Vision and shown in the chat.
- Log why a voice session stops or errors (data/live_log.txt).

### Fixed
- No limits mode let a misheard request shut the laptop down. Shutdown/restart, wiping or
  formatting drives and disabling security now always need your OK; she is also told never
  to shut down unless clearly asked.

## [3.3.0] - 2026-12-05
### Added
- **No limits** permission mode (Settings → Permissions): she never asks before deleting,
  changing, installing or running commands. Recycle Bin and backups still make it undoable.
- Admin commands without a UAC prompt each time: `make_admin_task.py` creates the
  "EDITH Admin" scheduled task (highest privileges); `run_as_admin` runs commands through it
  (`admin_runner.pyw`), falling back to the normal UAC prompt when it isn't set up.

### Fixed
- `run_as_admin` crashed when given a time limit; app installers that refuse admin rights
  (e.g. winget Spotify) now go through the normal command tool. On "Access is denied" she
  retries with admin rights.

## [3.2.0] - 2026-12-05
### Added
- Global shortcut **Ctrl + Alt + E**: starts EDITH, or brings her window to the front if she's
  already open (`start_edith.pyw`). `make_shortcut.py` creates the Start Menu and desktop
  shortcuts with a new icon (`ui/edith.ico`); pass another key combination to change it.

## [3.1.4] - 2026-12-05
### Fixed
- She cut her own answers off after a few words: her voice coming back through the mic was
  taken for you talking over her. Interrupting now needs a real voice clearly louder than
  her measured echo (compared with what she is playing at that moment).
- She must use the exact numbers you say and read the result out loud after calculations.

## [3.1.3] - 2026-12-05
### Fixed
- She kept answering when the room was quiet: fans, taps, typing, breathing and her own echo
  started turns that Google heard as "<noise>" or random foreign words. A sound now starts a
  turn only once it is clearly a voice (pitched, ~0.1 s, rising and falling like syllables);
  her echo is ignored for 0.7 s after she stops; and if Google still hears only noise or a
  short phrase in a script you don't use, the reply (and any action) is dropped.

## [3.1.2] - 2026-12-05
### Fixed
- Her voice broke up when Google streamed audio unevenly or slower than she speaks. Playback
  now starts with a 0.3 s cushion and re-buffers instead of stuttering, the 1.25x speed-up
  eases back to normal while audio is arriving slowly, and the speed-up no longer fades out
  mid-word during short delivery hiccups.

## [3.1.1] - 2026-12-05
### Fixed
- The caption area (status, "You said", her reply, suggestions) overlapped the typing bar on
  laptop-height windows. It is now anchored above the bar, grows upward and moves up when
  files are attached; short windows get a smaller, two-line caption.

## [3.1.0] "Explorer" - 2026-12-05
### Added
- **Internet access**: Google Search built into live voice conversations for news, prices
  and quick facts.
- **Web research** (`research_web`): searches, reads several pages in parallel, follows up and
  answers with sources. Quick / normal / deep. The full write-up appears in the chat.
- **Free browsing** (`browse_page`): opens any page and returns its text and links, so EDITH
  can keep clicking through a site.
- **Direct PC settings**: `set_wallpaper` (a file, a picture on the PC, or a free photo
  downloaded from Wikimedia Commons) and `set_theme` (dark / light mode).
- Version number shown in Settings.

### Fixed
- PowerShell commands with quotes, `$variables` or a `powershell -Command "..."` wrapper failed
  ("Incomplete string token"), so EDITH opened Settings instead of making changes. Commands
  now run from a script file.
- Live stall recovery no longer cancels an answer that is merely slow.

### Changed
- `google_search` tool renamed to `show_search_results` (it clashed with Google's built-in search).

## [3.0.0] - 2026-12-05
### Added
- Real-time voice with Gemini Live: EDITH detects your turns herself, reacts instantly
  ("Mm-hm"), answers in ~3 s, speaks faster (1.25x) and can be interrupted.
- New desktop app (pywebview): animated core, live captions, hidden chat panel, settings drawer.
- Memory of every conversation, file connector (PDF, Word, Excel, images), full computer-access
  tools with backups, Hindi and 20+ languages.

## [2.0.0]
### Added
- Hybrid multi-engine brain (Gemini, Groq, OpenRouter, Qwen, NVIDIA, Ollama, LM Studio),
  instant command engine, automations, hands-free conversation.

## [1.0.0]
### Added
- First version: voice assistant with a HUD window, powered by Gemini.
