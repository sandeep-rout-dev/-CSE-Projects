"""Microphone recording and spoken replies (Windows built-in voices, offline)."""
import io
import queue
import re
import threading
import time
import wave

import numpy as np
import sounddevice as sd

RATE = 16000


# Room-noise estimate kept between recordings. Measuring it fresh at the start of each
# recording fails when the user starts talking straight away (their voice becomes "noise").
_noise = {"level": None}


def _update_noise(levels) -> float:
    quiet = float(np.percentile(levels, 20))
    old = _noise["level"]
    _noise["level"] = quiet if old is None else min(old * 1.05, 0.8 * old + 0.2 * quiet)
    return _noise["level"]


def record_utterance(max_seconds: float = 25, silence_seconds: float = 1.5,
                     level_callback=None, wait_seconds: float = 6,
                     should_stop=lambda: False, gate=None, on_start=None) -> bytes | None:
    """Wait up to `wait_seconds` for someone to start talking, then record until they
    stop. Returns WAV bytes, or None if nobody spoke (or should_stop() became True).
    Silence never leaves the PC: nothing is sent anywhere unless speech is heard.

    Uses two thresholds: a higher one to decide speech has *started*, and a lower one to
    decide it is *still going*, so quiet words mid-sentence don't end the recording.

    Interrupting EDITH: `gate()` returns True while she is talking. Then speech must be
    much louder (x2.6) and last longer (0.4 s) to count, so leftover echo of her own voice
    can't trigger it, and waiting time doesn't run out. `on_start()` is called the moment
    real speech begins (used to stop her talking)."""
    from collections import deque
    block = int(RATE * 0.1)                       # 100 ms chunks
    preroll, chunks = deque(maxlen=6), []         # keep 0.6 s before speech so the first word isn't cut
    recent = deque(maxlen=40)                     # last 4 s of levels while waiting = room noise
    loud_run, heard_speech, quiet_blocks, spoken_blocks = 0, False, 0, 0
    noise = _noise["level"]
    waited = 0
    loud_hist = deque(maxlen=6)
    with sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=block) as stream:
        i = 0
        while True:
            if should_stop():
                return None
            data, _ = stream.read(block)
            i += 1
            level = float(np.sqrt(np.mean(data.astype(np.float32) ** 2)))
            if level_callback:
                level_callback(min(1.0, level / 2000))
            if not heard_speech:
                talking = bool(gate and gate())   # is EDITH speaking right now?
                if not talking:
                    recent.append(level)          # her voice's echo must not count as room noise
                    waited += 1
                if noise is None and len(recent) >= 3:
                    noise = min(recent)           # first ever recording: best quick guess
                if noise is None and talking:
                    noise = 150.0                 # she's talking before we ever measured the room
                if len(recent) >= 10 and not talking:
                    noise = _update_noise(recent)
                if noise is None:
                    preroll.append(data.copy())
                    continue
                start_at = max(220.0, noise * 2.2) * (3.0 if talking else 1.0)
                preroll.append(data.copy())
                # Speech dips between syllables, so count loud moments in a short window rather
                # than requiring them back to back: 4 of the last 6 while she talks, else 2 of 3.
                loud_hist.append(level > start_at)
                window = list(loud_hist)[-(6 if talking else 3):]
                loud_run = sum(window)
                if loud_run >= (4 if talking else 2):
                    heard_speech, chunks = True, list(preroll)
                    keep_at = max(130.0, noise * 1.4)
                    if on_start:
                        on_start()
                elif waited > wait_seconds * 10:
                    return None
                continue
            chunks.append(data.copy())
            spoken_blocks += 1
            if level > keep_at:
                quiet_blocks = 0
            else:
                quiet_blocks += 1
                if quiet_blocks >= silence_seconds * 10:
                    break
            if spoken_blocks >= max_seconds * 10:
                break
    audio = np.concatenate(chunks).astype(np.float32)
    peak = float(np.abs(audio).max()) or 1.0
    gain = min(8.0, 0.8 * 32767 / peak)           # quiet mics: boost to a clear level
    if gain > 1.0:
        audio *= gain
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.clip(audio, -32767, 32767).astype(np.int16).tobytes())
    return buf.getvalue()


