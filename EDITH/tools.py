"""Everything E.D.I.T.H. can do on this PC.

Each public function here becomes a tool Gemini can call. The docstring and type
hints are what the model sees, so keep them clear.
"""
import ctypes
import datetime as dt
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

import psutil

import config

MEMORY_FILE = config.DATA_DIR / "memory.json"
NOTES_FILE = config.DATA_DIR / "notes.md"
SHOTS_DIR = config.DATA_DIR / "screenshots"
_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")

# The HUD replaces these hooks so tools can ask the user and show messages.
confirm = lambda message: True          # noqa: E731  (message) -> bool
notify = lambda message: print(message)  # noqa: E731  (message) -> None


def _ask(message: str) -> bool:
    if config.CONFIRM_MODE == "auto":
        return True
    return confirm(message)


# ---------------------------------------------------------------- system ---

def get_system_status() -> dict:
    """Get the current date/time, CPU and RAM usage, disk space and battery level."""
    battery = psutil.sensors_battery()
    disk = shutil.disk_usage(Path.home().anchor)
    return {
        "time": dt.datetime.now().strftime("%A %d %B %Y, %I:%M %p"),
        "cpu_percent": psutil.cpu_percent(interval=0.5),
        "ram_percent": psutil.virtual_memory().percent,
        "disk_free_gb": round(disk.free / 1e9, 1),
        "battery_percent": battery.percent if battery else None,
        "plugged_in": battery.power_plugged if battery else None,
    }


_APP_ALIASES = {
    "chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "browser": "msedge",
    "firefox": "firefox", "notepad": "notepad", "calculator": "calc", "calc": "calc",
    "paint": "mspaint", "file explorer": "explorer", "explorer": "explorer", "files": "explorer",
    "cmd": "cmd", "command prompt": "cmd", "powershell": "powershell", "terminal": "wt",
    "task manager": "taskmgr", "settings": "ms-settings:", "vs code": "code", "vscode": "code",
    "code": "code", "word": "winword", "excel": "excel", "powerpoint": "powerpnt",
    "spotify": "spotify:", "camera": "microsoft.windows.camera:", "snipping tool": "snippingtool",
    "control panel": "control", "whatsapp": "whatsapp:", "store": "ms-windows-store:",
}


def open_app(name: str) -> str:
    """Open an application by its common name, e.g. 'chrome', 'notepad', 'vs code', 'spotify', 'settings'."""
    target = _APP_ALIASES.get(name.lower().strip(), name)
    try:
        if target.endswith(":"):
            os.startfile(target)
        else:
            subprocess.Popen(f'start "" "{target}"', shell=True)
        return f"Opening {name}."
    except Exception as e:  # noqa: BLE001
        return f"Could not open {name}: {e}"


def close_app(name: str) -> str:
    """Close (kill) a running application by process name, e.g. 'chrome' or 'notepad'."""
    exe = _APP_ALIASES.get(name.lower().strip(), name)
    exe = exe if exe.lower().endswith(".exe") else exe + ".exe"
    if not _ask(f"Close every running {exe}? Unsaved work in it will be lost."):
        return "User cancelled."
    r = subprocess.run(["taskkill", "/IM", exe, "/F"], capture_output=True, text=True)
    return (r.stdout or r.stderr).strip()


def list_running_apps() -> list[str]:
    """List the names of apps that currently have windows open."""
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-Process | Where-Object {$_.MainWindowTitle} | ForEach-Object {$_.ProcessName + ': ' + $_.MainWindowTitle}"],
        capture_output=True, text=True)
    return [l for l in out.stdout.splitlines() if l.strip()][:40]


_VK_VOLUME_MUTE, _VK_VOLUME_DOWN, _VK_VOLUME_UP = 0xAD, 0xAE, 0xAF


def _press(vk: int, times: int = 1) -> None:
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)


