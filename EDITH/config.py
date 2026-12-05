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
# Seconds of silence that mean "you've finished speaking". Lower = snappier replies;
# raise it (e.g. 1.3) if she cuts you off when you pause mid-sentence.
END_SILENCE = float(os.environ.get("EDITH_END_SILENCE", "0.9") or 0.9)
# Voice engine for conversations:
#   live    = Gemini Live: streams your voice and hers in real time (~2 s replies). Default.
#   classic = record → transcribe → answer → Microsoft neural voice (Emma). Slower, used offline too.
VOICE_ENGINE = os.environ.get("EDITH_VOICE_ENGINE", "live").lower()
LIVE_MODEL = os.environ.get("EDITH_LIVE_MODEL", "gemini-2.5-flash-native-audio-latest")
LIVE_VOICE = os.environ.get("EDITH_LIVE_VOICE", "Sulafat")
# Live session trimming: when the session reaches this many tokens, older talk is dropped
# (to half). 0 = Google's default. Must stay well above her setup (~12k tokens of tools + persona).
LIVE_TRIGGER_TOKENS = int(os.environ.get("EDITH_LIVE_TRIGGER_TOKENS", "0") or 0)
# Let the Live voice model "think" before answering (on/off). Off = she answers ~1 s sooner.
LIVE_THINKING = os.environ.get("EDITH_LIVE_THINKING", "off").lower() == "on"
# Debug trace of every Live message in data/live_log.txt (on/off).
LIVE_DEBUG = os.environ.get("EDITH_LIVE_DEBUG", "off").lower() == "on"
# How fast she talks in Live mode (same pitch): 1.0 normal, 1.25 fast (default), 1.4 faster.
SPEECH_SPEED = float(os.environ.get("EDITH_SPEECH_SPEED", "1.25") or 1.25)
# Live mode: say a quick "Mm-hm." / "One sec." the moment you stop talking, while Google
# works out the answer (it needs ~3 s to understand speech). on/off.
QUICK_ACK = os.environ.get("EDITH_QUICK_ACK", "on").lower() != "off"
# Interrupt by voice: start talking while EDITH is speaking and she stops to listen.
BARGE_IN = os.environ.get("EDITH_BARGE_IN", "on").lower() != "off"
# Go quiet after this many minutes with nobody speaking (0 = never).
IDLE_MINUTES = float(os.environ.get("EDITH_IDLE_MINUTES", "10") or 0)
# Helps speech recognition with your accent and languages.
SPEECH_HINT = os.environ.get(
    "EDITH_SPEECH_HINT",
    "They are from India (Odisha) and speak English with an Indian accent, Hindi, Odia, or a "
    "mix of them, and sometimes other languages.")
# Reply language: "auto" = answer in whatever language you speak or type (Hindi → Hindi),
# or a fixed code: en, hi, bn, ta, te, mr, gu, kn, ml, ur, or, pa, es, fr, de, it, pt, ru, ar, ja, ko, zh
REPLY_LANGUAGE = os.environ.get("EDITH_LANGUAGE", "auto").lower()
# Voice: "neural" (natural Microsoft voices, needs internet; falls back automatically)
# or "classic" (built-in Windows voice, offline). VOICE_NAME: see voice.NEURAL_VOICES.
VOICE_STYLE = os.environ.get("EDITH_VOICE_STYLE", "neural").lower()
VOICE_NAME = os.environ.get("EDITH_VOICE_NAME", "en-US-EmmaMultilingualNeural")
# Offline (no internet) the neural voice can't work. "silent" keeps ONE consistent voice
# (replies are shown as text); "windows" speaks them with the built-in Windows voice instead.
OFFLINE_VOICE = os.environ.get("EDITH_OFFLINE_VOICE", "silent").lower()
VOICE_ENABLED = os.environ.get("EDITH_VOICE", "on").lower() != "off"
# Permissions:
#   full = do everything without asking, EXCEPT truly destructive actions (format/wipe
#          drives, permanently deleting folders, shutdown, registry deletes, disabling
#          security, running downloaded scripts). Files are backed up before changes.
#   ask  = also confirm commands, closing apps and writing/deleting files.
#   auto = never ask anything (not recommended: a misheard voice command can't be undone).
CONFIRM_MODE = os.environ.get("EDITH_CONFIRM", "full").lower()
if CONFIRM_MODE not in ("full", "ask", "auto"):
    CONFIRM_MODE = "full"


def api_key() -> str | None:
    return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