def looks_like_speech(wav_bytes: bytes) -> bool:
    """Speech rises and falls (syllables, pauses); steady noise (fan, static, hum) doesn't.
    Rejecting flat audio stops the AI from 'hearing' commands in noise."""
    try:
        with wave.open(io.BytesIO(wav_bytes)) as w:
            audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
            rate = w.getframerate()
    except Exception:  # noqa: BLE001
        return True                                    # unknown format: let it through
    block = max(1, rate // 50)                         # 20 ms frames
    n = len(audio) // block
    if n < 10:
        return False
    rms = np.sqrt(np.mean(audio[: n * block].reshape(n, block) ** 2, axis=1)) + 1.0
    loud, quiet = np.percentile(rms, 90), np.percentile(rms, 20)
    voiced = int((rms > quiet * 3).sum())              # frames clearly above the background
    return loud / quiet > 4.0 and voiced >= 10         # real contrast and at least ~0.2 s of it


_OFFLINE_STT = r"""
Add-Type -AssemblyName System.Speech
$r = New-Object System.Speech.Recognition.SpeechRecognitionEngine([Globalization.CultureInfo]'en-US')
$r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$r.SetInputToWaveFile($args[0])
$global:heard = New-Object System.Collections.ArrayList
Register-ObjectEvent $r SpeechRecognized -SourceIdentifier rec -Action { [void]$global:heard.Add($EventArgs.Result.Text) } | Out-Null
Register-ObjectEvent $r RecognizeCompleted -SourceIdentifier done | Out-Null
$r.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
Wait-Event -SourceIdentifier done -Timeout 45 | Out-Null
Start-Sleep -Milliseconds 200
$r.Dispose()
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Write-Output ($global:heard -join ' ')
"""


def transcribe_offline(wav_bytes: bytes) -> str:
    """Speech -> text with Windows' built-in recogniser (English, no internet needed)."""
    import os
    import subprocess
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".wav")
    with os.fdopen(fd, "wb") as f:
        f.write(wav_bytes)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"& {{{_OFFLINE_STT}}} '{path}'"],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        return r.stdout.strip()
    finally:
        os.remove(path)


class Speaker:
    """Speaks text on a background thread using Windows SAPI voices."""

    def __init__(self) -> None:
        self._q: queue.Queue[str | None] = queue.Queue()
        self._voice = None
        self._stop = threading.Event()
        self.enabled = True
        self.speaking = False
        self.last_spoke = 0.0
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        self._voice = win32com.client.Dispatch("SAPI.SpVoice")
        # Prefer a female English voice (Zira) if installed.
        for v in self._voice.GetVoices():
            if "zira" in v.GetDescription().lower():
                self._voice.Voice = v
                break
        self._voice.Rate = 1
        while True:
            try:
                text = self._q.get(timeout=0.1)
            except queue.Empty:
                self._stop.clear()
                continue
            if text is None:
                break
            self.speaking = True
            try:
                self._voice.Speak(text, 1)            # SVSFlagsAsync
                while not self._voice.WaitUntilDone(100):
                    if self._stop.is_set():
                        self._voice.Speak("", 3)      # async + purge = stop now
                        break
            except Exception:  # noqa: BLE001
                pass
            finally:
                self.speaking = False
                self.last_spoke = time.time()
            if self._stop.is_set():
                self._stop.clear()

    def busy(self) -> bool:
        """True while talking or with sentences still queued."""
        return self.speaking or not self._q.empty()

    def wait_until_quiet(self, settle: float = 0.5) -> None:
        """Block until finished talking, plus a short pause so the room echo dies down."""
        while self.busy() or time.time() - self.last_spoke < settle:
            time.sleep(0.05)

    def say(self, text: str) -> None:
        if not self.enabled:
            return
        text = re.sub(r"[*_`#>]", "", text)       # drop markdown symbols
        self._q.put(text)

    def stop(self) -> None:
        """Stop talking right now and drop anything queued."""
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        self._stop.set()