def set_volume(percent: int) -> str:
    """Set the system speaker volume to a percentage from 0 to 100."""
    percent = max(0, min(100, int(percent)))
    _press(_VK_VOLUME_DOWN, 50)          # each press is 2%
    _press(_VK_VOLUME_UP, round(percent / 2))
    return f"Volume set to about {percent}%."


def set_volume_step(up: bool = True) -> str:
    """Turn the volume up or down a little (about 10%)."""
    _press(_VK_VOLUME_UP if up else _VK_VOLUME_DOWN, 5)
    return "Volume changed."


def toggle_mute() -> str:
    """Mute or unmute the system sound."""
    _press(_VK_VOLUME_MUTE)
    return "Toggled mute."


def media_control(action: str) -> str:
    """Control music/video playback. action is one of: 'play_pause', 'next', 'previous'."""
    vk = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1}.get(action)
    if vk is None:
        return "Unknown action."
    _press(vk)
    return f"Media {action}."


def take_screenshot() -> str:
    """Take a screenshot of the whole screen and save it. Returns the file path."""
    from PIL import ImageGrab
    SHOTS_DIR.mkdir(exist_ok=True)
    path = SHOTS_DIR / f"shot_{dt.datetime.now():%Y%m%d_%H%M%S}.png"
    ImageGrab.grab(all_screens=True).save(path)
    return str(path)


def lock_computer() -> str:
    """Lock the Windows session (the user must sign in again)."""
    ctypes.windll.user32.LockWorkStation()
    return "Locked."


def run_powershell(command: str) -> str:
    """Run a PowerShell command on this computer and return its output.
    Use this for anything no other tool covers. The user is asked before it runs."""
    if not _ask(f"Run this PowerShell command?\n\n{command}"):
        return "User cancelled."
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", command],
                           capture_output=True, text=True, timeout=120)
        out = (r.stdout + ("\n" + r.stderr if r.stderr else "")).strip()
        return out[:6000] or "(done, no output)"
    except subprocess.TimeoutExpired:
        return "Command timed out after 120 seconds."


# ------------------------------------------------------------------- web ---

def open_website(url: str) -> str:
    """Open a website in the default browser."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    webbrowser.open(url)
    return f"Opened {url}."


def google_search(query: str) -> str:
    """Open a Google search for the query in the browser."""
    webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote_plus(query))
    return f"Searching Google for {query}."


def play_youtube(query: str) -> str:
    """Search YouTube for a song or video and open the results in the browser."""
    webbrowser.open("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query))
    return f"Opening YouTube results for {query}."


def get_weather(city: str) -> str:
    """Get the current weather and a short forecast for a city."""
    url = f"https://wttr.in/{urllib.parse.quote(city)}?format=j1"
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            data = json.load(r)
        cur = data["current_condition"][0]
        today = data["weather"][0]
        return (f"{city}: {cur['weatherDesc'][0]['value']}, {cur['temp_C']}°C "
                f"(feels {cur['FeelsLikeC']}°C), humidity {cur['humidity']}%. "
                f"Today min {today['mintempC']}°C, max {today['maxtempC']}°C.")
    except Exception as e:  # noqa: BLE001
        return f"Weather lookup failed: {e}"


def read_webpage(url: str) -> str:
    """Download a web page and return its visible text (first ~6000 characters)."""
    import html
    import re
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _BROWSER_UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read().decode("utf-8", "ignore")
        raw = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", raw)
        text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        return re.sub(r"\s+", " ", text).strip()[:6000]
    except Exception as e:  # noqa: BLE001
        return f"Could not read page: {e}"


# ---------------------------------------------------------- files & notes ---

def find_files(name: str, folder: str = "") -> list[str]:
    """Find files or folders whose name contains `name`. Searches the user's home folder
    (Desktop, Documents, Downloads, OneDrive...) unless a folder path is given. Returns up to 25 paths."""
    root = Path(folder).expanduser() if folder else Path.home()
    skip = {"AppData", ".git", "node_modules", ".venv", "__pycache__", "anaconda3", ".vscode"}
    hits, needle, start = [], name.lower(), time.time()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".")]
        for n in dirnames + filenames:
            if needle in n.lower():
                hits.append(os.path.join(dirpath, n))
                if len(hits) >= 25:
                    return hits
        if time.time() - start > 20:
            hits.append("(search stopped after 20 seconds)")
            break
    return hits


def open_path(path: str) -> str:
    """Open a file or folder with its default program."""
    p = Path(path).expanduser()
    if not p.exists():
        return f"Not found: {p}"
    os.startfile(p)
    return f"Opened {p}."


def read_text_file(path: str) -> str:
    """Read a text file (code, notes, csv...) and return its contents (first ~8000 characters)."""
    p = Path(path).expanduser()
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")
        return text[:20000] + ("\n…(file truncated)" if len(text) > 20000 else "")
    except Exception as e:  # noqa: BLE001
        return f"Could not read {p}: {e}"


def write_text_file(path: str, content: str) -> str:
    """Create or overwrite a text file with the given content."""
    p = Path(path).expanduser()
    verb = "Overwrite" if p.exists() else "Create"
    if not _ask(f"{verb} this file?\n\n{p}"):
        return "User cancelled."
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Saved {p}."


def add_note(text: str) -> str:
    """Save a note to the user's notes list."""
    with NOTES_FILE.open("a", encoding="utf-8") as f:
        f.write(f"- [{dt.datetime.now():%Y-%m-%d %H:%M}] {text}\n")
    return "Note saved."


