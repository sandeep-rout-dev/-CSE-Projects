"""Speak faster without sounding like a chipmunk: streaming WSOLA time-stretch.

WSOLA (waveform-similarity overlap-add) cuts the audio into short overlapping windows and
lays them back down closer together, picking each next window where the waveform lines up
best with the previous one. Speech gets shorter while pitch and voice stay the same.
Works on audio as it streams in, so it adds no waiting.
"""
import numpy as np


class Stretcher:
    def __init__(self, speed: float = 1.15, rate: int = 24000) -> None:
        self.speed = float(speed)
        self.N = int(rate * 0.04) // 2 * 2          # 40 ms windows
        self.Hs = self.N // 2                        # output hop (50% overlap)
        self.tol = int(rate * 0.01)                  # search ±10 ms for the best alignment
        self.win = np.hanning(self.N + 1)[:-1].astype(np.float32)   # periodic Hann: overlaps sum to 1
        self.reset()

    def reset(self) -> None:
        self.inbuf = np.zeros(0, dtype=np.float32)
        self.pos = 0.0                               # nominal read position in inbuf
        self.tail = None                             # natural continuation of the last window
        self.overlap = np.zeros(self.N - self.Hs, dtype=np.float32)

    def process(self, pcm: bytes) -> bytes:
        if abs(self.speed - 1.0) < 0.01:
            return pcm
        self.inbuf = np.concatenate([self.inbuf, np.frombuffer(pcm, dtype=np.int16).astype(np.float32)])
        Ha = self.Hs * self.speed
        N, Hs, tol = self.N, self.Hs, self.tol
        out = []
        while True:
            nominal = int(self.pos)
            lo, hi = max(0, nominal - tol), nominal + tol
            if hi + Hs + N > len(self.inbuf):
                break
            if self.tail is None:
                best = nominal
            else:
                corr = np.correlate(self.inbuf[lo:hi + N], self.tail, mode="valid")
                best = lo + int(np.argmax(corr))
            frame = self.inbuf[best:best + N] * self.win
            out.append(self.overlap + frame[:N - Hs])
            self.overlap = frame[N - Hs:].copy()
            self.tail = self.inbuf[best + Hs:best + Hs + N]
            self.pos += Ha
        cut = max(0, int(self.pos) - tol - 1)          # drop input we'll never look at again
        if cut:
            self.inbuf = self.inbuf[cut:]
            self.pos -= cut
        if not out:
            return b""
        return np.clip(np.concatenate(out), -32768, 32767).astype(np.int16).tobytes()

    def flush(self) -> bytes:
        """End of an answer: release what's left (the last few tens of milliseconds)."""
        if abs(self.speed - 1.0) < 0.01:
            return b""
        rest = self.inbuf[int(self.pos) + (self.N - self.Hs):] if self.tail is not None else self.inbuf
        tail = np.concatenate([self.overlap, rest])
        if len(tail):
            fade = min(len(tail), 240)
            tail[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
        self.reset()
        return np.clip(tail, -32768, 32767).astype(np.int16).tobytes()