# --------------------------------------------------------------- neural voices ---
# Microsoft's neural voices (the ones used by Edge "Read aloud"): natural and expressive.
# Needs internet; the reply text is sent to Microsoft's speech service to be voiced.
# (key, display name, description)
NEURAL_VOICES = [
    ("en-US-AvaMultilingualNeural", "Ava", "American · warm, expressive, caring"),
    ("en-US-EmmaMultilingualNeural", "Emma", "American · cheerful, clear"),
    ("en-US-JennyNeural", "Jenny", "American · friendly, comforting"),
    ("en-US-AriaNeural", "Aria", "American · confident"),
    ("en-GB-SoniaNeural", "Sonia", "British · elegant"),
    ("en-GB-LibbyNeural", "Libby", "British · friendly"),
    ("en-IN-NeerjaExpressiveNeural", "Neerja", "Indian · expressive, friendly"),
    ("en-AU-NatashaNeural", "Natasha", "Australian · friendly"),
]


NEURAL_RATE = "+8%"        # a touch brisker than default: more alert, still natural


class NeuralSpeaker:
    """Same interface as Speaker, using a neural voice.

    Sentences are synthesised up to three at a time while earlier ones play, so a long
    reply flows without gaps. Any sentence that can't be synthesised (offline, slow
    network) is spoken by the built-in Windows voice instead."""

    def __init__(self, voice: str) -> None:
        from concurrent.futures import ThreadPoolExecutor
        self.voice = voice
        self.enabled = True
        self.speaking = False
        self.last_spoke = 0.0
        self._fallback = Speaker()
        self._jobs: queue.Queue = queue.Queue()
        self._pool = ThreadPoolExecutor(max_workers=3)
        self._gen = 0                       # bumped by stop(): older jobs are dropped
        threading.Thread(target=self._player, daemon=True).start()

    # ---- synthesis
    @staticmethod
    async def _collect(text: str, voice: str) -> bytes:
        import edge_tts
        data = bytearray()
        async for chunk in edge_tts.Communicate(text, voice, rate=NEURAL_RATE).stream():
            if chunk["type"] == "audio":
                data.extend(chunk["data"])
        return bytes(data)

    def _synth(self, text: str, voice: str) -> bytes | None:
        """Get the audio in the SAME voice every time: retry when the service is slow instead
        of switching to another voice. Returns None only when it truly can't be reached."""
        import asyncio
        from providers import online
        for attempt in range(3):
            if not online():                     # no internet: don't wait for timeouts
                return None
            loop = asyncio.new_event_loop()
            try:
                audio = loop.run_until_complete(asyncio.wait_for(self._collect(text, voice), 8 + 4 * attempt))
                if audio:
                    return audio
            except Exception:  # noqa: BLE001
                pass
            finally:
                loop.close()
            time.sleep(0.4 * (attempt + 1))
        return None

    # ---- playback (all MCI calls happen on this one thread)
    def _player(self) -> None:
        import ctypes
        import os
        import tempfile
        import uuid
        mci = ctypes.windll.winmm.mciSendStringW
        status = ctypes.create_unicode_buffer(64)
        while True:
            gen, text, fut = self._jobs.get()
            if gen != self._gen:
                continue
            self.speaking = True
            try:
                audio = fut.result()
                if gen != self._gen:
                    continue
                if not audio:
                    # Couldn't reach the voice service. Keep ONE consistent voice: stay quiet
                    # (the reply is on screen) unless the user allowed the Windows voice offline.
                    import config
                    if config.OFFLINE_VOICE == "windows":
                        self._fallback.say(text)
                        while self._fallback.busy() and gen == self._gen:
                            time.sleep(0.05)
                        if gen != self._gen:
                            self._fallback.stop()
                    continue
                # Join any following sentences that are already synthesised into one clip,
                # so they play as continuous speech without gaps between files.
                while not self._jobs.empty():
                    ngen, ntext, nfut = self._jobs.queue[0]
                    if ngen != gen or not nfut.done() or not nfut.result():
                        break
                    self._jobs.get_nowait()
                    audio += nfut.result()
                path = os.path.join(tempfile.gettempdir(), f"edith_{uuid.uuid4().hex}.mp3")
                with open(path, "wb") as f:
                    f.write(audio)
                alias = "edith" + uuid.uuid4().hex[:8]
                if mci(f'open "{path}" type mpegvideo alias {alias}', None, 0, None) == 0:
                    mci(f"play {alias}", None, 0, None)
                    while True:
                        if gen != self._gen:
                            mci(f"stop {alias}", None, 0, None)
                            break
                        mci(f"status {alias} mode", status, 64, None)
                        if status.value != "playing":
                            break
                        time.sleep(0.03)
                    mci(f"close {alias}", None, 0, None)
                try:
                    os.remove(path)
                except OSError:
                    pass
            except Exception:  # noqa: BLE001
                pass
            finally:
                self.speaking = False
                self.last_spoke = time.time()

    # ---- public interface (same as Speaker)
    def say(self, text: str, voice: str | None = None) -> None:
        if not self.enabled:
            return
        text = re.sub(r"[*_`#>]", "", text).strip()
        if not text:
            return
        if voice is None:
            # Speak each language with a native voice (Hindi → Swara...). English keeps the
            # voice chosen in Settings, so her English voice never changes.
            lang = self.last_lang = detect_language(text, getattr(self, "last_lang", "en"))
            if lang != "en":
                voice = LANG_VOICE.get(lang)
                if voice is None:              # e.g. Odia, Punjabi: no voice exists, text only
                    return
        fut = self._pool.submit(self._synth, text, voice or self.voice)
        self._jobs.put((self._gen, text, fut))

    def busy(self) -> bool:
        return self.speaking or not self._jobs.empty() or self._fallback.busy()

    def wait_until_quiet(self, settle: float = 0.5) -> None:
        while self.busy() or time.time() - self.last_spoke < settle:
            time.sleep(0.05)

    def stop(self) -> None:
        self._gen += 1
        while not self._jobs.empty():
            try:
                self._jobs.get_nowait()
            except queue.Empty:
                break
        self._fallback.stop()