def read_notes() -> str:
    """Read all of the user's saved notes."""
    return NOTES_FILE.read_text(encoding="utf-8") if NOTES_FILE.exists() else "No notes yet."


def load_memory() -> list[str]:
    try:
        return json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


def remember(fact: str) -> str:
    """Permanently remember a fact about the user (name, preferences, people, plans)."""
    facts = load_memory()
    if fact not in facts:
        facts.append(fact)
        MEMORY_FILE.write_text(json.dumps(facts, indent=2), encoding="utf-8")
    return "I'll remember that."


def forget(fact_contains: str) -> str:
    """Forget remembered facts that contain the given text."""
    facts = load_memory()
    kept = [f for f in facts if fact_contains.lower() not in f.lower()]
    MEMORY_FILE.write_text(json.dumps(kept, indent=2), encoding="utf-8")
    return f"Forgot {len(facts) - len(kept)} item(s)."


def set_reminder(minutes: float, message: str) -> str:
    """Remind the user about something after a number of minutes (works while E.D.I.T.H. is running)."""
    t = threading.Timer(float(minutes) * 60, lambda: notify(f"Reminder: {message}"))
    t.daemon = True
    t.start()
    at = dt.datetime.now() + dt.timedelta(minutes=float(minutes))
    return f"Reminder set for {at:%I:%M %p}."


# ------------------------------------------------------ agent / coding ---

def list_directory(path: str = "") -> list[str]:
    """List the files and folders inside a folder (default: the home folder).
    Folders end with '/'. Shows file sizes. Use this to explore before guessing paths."""
    p = Path(path).expanduser() if path else Path.home()
    try:
        out = []
        for child in sorted(p.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower()))[:200]:
            if child.is_dir():
                out.append(child.name + "/")
            else:
                out.append(f"{child.name}  ({child.stat().st_size:,} bytes)")
        return out or ["(empty folder)"]
    except Exception as e:  # noqa: BLE001
        return [f"Could not list {p}: {e}"]


