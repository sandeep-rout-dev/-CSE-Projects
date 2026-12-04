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
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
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
        return p.read_text(encoding="utf-8", errors="ignore")[:8000]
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


ALL_TOOLS = [
    get_system_status, open_app, close_app, list_running_apps, set_volume, toggle_mute,
    media_control, take_screenshot, lock_computer, run_powershell,
    open_website, google_search, play_youtube, get_weather, read_webpage,
    find_files, open_path, read_text_file, write_text_file,
    add_note, read_notes, remember, forget, set_reminder,
]
