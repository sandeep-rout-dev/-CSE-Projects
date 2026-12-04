"""Microphone recording and spoken replies (Windows built-in voices, offline)."""
import io
import queue
import re
import threading
import wave

import numpy as np
import sounddevice as sd

RATE = 16000


def record_utterance(max_seconds: float = 15, silence_seconds: float = 1.3,
                     level_callback=None) -> bytes | None:
    """Record from the default mic until the speaker stops talking.
    Returns WAV bytes, or None if nothing was said."""
    block = int(RATE * 0.1)                       # 100 ms chunks
    chunks, heard_speech, quiet_blocks = [], False, 0
    noise_floor, threshold = None, None
    with sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=block) as stream:
        for i in range(int(max_seconds * 10)):
            data, _ = stream.read(block)
            chunks.append(data.copy())
            level = float(np.sqrt(np.mean(data.astype(np.float32) ** 2)))
            if level_callback:
                level_callback(min(1.0, level / 3000))
            if i < 3:                             # first 300 ms: measure room noise
                noise_floor = level if noise_floor is None else (noise_floor + level) / 2
                threshold = max(350.0, noise_floor * 2.5)
                continue
            if level > threshold:
                heard_speech, quiet_blocks = True, 0
            elif heard_speech:
                quiet_blocks += 1
                if quiet_blocks >= silence_seconds * 10:
                    break
            elif i > 60:                          # 6 s with no speech at all
                return None
    if not heard_speech:
        return None
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.concatenate(chunks).tobytes())
    return buf.getvalue()


class Speaker:
    """Speaks text on a background thread using Windows SAPI voices."""

    def __init__(self) -> None:
        self._q: queue.Queue[str | None] = queue.Queue()
        self._voice = None
        self._stop = threading.Event()
        self.enabled = True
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
            try:
                self._voice.Speak(text, 1)            # SVSFlagsAsync
                while not self._voice.WaitUntilDone(100):
                    if self._stop.is_set():
                        self._voice.Speak("", 3)      # async + purge = stop now
                        break
            except Exception:  # noqa: BLE001
                pass
            if self._stop.is_set():
                self._stop.clear()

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
