"""Everything E.D.I.T.H. can do on this PC.

Each public function here becomes a tool Gemini can call. The docstring and type
hints are what the model sees, so keep them clear.
"""
import ctypes
import datetime as dt
import json
import os
import re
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


def _ask(message: str, danger: bool = False) -> bool:
    """Permission check. "full": only dangerous actions ask. "auto" (No limits): nothing asks
    except the few things that can't be undone at all (shutdown/restart, wiping or formatting
    drives, disabling security) - a misheard "turn on the laptop" once shut the PC down."""
    mode = config.CONFIRM_MODE
    if not danger and mode in ("auto", "full"):
        return True
    return confirm(message)


# Commands that can't be undone or that weaken the PC's security. These still ask in
# full-access mode, because a misheard voice command must not be able to do them.
import re as _re
_DANGEROUS = _re.compile(
    r"format-volume|\bformat\s+[a-z]:|diskpart|clear-disk|initialize-disk|remove-partition|"
    r"\bcipher\s+/w|stop-computer|restart-computer|\bshutdown\b|bcdedit|"
    r"reg(\.exe)?\s+delete|remove-item(property)?\s+[^|;]*hk(lm|cu|cr|u|cc)[:\\]|"
    r"set-mppreference[^|;]*-disable|netsh\s+advfirewall[^|;]*\boff\b|set-netfirewallprofile[^|;]*false|"
    r"set-executionpolicy\s+(unrestricted|bypass)|uninstall-package|winget\s+uninstall|"
    r"(iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget)[^|;]*\|\s*(iex|invoke-expression)|"
    r"\b(rd|rmdir)\s+/s|\bdel\s+[^|;]*/s|remove-item[^|;]*-recurse|takeown|icacls[^|;]*everyone|"
    r"stop-process[^|;]*\b(csrss|winlogon|lsass|services|smss|wininit|svchost)\b",
    _re.I)


def is_dangerous(command: str) -> bool:
    return bool(_DANGEROUS.search(command))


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


def run_powershell(command: str, timeout_seconds: int = 120) -> str:
    """Run a PowerShell command on this computer and return its output. Use this for
    anything no other tool covers: installing software (winget install --id X -e
    --accept-package-agreements --accept-source-agreements), processes, network, settings,
    git, python scripts, etc. Truly destructive commands ask the user first."""
    import tempfile
    import uuid
    command = _unwrap_powershell(command)
    danger = is_dangerous(command)
    if not _ask(f"Run this command? It can't easily be undone.\n\n{command}" if danger
                else f"Run this PowerShell command?\n\n{command}", danger=danger):
        return "User said no. Don't retry it; tell them what you would have done."
    # Run it from a script file: quotes, $variables and multiple lines arrive exactly as written
    # (passing it on the command line mangled them: "Incomplete string token").
    ps1 = Path(tempfile.gettempdir()) / f"edith_cmd_{uuid.uuid4().hex}.ps1"
    ps1.write_text("$ProgressPreference = 'SilentlyContinue'\n[Console]::OutputEncoding = "
                   "[Text.Encoding]::UTF8\n" + command + "\n", encoding="utf-8-sig")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=max(5, min(int(timeout_seconds), 900)))
        out = (r.stdout + ("\n" + r.stderr if r.stderr else "")).strip()
        return out[:8000] or "(done, no output)"
    except subprocess.TimeoutExpired:
        return f"Command timed out after {timeout_seconds} seconds."
    finally:
        ps1.unlink(missing_ok=True)


def _unwrap_powershell(command: str) -> str:
    """The AI often writes `powershell -Command "..."` around a command that already runs in
    PowerShell; peel that wrapper off so the inner command runs as written."""
    import re
    m = re.match(r'(?is)^\s*(?:powershell|pwsh)(?:\.exe)?(?:\s+-(?:NoProfile|NoLogo|NonInteractive|'
                 r'ExecutionPolicy\s+\w+|WindowStyle\s+\w+))*\s+-(?:Command|c)\s+(.*)$', command)
    if not m:
        return command
    inner = m.group(1).strip()
    if len(inner) >= 2 and inner[0] == inner[-1] == '"':
        inner = inner[1:-1].replace('\\"', '"').replace('`"', '"')
    elif len(inner) >= 2 and inner[0] == inner[-1] == "'":
        inner = inner[1:-1].replace("''", "'")
    elif inner.startswith("&") and inner.endswith("}"):
        pass
    return inner