def edit_file(path: str, old_text: str, new_text: str) -> str:
    """Edit a text/code file by replacing an exact snippet `old_text` with `new_text`.
    old_text must appear exactly once in the file: read the file first and copy it exactly."""
    p = Path(path).expanduser()
    try:
        content = p.read_text(encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        return f"Could not read {p}: {e}"
    count = content.count(old_text)
    if count != 1:
        return f"old_text found {count} times in {p}; it must match exactly once. Read the file and retry."
    p.write_text(content.replace(old_text, new_text, 1), encoding="utf-8")
    return f"Edited {p}."


def search_in_files(text: str, folder: str, file_pattern: str = "*") -> list[str]:
    """Search for text inside files in a folder (recursively), like grep.
    file_pattern filters names, e.g. '*.py'. Returns 'path:line: content' matches (max 60)."""
    root = Path(folder).expanduser()
    skip = {".git", "node_modules", ".venv", "__pycache__", "venv"}
    hits, needle = [], text.lower()
    for f in root.rglob(file_pattern):
        if any(s in f.parts for s in skip) or not f.is_file() or f.stat().st_size > 2_000_000:
            continue
        try:
            for i, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if needle in line.lower():
                    hits.append(f"{f}:{i}: {line.strip()[:200]}")
                    if len(hits) >= 60:
                        return hits
        except Exception:  # noqa: BLE001
            continue
    return hits or ["No matches."]


def web_search(query: str) -> list[dict]:
    """Search the web and return the top results (title, url, snippet) for you to read.
    Follow up with read_webpage on the best result for details."""
    import html
    import re
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(query)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _BROWSER_UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            page = r.read().decode("utf-8", "ignore")
    except Exception as e:  # noqa: BLE001
        return [{"error": f"Search failed: {e}"}]
    clean = lambda s: re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()  # noqa: E731
    results = []
    for block in page.split('class="result__a"')[1:9]:
        href = re.search(r'href="([^"]+)"', block)
        title = re.search(r">(.*?)</a>", block, re.S)
        snippet = re.search(r'class="result__snippet"[^>]*>(.*?)</(?:a|div|td)>', block, re.S)
        link = html.unescape(href.group(1)) if href else ""
        m = re.search(r"uddg=([^&]+)", link)
        link = urllib.parse.unquote(m.group(1)) if m else link
        if "duckduckgo.com/y.js" in link:      # skip ads
            continue
        results.append({"title": clean(title.group(1)) if title else "",
                        "url": link,
                        "snippet": clean(snippet.group(1)) if snippet else ""})
    return results or [{"error": "No results found."}]


vision = None  # set by the app: (png_bytes, question) -> str


def look_at_screen(question: str = "Describe what is on the screen.") -> str:
    """Take a screenshot and look at it to answer a question about what is on the user's
    screen (an error message, a webpage, code, an app...)."""
    import io
    from PIL import ImageGrab
    img = ImageGrab.grab()
    img.thumbnail((1600, 1600))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    if vision is None:
        return "Vision is not available."
    return vision(buf.getvalue(), question)


def delete_path(path: str) -> str:
    """Delete a file or an empty folder (sends it to the Recycle Bin when possible). Asks the user first."""
    p = Path(path).expanduser()
    if not p.exists():
        return f"Not found: {p}"
    if not _ask(f"Delete this?\n\n{p}"):
        return "User cancelled."
    safe = str(p).replace("'", "''")
    ps = ("Add-Type -AssemblyName Microsoft.VisualBasic; "
          f"[Microsoft.VisualBasic.FileIO.FileSystem]::{'DeleteDirectory' if p.is_dir() else 'DeleteFile'}"
          f"('{safe}', 'OnlyErrorDialogs', 'SendToRecycleBin')")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
    return r.stderr.strip() or f"Moved {p} to the Recycle Bin."


# ------------------------------------------------------ computer control ---

def type_text(text: str) -> str:
    """Type text with the keyboard into whatever window/field is focused right now."""
    import pyautogui
    pyautogui.write(text, interval=0.01) if text.isascii() else _paste(text)
    return "Typed."


def _paste(text: str) -> None:
    import pyautogui
    subprocess.run(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"],
                   input=text, text=True)
    pyautogui.hotkey("ctrl", "v")


def press_keys(keys: str) -> str:
    """Press a key or shortcut, e.g. 'enter', 'ctrl+c', 'alt+tab', 'ctrl+shift+t', 'win+d', 'f5'.
    Useful for browser control too: 'ctrl+t' new tab, 'ctrl+w' close tab, 'ctrl+l' address bar,
    'alt+left' back, 'ctrl+tab' next tab."""
    import pyautogui
    parts = [k.strip().lower() for k in keys.replace(" ", "").split("+") if k.strip()]
    parts = ["winleft" if k in ("win", "windows") else k for k in parts]
    risky = {("alt", "f4"), ("ctrl", "alt", "delete"), ("ctrl", "w")}
    if tuple(parts) in risky and not _ask(f"Press {keys}? It may close something."):
        return "User cancelled."
    pyautogui.hotkey(*parts)
    return f"Pressed {keys}."


def mouse_click(x: int, y: int, button: str = "left", double: bool = False) -> str:
    """Click the mouse at screen coordinates (x, y). Use look_at_screen first to find what
    to click. button: 'left' or 'right'."""
    import pyautogui
    pyautogui.click(x=int(x), y=int(y), button=button, clicks=2 if double else 1)
    return f"Clicked {button} at ({x}, {y})."


def scroll_screen(amount: int) -> str:
    """Scroll the window under the mouse. Positive = up, negative = down (e.g. -5)."""
    import pyautogui
    pyautogui.scroll(int(amount) * 100)
    return "Scrolled."


def get_screen_size() -> dict:
    """Get the screen resolution and current mouse position."""
    import pyautogui
    w, h = pyautogui.size()
    x, y = pyautogui.position()
    return {"width": w, "height": h, "mouse_x": x, "mouse_y": y}


# ------------------------------------------------------------- automation ---

def schedule_task(instruction: str, schedule_type: str, value: str) -> str:
    """Schedule something for E.D.I.T.H. to do later or repeatedly. `instruction` is what
    to do, written as a request (e.g. 'tell me the weather in Bhubaneswar').
    schedule_type and value:
      'once'     -> value 'YYYY-MM-DD HH:MM' (24h)
      'daily'    -> value 'HH:MM' (24h), runs every day
      'interval' -> value number of minutes, e.g. '30'
    Runs while E.D.I.T.H. is open."""
    import automation
    sched = {"once": {"type": "once", "at": value}, "daily": {"type": "daily", "time": value},
             "interval": {"type": "interval", "minutes": value}}.get(schedule_type)
    if sched is None:
        return "schedule_type must be once, daily or interval."
    try:
        t = automation.add(instruction, sched)
    except Exception as e:  # noqa: BLE001
        return f"Could not schedule: {e}"
    return f"Scheduled (id {t['id']}). First run: {t['next_run']}."


def list_automations() -> list[dict]:
    """List all scheduled/repeating tasks with their ids and next run time."""
    import automation
    return automation.all_tasks() or [{"info": "No automations."}]


def cancel_automation(task_id: str) -> str:
    """Cancel a scheduled task by its id."""
    import automation
    return "Cancelled." if automation.remove(task_id) else "No task with that id."


expert = None  # set by the brain: (question, kind) -> str


def ask_expert(question: str, expert_type: str = "any") -> str:
    """Ask another AI engine on the team for a second opinion. expert_type: 'coder'
    (code problems), 'reasoner' (logic, maths, decisions), 'fast' (quick facts) or 'any'.
    Include all the context the expert needs in the question; it can't see this chat or the
    computer, so treat its answer as an opinion and verify facts with your own tools."""
    if expert is None:
        return "No experts available."
    return expert(question, expert_type)


ALL_TOOLS = [
    ask_expert,
    type_text, press_keys, mouse_click, scroll_screen, get_screen_size,
    schedule_task, list_automations, cancel_automation,
    list_directory, read_text_file, edit_file, write_text_file, search_in_files, delete_path,
    web_search, look_at_screen,
    get_system_status, open_app, close_app, list_running_apps, set_volume, toggle_mute,
    media_control, take_screenshot, lock_computer, run_powershell,
    open_website, google_search, play_youtube, get_weather, read_webpage,
    find_files, open_path,
    add_note, read_notes, remember, forget, set_reminder,
]
