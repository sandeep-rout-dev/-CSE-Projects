"""Start EDITH, or bring her window to the front if she's already open.
Used by the desktop / Start Menu shortcut (Ctrl+Alt+E, created by make_shortcut.py)."""
import ctypes
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
user32 = ctypes.windll.user32


def find_window():
    hwnd = user32.FindWindowW(None, "EDITH")
    return hwnd or None


def main() -> None:
    hwnd = find_window()
    if hwnd:
        user32.ShowWindow(hwnd, 9)                 # SW_RESTORE (un-minimise)
        user32.keybd_event(0x12, 0, 0, 0)          # tap Alt so Windows allows the focus change
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)
        return
    pyw = HERE / ".venv" / "Scripts" / "pythonw.exe"
    exe = str(pyw) if pyw.exists() else sys.executable
    subprocess.Popen([exe, str(HERE / "app.py")], cwd=str(HERE),
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))


if __name__ == "__main__":
    os.chdir(HERE)
    main()