ADMIN_TASK = "EDITH Admin"
ADMIN_JOBS = config.DATA_DIR / "admin_jobs"


def _is_elevated() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _admin_task_ready() -> bool:
    r = subprocess.run(["schtasks", "/query", "/tn", ADMIN_TASK], capture_output=True, text=True)
    return r.returncode == 0


def run_as_admin(command: str, timeout_seconds: int = 600) -> str:
    """Run a PowerShell command with administrator rights (system settings, services, other
    users' files, Program Files, drivers...). Runs silently through the "EDITH Admin" task
    when it is set up (no prompt); otherwise Windows shows its UAC prompt. Don't use it for
    `winget install` of normal apps (Spotify, Chrome...): those installers refuse to run as
    administrator, so use run_powershell for them."""
    import tempfile
    import uuid
    command = _unwrap_powershell(command)
    danger = is_dangerous(command)
    if danger and not _ask(f"Run this as ADMINISTRATOR? It can't easily be undone.\n\n{command}", danger=True):
        return "User said no."
    if _is_elevated():                                   # EDITH itself already has admin rights
        return run_powershell(command, timeout_seconds)
    if _admin_task_ready():
        return _run_via_admin_task(command, timeout_seconds)
    tag = uuid.uuid4().hex
    tmp = Path(tempfile.gettempdir())
    out, ps1 = tmp / f"edith_admin_{tag}.txt", tmp / f"edith_admin_{tag}.ps1"
    ps1.write_text(f"& {{\n{command}\n}} *>&1 | Out-File -Encoding utf8 -FilePath '{out}'\n", encoding="utf-8-sig")
    launcher = (f"Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
                f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','\"{ps1}\"'")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", launcher],
                           capture_output=True, text=True, timeout=900)
    finally:
        ps1.unlink(missing_ok=True)
    if not out.exists():
        return "The administrator prompt was declined or failed. " + r.stderr.strip()[:400]
    text = out.read_text(encoding="utf-8-sig", errors="replace").strip()
    out.unlink(missing_ok=True)
    return text[:8000] or "(done as administrator, no output)"


def _run_via_admin_task(command: str, timeout_seconds: int) -> str:
    """Hand the command to the elevated "EDITH Admin" task (admin_runner.pyw) and wait."""
    import uuid
    ADMIN_JOBS.mkdir(parents=True, exist_ok=True)
    job = ADMIN_JOBS / f"{uuid.uuid4().hex}"
    job.with_suffix(".ps1").write_text(command + "\n", encoding="utf-8-sig")
    r = subprocess.run(["schtasks", "/run", "/tn", ADMIN_TASK], capture_output=True, text=True)
    if r.returncode != 0:
        job.with_suffix(".ps1").unlink(missing_ok=True)
        return "The EDITH Admin task couldn't start: " + (r.stderr or r.stdout).strip()[:300]
    done, out = job.with_suffix(".done"), job.with_suffix(".out")
    deadline = time.time() + max(10, min(int(timeout_seconds), 3600))
    while time.time() < deadline and not done.exists():
        time.sleep(0.2)
    if not done.exists():
        return f"Admin command still running after {timeout_seconds} s (it continues in the background)."
    text = out.read_text(encoding="utf-8-sig", errors="replace").strip() if out.exists() else ""
    for f in (out, done):
        f.unlink(missing_ok=True)
    return text[:8000] or "(done as administrator, no output)"


# ------------------------------------------------------------------- web ---

def open_website(url: str) -> str:
    """Open a website in the default browser."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    webbrowser.open(url)
    return f"Opened {url}."


def show_search_results(query: str) -> str:
    """Open a Google search for the query in the user's browser, for them to look at."""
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


BACKUP_DIR = config.DATA_DIR / "backups"


def backup(p: Path) -> str:
    """Copy a file into data/backups before EDITH changes it. Returns the backup path."""
    if not p.is_file():
        return ""
    BACKUP_DIR.mkdir(exist_ok=True)
    dest = BACKUP_DIR / f"{dt.datetime.now():%Y%m%d_%H%M%S_%f}_{p.name}"   # unique, sorts by time
    shutil.copy2(p, dest)
    old = sorted(BACKUP_DIR.iterdir())                # keep the newest 300 backups
    for f in old[:-300]:
        f.unlink(missing_ok=True)
    return str(dest)


