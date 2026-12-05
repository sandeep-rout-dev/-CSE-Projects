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


def record_utterance(max_seconds: float = 20, silence_seconds: float = 1.2,
                     level_callback=None, wait_seconds: float = 6,
                     should_stop=lambda: False) -> bytes | None:
    """Wait up to `wait_seconds` for someone to start talking, then record until they
    stop. Returns WAV bytes, or None if nobody spoke (or should_stop() became True).
    Silence never leaves the PC: nothing is sent anywhere unless speech is heard."""
    block = int(RATE * 0.1)                       # 100 ms chunks
    preroll, chunks = [], []                      # keep 0.5 s before speech so the first word isn't cut
    loud_run, heard_speech, quiet_blocks, spoken_blocks = 0, False, 0, 0
    noise_floor, threshold = None, None
    with sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=block) as stream:
        i = 0
        while True:
            if should_stop():
                return None
            data, _ = stream.read(block)
            level = float(np.sqrt(np.mean(data.astype(np.float32) ** 2)))
            if level_callback:
                level_callback(min(1.0, level / 3000))
            if i < 3:                             # first 300 ms: measure room noise
                noise_floor = level if noise_floor is None else (noise_floor + level) / 2
                threshold = max(350.0, noise_floor * 2.5)
                i += 1
                continue
            i += 1
            if not heard_speech:
                preroll = (preroll + [data.copy()])[-5:]
                loud_run = loud_run + 1 if level > threshold else 0
                if loud_run >= 2:                 # 200 ms of sound = speech, not a click
                    heard_speech, chunks = True, preroll
                elif i > wait_seconds * 10:
                    return None
                continue
            chunks.append(data.copy())
            spoken_blocks += 1
            if level > threshold:
                quiet_blocks = 0
            else:
                quiet_blocks += 1
                if quiet_blocks >= silence_seconds * 10:
                    break
            if spoken_blocks >= max_seconds * 10:
                break
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.concatenate(chunks).tobytes())
    return buf.getvalue()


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