def make_speaker():
    """Neural voice if available, otherwise the built-in Windows voice."""
    import config
    if config.VOICE_STYLE == "neural":
        try:
            import edge_tts  # noqa: F401
            return NeuralSpeaker(config.VOICE_NAME)
        except ImportError:
            pass
    return Speaker()


# ------------------------------------------------------------------ languages ---
# (code, English name, native name, native female voice or None if no voice exists)
LANGUAGES = [
    ("en", "English", "English", None),                 # English uses the voice chosen in Settings
    ("hi", "Hindi", "हिन्दी", "hi-IN-SwaraNeural"),
    ("bn", "Bengali", "বাংলা", "bn-IN-TanishaaNeural"),
    ("ta", "Tamil", "தமிழ்", "ta-IN-PallaviNeural"),
    ("te", "Telugu", "తెలుగు", "te-IN-ShrutiNeural"),
    ("mr", "Marathi", "मराठी", "mr-IN-AarohiNeural"),
    ("gu", "Gujarati", "ગુજરાતી", "gu-IN-DhwaniNeural"),
    ("kn", "Kannada", "ಕನ್ನಡ", "kn-IN-SapnaNeural"),
    ("ml", "Malayalam", "മലയാളം", "ml-IN-SobhanaNeural"),
    ("ur", "Urdu", "اردو", "ur-IN-GulNeural"),
    ("or", "Odia", "ଓଡ଼ିଆ", None),                       # no Odia voice exists: text only
    ("pa", "Punjabi", "ਪੰਜਾਬੀ", None),                   # no Punjabi voice exists: text only
    ("es", "Spanish", "Español", "es-ES-ElviraNeural"),
    ("fr", "French", "Français", "fr-FR-YvetteNeural"),
    ("de", "German", "Deutsch", "de-DE-TanjaNeural"),
    ("it", "Italian", "Italiano", "it-IT-ElsaNeural"),
    ("pt", "Portuguese", "Português", "pt-BR-FranciscaNeural"),
    ("ru", "Russian", "Русский", "ru-RU-SvetlanaNeural"),
    ("ar", "Arabic", "العربية", "ar-SA-ZariyahNeural"),
    ("ja", "Japanese", "日本語", "ja-JP-NanamiNeural"),
    ("ko", "Korean", "한국어", "ko-KR-SunHiNeural"),
    ("zh", "Chinese", "中文", "zh-CN-XiaoxiaoNeural"),
]
LANG_VOICE = {code: v for code, _, _, v in LANGUAGES}
LANG_NAME = {code: name for code, name, _, _ in LANGUAGES}

