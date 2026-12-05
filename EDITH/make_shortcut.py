"""Create EDITH's Start Menu and desktop shortcuts with the hotkey Ctrl+Alt+E.
Run once:  .venv\\Scripts\\python make_shortcut.py   (optionally a different hotkey, e.g. "CTRL+ALT+J")"""
import sys
from pathlib import Path

import win32com.client

HERE = Path(__file__).resolve().parent
HOTKEY = sys.argv[1] if len(sys.argv) > 1 else "CTRL+ALT+E"


def make_icon() -> Path:
    """A small glowing-core icon matching EDITH's look (ui/edith.ico)."""
    from PIL import Image, ImageDraw, ImageFilter
    ico = HERE / "ui" / "edith.ico"
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((28, 28, 228, 228), fill=(94, 234, 212, 170))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(18)))
    d = ImageDraw.Draw(img)
    d.ellipse((40, 40, 216, 216), fill=(6, 10, 22, 255), outline=(94, 234, 212, 255), width=10)
    d.ellipse((84, 84, 172, 172), fill=(139, 92, 246, 255))
    d.ellipse((104, 104, 152, 152), fill=(200, 250, 245, 255))
    img.save(ico, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return ico


def main() -> None:
    shell = win32com.client.Dispatch("WScript.Shell")
    icon = make_icon()
    pyw = HERE / ".venv" / "Scripts" / "pythonw.exe"
    places = {"Start Menu": Path(shell.SpecialFolders("Programs")),
              "Desktop": Path(shell.SpecialFolders("Desktop"))}
    for name, folder in places.items():
        lnk = shell.CreateShortcut(str(folder / "EDITH.lnk"))
        lnk.TargetPath = str(pyw)
        lnk.Arguments = f'"{HERE / "start_edith.pyw"}"'
        lnk.WorkingDirectory = str(HERE)
        lnk.IconLocation = str(icon)
        lnk.Description = "E.D.I.T.H. personal AI assistant"
        if name == "Start Menu":
            lnk.Hotkey = HOTKEY        # one shortcut carries the hotkey (two would clash)
        lnk.Save()
        print(f"{name} shortcut: {folder / 'EDITH.lnk'}")
    print(f"Hotkey: {HOTKEY}")


if __name__ == "__main__":
    main()