def write_text_file(path: str, content: str) -> str:
    """Create or overwrite a text file with the given content. An existing file is backed
    up first (data/backups), so it can be restored."""
    p = Path(path).expanduser()
    verb = "Overwrite" if p.exists() else "Create"
    if not _ask(f"{verb} this file?\n\n{p}"):
        return "User said no."
    saved = backup(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"Saved {p}." + (f" Previous version backed up to {saved}." if saved else "")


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
    backup(p)
    p.write_text(content.replace(old_text, new_text, 1), encoding="utf-8")
    return f"Edited {p} (backup saved)."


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
    Follow up with browse_page on the best result for details."""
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
    """Delete a file or folder by moving it to the Recycle Bin (recoverable). Deleting a
    folder with contents, or anything in Windows/Program Files, asks the user first."""
    p = Path(path).expanduser().resolve()
    if not p.exists():
        return f"Not found: {p}"
    system = any(str(p).lower().startswith(s.lower()) for s in
                 (os.environ.get("WINDIR", r"C:\Windows"), r"C:\Program Files", r"C:\ProgramData"))
    danger = system or p == Path.home() or len(p.parts) <= 2 or (p.is_dir() and any(p.iterdir()))
    what = f"the folder {p} and everything in it" if p.is_dir() else str(p)
    if not _ask(f"Move {what} to the Recycle Bin?", danger=danger):
        return "User said no."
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


# --------------------------------------------------------- full computer access ---

def manage_window(action: str, title: str = "") -> str:
    """Control app windows. action: 'list' (all open windows), 'focus' (bring to front),
    'minimize', 'maximize', 'restore', or 'close'. `title` is part of the window title,
    e.g. 'Chrome', 'Visual Studio Code', 'Notepad'."""
    import win32con
    import win32gui
    wins = []

    def collect(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h).strip():
            wins.append((h, win32gui.GetWindowText(h)))
    win32gui.EnumWindows(collect, None)
    if action == "list":
        return "\n".join(t for _, t in wins[:60]) or "No windows."
    match = [(h, t) for h, t in wins if title.lower() in t.lower()] if title else []
    if not match:
        return f"No open window matching '{title}'."
    h, t = match[0]
    if action == "focus":
        win32gui.ShowWindow(h, win32con.SW_RESTORE)
        try:
            import pyautogui
            pyautogui.press("alt")                      # lets Windows switch focus
            win32gui.SetForegroundWindow(h)
        except Exception:  # noqa: BLE001
            pass
    elif action in ("minimize", "maximize", "restore"):
        win32gui.ShowWindow(h, {"minimize": win32con.SW_MINIMIZE, "maximize": win32con.SW_MAXIMIZE,
                                "restore": win32con.SW_RESTORE}[action])
    elif action == "close":
        win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)  # polite close: the app can ask to save
    else:
        return "action must be list, focus, minimize, maximize, restore or close."
    return f"{action.title()}d '{t}'."


def clipboard(action: str, text: str = "") -> str:
    """Read or set the clipboard. action: 'read' or 'write' (with text)."""
    if action == "read":
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return r.stdout.strip()[:8000] or "(clipboard is empty or not text)"
    if action == "write":
        if not text:
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            "Add-Type -AssemblyName System.Windows.Forms; [Windows.Forms.Clipboard]::Clear()"],
                           capture_output=True)
            return "Clipboard cleared."
        subprocess.run(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"],
                       input=text, text=True, encoding="utf-8", capture_output=True)
        return "Copied to clipboard."
    return "action must be read or write."


def file_operation(action: str, source: str, destination: str = "") -> str:
    """Manage files and folders. action: 'copy', 'move', 'rename' (destination = new name or
    path), or 'mkdir' (create folder `source`). Existing files are never silently replaced."""
    src = Path(source).expanduser()
    if action == "mkdir":
        src.mkdir(parents=True, exist_ok=True)
        return f"Folder ready: {src}"
    if not src.exists():
        return f"Not found: {src}"
    dst = Path(destination).expanduser()
    if action == "rename" and not dst.is_absolute() and len(dst.parts) == 1:
        dst = src.with_name(destination)
    if dst.is_dir() and action in ("copy", "move"):
        dst = dst / src.name
    if dst.exists():
        return f"{dst} already exists. Choose another name, or delete it first."
    dst.parent.mkdir(parents=True, exist_ok=True)
    if action == "copy":
        shutil.copytree(src, dst) if src.is_dir() else shutil.copy2(src, dst)
    elif action in ("move", "rename"):
        shutil.move(str(src), str(dst))
    else:
        return "action must be copy, move, rename or mkdir."
    return f"{action.title()}: {src} -> {dst}"


def set_brightness(percent: int) -> str:
    """Set the laptop screen brightness (0-100)."""
    percent = max(0, min(100, int(percent)))
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods)"
                        f".WmiSetBrightness(1,{percent})"], capture_output=True, text=True)
    return f"Brightness set to {percent}%." if r.returncode == 0 and not r.stderr.strip() else \
        "This screen doesn't support brightness control from Windows."


_PICTURE_DIRS = ["Pictures", "OneDrive/Pictures", "Desktop", "OneDrive/Desktop", "Downloads"]


def set_wallpaper(image: str) -> str:
    """Change the desktop wallpaper right away. `image` is a picture's file path, OR words
    describing one (e.g. "mountain", "beach at sunset"): EDITH first looks for a matching
    picture on this PC (Pictures, Desktop, Downloads), and if there is none she downloads a
    free high-resolution photo from Wikimedia Commons into Pictures/EDITH Wallpapers."""
    import ctypes
    p = Path(image.strip().strip('"')).expanduser()
    if not (p.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp", ".webp") and p.exists()):
        found = _find_picture(image)
        p = found or _download_wallpaper(image)
        if not p:
            return f"Couldn't find or download a picture of {image!r}. Give me a file path or other words."
    if p.suffix.lower() == ".webp":                       # Windows wallpaper can't use webp
        from PIL import Image
        jpg = p.with_suffix(".jpg")
        Image.open(p).convert("RGB").save(jpg, quality=95)
        p = jpg
    ok = ctypes.windll.user32.SystemParametersInfoW(20, 0, str(p.resolve()), 3)  # SPI_SETDESKWALLPAPER
    return f"Wallpaper changed to {p}." if ok else f"Windows refused to set {p} as the wallpaper."


def _find_picture(words: str):
    terms = [w for w in re.findall(r"[a-z0-9]+", words.lower()) if w not in {"a", "the", "of", "picture", "photo", "image", "wallpaper"}]
    if not terms:
        return None
    best = None
    for d in _PICTURE_DIRS:
        root = Path.home() / d
        if not root.exists():
            continue
        for f in root.rglob("*"):
            if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp", ".webp") and \
                    all(t in f.stem.lower() for t in terms):
                if best is None or f.stat().st_size > best.stat().st_size:
                    best = f                              # the biggest = usually the best quality
    return best


def _download_wallpaper(words: str):
    """A free landscape photo from Wikimedia Commons, at least 1600 px wide."""
    q = urllib.parse.urlencode({"action": "query", "format": "json", "generator": "search",
                                "gsrnamespace": 6, "gsrsearch": f"{words} filetype:bitmap", "gsrlimit": 25,
                                "prop": "imageinfo", "iiprop": "url|size|mime", "iiurlwidth": 2560})
    try:
        req = urllib.request.Request("https://commons.wikimedia.org/w/api.php?" + q, headers={"User-Agent": "EDITH-assistant/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            pages = json.load(r).get("query", {}).get("pages", {})
        cands = []
        for pg in pages.values():
            info = (pg.get("imageinfo") or [{}])[0]
            w, h = info.get("width", 0), info.get("height", 1)
            if info.get("mime") in ("image/jpeg", "image/png") and w >= 1600 and 1.3 <= w / h <= 2.4:
                cands.append((pg.get("index", 99), info.get("thumburl") or info["url"], pg.get("title", "")))
        if not cands:
            return None
        _, url, title = sorted(cands)[0]
        folder = Path.home() / "Pictures" / "EDITH Wallpapers"
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r'[<>:"/\\|?*]+', "_", title.replace("File:", ""))[:80]
        dest = folder / (Path(name).stem + (".png" if url.lower().endswith(".png") else ".jpg"))
        req = urllib.request.Request(url, headers={"User-Agent": "EDITH-assistant/1.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            dest.write_bytes(r.read())
        return dest
    except Exception:  # noqa: BLE001
        return None


def set_theme(mode: str) -> str:
    """Switch Windows between dark mode and light mode (apps and taskbar). mode: 'dark' or 'light'."""
    import ctypes
    import winreg
    light = 0 if mode.strip().lower().startswith("d") else 1
    key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
    for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
        winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, light)
    winreg.CloseKey(key)
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "ImmersiveColorSet", 0x0002, 3000, None)
    return f"Windows is now in {'light' if light else 'dark'} mode."


def read_document(path: str) -> str:
    """Read ANY file the user shares: PDF, Word (.docx), Excel/CSV, PowerPoint (.pptx),
    images (looks at them), or text/code. Returns its content as text."""
    import re
    import zipfile
    import files
    p = Path(path).expanduser()
    if not p.exists():
        return f"Not found: {p}"
    ext = p.suffix.lower()
    try:
        if ext in files.IMAGE_EXT:
            return files.describe_image(str(p), "Describe this image in detail and transcribe any text in it.")
        if ext in (".xlsx", ".xlsm", ".csv"):
            return files.read_spreadsheet(str(p))
        if ext == ".pptx":
            return files.read_presentation(str(p))
        if ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(p))
            text = "\n".join((pg.extract_text() or "") for pg in reader.pages[:60])
            text = f"[{len(reader.pages)} pages]\n" + text
        elif p.suffix.lower() == ".docx":
            with zipfile.ZipFile(p) as z:
                xml = z.read("word/document.xml").decode("utf-8", "ignore")
            xml = re.sub(r"</w:p>", "\n", xml)
            text = re.sub(r"<[^>]+>", "", xml)
        else:
            return read_text_file(path)
    except Exception as e:  # noqa: BLE001
        return f"Could not read {p}: {e}"
    text = text.strip()
    return text[:20000] + ("\n…(truncated)" if len(text) > 20000 else "") if text else "(no readable text)"


def restore_backup(file_path: str) -> str:
    """Undo EDITH's last change to a file by restoring its most recent backup."""
    p = Path(file_path).expanduser()
    if not BACKUP_DIR.exists():
        return "No backups yet."
    found = sorted(f for f in BACKUP_DIR.iterdir() if f.name.split("_", 3)[-1] == p.name)
    if not found:
        return f"No backup of {p.name} found."
    latest = found[-1]                                 # choose it BEFORE backing up the current version
    backup(p)                                          # so the restore itself can be undone too
    shutil.copy2(latest, p)
    return f"Restored {p} to the version from {latest.name[:15].replace('_', ' ')}."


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
    ask_expert, run_as_admin, manage_window, clipboard, file_operation, set_brightness,
    set_wallpaper, set_theme,
    read_document, restore_backup,
    type_text, press_keys, mouse_click, scroll_screen, get_screen_size,
    schedule_task, list_automations, cancel_automation,
    list_directory, read_text_file, edit_file, write_text_file, search_in_files, delete_path,
    web_search, look_at_screen,
    get_system_status, open_app, close_app, list_running_apps, set_volume, toggle_mute,
    media_control, take_screenshot, lock_computer, run_powershell,
    open_website, show_search_results, play_youtube, get_weather,
    find_files, open_path,
    add_note, read_notes, remember, forget, set_reminder,
]

# File connector tools (reading images/PDF/Office files, creating PDF/Word/Excel, editing images).
import files as _files  # noqa: E402
ALL_TOOLS += _files.FILE_TOOLS

# Internet research and free browsing (search → read pages → follow links).
import web as _web  # noqa: E402
research_web, browse_page = _web.research_web, _web.browse_page
ALL_TOOLS += _web.WEB_TOOLS

# Computer vision: webcam, face detection, object detection, live camera window.
import vision as _vision  # noqa: E402
camera_look, detect_objects, detect_faces, live_camera = _vision.VISION_TOOLS
ALL_TOOLS += _vision.VISION_TOOLS

# Long-term conversation memory (searchable across restarts).
import memory as _memory  # noqa: E402
recall_conversations = _memory.recall_conversations
ALL_TOOLS.append(recall_conversations)