_SCRIPTS = [  # (first, last, language) — Unicode blocks that identify a language by its alphabet
    (0x0900, 0x097F, "hi"), (0x0980, 0x09FF, "bn"), (0x0A00, 0x0A7F, "pa"), (0x0A80, 0x0AFF, "gu"),
    (0x0B00, 0x0B7F, "or"), (0x0B80, 0x0BFF, "ta"), (0x0C00, 0x0C7F, "te"), (0x0C80, 0x0CFF, "kn"),
    (0x0D00, 0x0D7F, "ml"), (0x0600, 0x06FF, "ar"), (0x0400, 0x04FF, "ru"), (0x3040, 0x30FF, "ja"),
    (0xAC00, 0xD7AF, "ko"), (0x1100, 0x11FF, "ko"), (0x4E00, 0x9FFF, "zh"),
]
_URDU_ONLY = set("ٹڈڑںےہھگچپژک")


def detect_language(text: str, previous: str = "en") -> str:
    """Which language is this text in? Indian and other scripts are recognised by their
    alphabet; Latin-script text is English unless it's clearly Spanish/French/German/etc."""
    import config
    counts: dict[str, int] = {}
    latin = 0
    for ch in text:
        o = ord(ch)
        if ch.isascii():
            latin += ch.isalpha()
            continue
        for lo, hi, lang in _SCRIPTS:
            if lo <= o <= hi:
                counts[lang] = counts.get(lang, 0) + 1
                break
        else:
            if ch.isalpha():
                latin += 1                       # accented Latin letters (é, ñ, ü…)
    if counts:
        lang = max(counts, key=counts.get)
        if counts[lang] >= latin * 0.3:          # mostly this script (Hinglish in Devanagari counts as Hindi)
            if lang == "hi" and config.REPLY_LANGUAGE == "mr":
                return "mr"                      # Marathi shares the Devanagari alphabet
            if lang == "ja" or ("zh" in counts and "ja" in counts):
                return "ja"
            if lang == "ar" and (config.REPLY_LANGUAGE == "ur" or any(c in _URDU_ONLY for c in text)):
                return "ur"
            return lang
    if latin < 12:
        return previous if previous in ("en", "es", "fr", "de", "it", "pt") else "en"
    try:
        from langdetect import DetectorFactory, detect
        DetectorFactory.seed = 0
        guess = detect(text)
        return guess if guess in ("es", "fr", "de", "it", "pt") else "en"
    except Exception:  # noqa: BLE001
        return "en"
