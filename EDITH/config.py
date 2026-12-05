"""Settings for E.D.I.T.H. Values come from the .env file next to this script."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
ENV_FILE = BASE_DIR / ".env"


def _load_env() -> None:
    """Tiny .env reader (KEY=value lines), so no extra package is needed."""
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def save_env_value(key: str, value: str) -> None:
    """Write or replace one KEY=value line in .env."""
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else []
    lines = [l for l in lines if not l.strip().startswith(f"{key}=")]
    lines.append(f"{key}={value}")
    ENV_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.environ[key] = value


_load_env()

USER_NAME = os.environ.get("EDITH_USER_NAME", "Boss")
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
# Brain routing: auto / cloud / local, or pin one engine (see brain.MODES).
# Engine keys and models (GROQ_API_KEY, OLLAMA_MODEL, ...) are read in brain.build_engines().
BRAIN_MODE = os.environ.get("EDITH_BRAIN", "auto").lower()
# Hands-free: start a continuous conversation when E.D.I.T.H. opens (on/off).
HANDS_FREE = os.environ.get("EDITH_HANDS_FREE", "on").lower() != "off"
# Go quiet after this many minutes with nobody speaking (0 = never).
IDLE_MINUTES = float(os.environ.get("EDITH_IDLE_MINUTES", "10") or 0)
VOICE_ENABLED = os.environ.get("EDITH_VOICE", "on").lower() != "off"
# "ask" = confirm risky actions (run commands, close apps, write files); "auto" = never ask.
CONFIRM_MODE = os.environ.get("EDITH_CONFIRM", "ask").lower()


def api_key() -> str | None:
    return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
