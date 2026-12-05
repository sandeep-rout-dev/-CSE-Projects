"""E.D.I.T.H. — modern desktop app.  Run:  python app.py

The window is a web page (ui/index.html) drawn by Windows' built-in WebView2, so it can
look like a modern AI app. Everything behind it — brain, voice, tools — is the same
Python code as before. (The older Tkinter window is still available: python edith.py)
"""
import itertools
import json
import re
import queue
import threading
import time
import webbrowser
from pathlib import Path

import webview

import config
from edith import SentenceSpeaker, _is_stop_phrase
from live import LIVE_VOICES

UI = Path(__file__).resolve().parent / "ui" / "index.html"
ENGINE_NAMES = {"gemini": "Gemini", "qwen": "Qwen", "groq": "Groq", "openrouter": "OpenRouter",
                "nvidia": "NVIDIA", "ollama": "Qwen (Ollama)", "deepseek": "DeepSeek (expert)",
                "lmstudio": "LM Studio"}


class Controller:
    def __init__(self) -> None:
        self.window = None
        self.events: queue.Queue = queue.Queue()
        self.ready = threading.Event()
        self.brain = None
        self.speaker = None
        self.busy = False
        self.conversing = False
        self.phase = "starting"            # starting / idle / listening / thinking / error
        self._shown_state = None
        self._ids = itertools.count(1)
        self._confirms: dict[int, tuple[threading.Event, list]] = {}
        self._key_event = threading.Event()
        self._last_level = 0.0
        self._current_mid = 0
        self.live = None                    # Gemini Live voice engine (real-time conversation)
        self._live_off = False              # Live failed this run: use the classic pipeline
        self._last_user_speech = time.time()
        self._live_reset_turn()

    # ----------------------------------------------------------- events ---
    def emit(self, type_: str, **data) -> None:
        self.events.put({"type": type_, **data})

    def _pump(self) -> None:
        """Send queued events to the page in small batches (smooth, few JS calls)."""
        self.ready.wait()
        while True:
            batch = [self.events.get()]
            time.sleep(0.03)
            while not self.events.empty() and len(batch) < 200:
                batch.append(self.events.get_nowait())
            try:
                self.window.evaluate_js(f"edith.batch({json.dumps(batch)})")
            except Exception:  # noqa: BLE001
                pass

    def _watch_state(self) -> None:
        """Orb state: speaking while the voice is talking, otherwise the current phase."""
        while True:
            live = self.live if (self.live and self.live.running) else None
            live_playing = bool(live and live.playing())
            speaking = bool(self.speaker and self.speaker.busy()) or live_playing
            state = "speaking" if speaking and self.phase != "error" else self.phase
            if live and not speaking:
                lv = self._lv
                if not live.connected:
                    state = "thinking" if self.conversing else state       # connecting
                elif live.awaiting_reply or (lv["user"] and lv["mid"] is None and time.time() - lv["t_user"] > 0.45):
                    state = "thinking"                                      # you stopped; she's answering
                elif lv["mid"] is not None and not live_playing:
                    state = "thinking"                                      # using a tool
                else:
                    state = "listening"
                if self.conversing and not live.connected and live.failed_reason:
                    state = self.phase
            if live_playing:
                self._level(min(1.0, live.out_level))                       # orb pulses with her real voice
            if live and live.running and self.conversing and not live_playing and \
                    config.IDLE_MINUTES and time.time() - self._last_user_speech > config.IDLE_MINUTES * 60:
                self.notify("I'll go quiet now. Press Ctrl+Space when you need me.")
                self.stop_conversation()
            if state != self._shown_state:
                self._shown_state = state
                self.emit("state", state=state)
            time.sleep(0.08)

    def set_phase(self, phase: str) -> None:
        self.phase = phase

    def settings(self) -> dict:
        from providers import online
        b = self.brain
        engines = []
        if b:
            st = b.status()
            from brain import MODES
            for k, p in b.providers.items():
                configured = (not p.cloud) or k == "gemini" or bool(getattr(p, "api_key", ""))
                engines.append({"key": k, "name": ENGINE_NAMES.get(k, k), "cloud": p.cloud, "ok": st[k],
                                "pinnable": k in MODES and configured})
        from voice import LANGUAGES, NEURAL_VOICES
        neural = hasattr(self.speaker, "voice")
        return {"online": online(), "mode": b.mode if b else "auto", "team": b.team if b else "smart",
                "voice": bool(self.speaker and self.speaker.enabled), "conversing": self.conversing,
                "user": config.USER_NAME, "engines": engines,
                "voices": [{"key": k, "name": n, "desc": d} for k, n, d in NEURAL_VOICES] if neural else [],
                "voice_name": self.speaker.voice if neural else "", "permission": config.CONFIRM_MODE,
                "language": config.REPLY_LANGUAGE, "barge": config.BARGE_IN, "ack": config.QUICK_ACK,
                "version": __import__("version").__version__,
                "voice_engine": "classic" if self._live_off else config.VOICE_ENGINE,
                "live_voice": config.LIVE_VOICE, "speed": config.SPEECH_SPEED,
                "live_voices": [{"key": n, "name": n, "desc": d} for n, d in LIVE_VOICES],
                "languages": [{"code": c, "name": n, "native": nat, "voice": bool(v) or c == "en"}
                              for c, n, nat, v in LANGUAGES]}

    def push_settings(self) -> None:
        threading.Thread(target=lambda: self.emit("settings", settings=self.settings()), daemon=True).start()

    # ------------------------------------------------------------- boot ---
    def boot(self) -> None:
        if not config.api_key():
            self.emit("need_key")
            self._key_event.wait()
        import automation
        import files
        import tools
        from brain import Brain
        tools.confirm = self.confirm
        tools.notify = self.notify
        files.deliver = self.deliver
        try:
            from voice import make_speaker
            self.speaker = make_speaker()
            self.speaker.enabled = config.VOICE_ENABLED
        except Exception as e:  # noqa: BLE001
            self.emit("note", text=f"Voice output unavailable: {e}", error=True)
        try:
            self.brain = Brain()
            tools.vision = files.vision = self.brain.describe_image
        except Exception as e:  # noqa: BLE001
            self.set_phase("error")
            self.emit("note", text=f"Couldn't start the AI: {e}", error=True)
            return
        threading.Thread(target=self._watch_state, daemon=True).start()
        self.scheduler = automation.Scheduler(run=lambda instr: self.handle(f"[Scheduled task] {instr}"),
                                              is_busy=lambda: self.busy)
        self.set_phase("idle")
        greeting = f"EDITH online. How can I help, {config.USER_NAME}?"
        self.emit("caption", text=greeting)
        if config.VOICE_ENGINE == "live" and config.api_key():
            from live import LiveVoice
            self.live = LiveVoice(self)
        if self.speaker and not (self.live and config.HANDS_FREE):
            self.speaker.say(greeting)                 # in Live mode she greets in her own voice
        self.push_settings()
        threading.Thread(target=self._engine_watch, daemon=True).start()
        threading.Thread(target=self._telemetry, daemon=True).start()
        if config.HANDS_FREE:
            self.start_conversation()

    def _telemetry(self) -> None:
        """CPU / memory / battery for the HUD corners, every 3 seconds."""
        import psutil
        psutil.cpu_percent(interval=None)
        while True:
            time.sleep(3)
            b = psutil.sensors_battery()
            self.emit("telemetry", cpu=round(psutil.cpu_percent(interval=None)),
                      ram=round(psutil.virtual_memory().percent),
                      battery=round(b.percent) if b else None, plugged=bool(b and b.power_plugged))

    def _engine_watch(self) -> None:
        from providers import online
        was_online = True
        while True:
            time.sleep(15)
            is_online = online()
            if not is_online and was_online:
                self.brain.warm_up_local()     # internet dropped: get the local brain ready
            was_online = is_online
            self.emit("settings", settings=self.settings())

    # ------------------------------------------------- tool callbacks ---
    def confirm(self, message: str) -> bool:
        cid = next(self._ids)
        ev, ans = threading.Event(), [False]
        self._confirms[cid] = (ev, ans)
        self.emit("confirm", id=cid, message=message)
        try:
            self.window.restore()
            self.window.show()
        except Exception:  # noqa: BLE001
            pass
        if self.conversing and not (self.live and self.live.running):
            # Classic mode only: in Live mode the microphone already streams to Gemini, so a spoken
            # "yes" would become a new question. There, use the Allow / Don't allow buttons.
            threading.Thread(target=self._voice_confirm, args=(cid, message, ev, ans), daemon=True).start()
        ev.wait()
        self.emit("confirm_close", id=cid)
        return ans[0]

    def _voice_confirm(self, cid, message, ev, ans) -> None:
        """Ask out loud and accept a spoken yes/no (the on-screen buttons work too)."""
        import re
        from voice import record_utterance
        first = message.strip().splitlines()[0].rstrip("?:.")
        if self.speaker:
            self.speaker.stop()
            self.speaker.say(f"I need your OK first. {first}? Say yes or no.")
            self.speaker.wait_until_quiet()
        for _ in range(2):
            if ev.is_set():
                return
            self.set_phase("listening")
            wav = record_utterance(wait_seconds=10, level_callback=self._level, should_stop=ev.is_set)
            if not wav or ev.is_set():
                continue
            heard = self.brain.transcribe(wav).lower()
            yes = re.search(r"\b(yes|yeah|yep|sure|ok(ay)?|go ahead|do it|allow|confirm|haan|ha|ji|theek)\b", heard) \
                or any(w in heard for w in ("हाँ", "हां", "हा ", "जी", "ठीक है", "करो", "कर दो", "sí", "oui", "ja"))
            no = re.search(r"\b(no|nope|don'?t|stop|cancel|deny|nahi|na|mat)\b", heard) \
                or any(w in heard for w in ("नहीं", "नही", "मत", "रुको", "ना "))
            if yes and not no:
                ans[0] = True
            elif no:
                ans[0] = False
            else:
                if self.speaker:
                    self.speaker.say("Sorry, was that a yes or a no?")
                    self.speaker.wait_until_quiet()
                continue
            self.emit("note", text=f"You said {'yes' if ans[0] else 'no'} (heard: “{heard}”)")
            ev.set()
            return
        self.set_phase("thinking")

    def notify(self, message: str) -> None:
        self.emit("note", text=message)
        self.emit("caption", text=message)
        if self.live and self.live.connected:
            # Say it in her own live voice, so she never switches voices.
            self.live.send_text(f"[App notice, tell Boss now in one short sentence: {message}]")
        elif self.speaker:
            self.speaker.say(message)

    # ---------------------------------------------------------- answer ---
    def deliver(self, path: str) -> None:
        """A tool made or shared a file: show it as a card in the current reply."""
        p = Path(path)
        info = {"path": str(p), "name": p.name, "size": _human(p.stat().st_size), "kind": _kind(p)}
        if info["kind"] == "image":
            info["thumb"] = _thumb(p)
        self.emit("file", id=self._current_mid, **info)

    def handle(self, text: str, voice: bool = False, attachments: list | None = None) -> None:
        if not self.brain:
            return
        self.busy = True
        self.set_phase("thinking")
        if self.speaker:
            self.speaker.stop()
        attachments = attachments or []
        self.emit("user", text=text, voice=voice,
                  files=[{"name": re.sub(r"^\d{8}_\d{6}_", "", Path(a).name), "kind": _kind(Path(a)),
                          "thumb": _thumb(Path(a)) if _kind(Path(a)) == "image" else ""} for a in attachments])
        self.emit("caption", text=text or f"{len(attachments)} file(s)", dim=True)
        mid = self._current_mid = next(self._ids)
        self.emit("ai_start", id=mid)
        speech = SentenceSpeaker(self.speaker)
        engine, parts = [""], []

        def on_text(d):
            parts.append(d)
            self.emit("delta", id=mid, text=d)
            speech.feed(d)

        def on_tool(name, args):
            shown = ", ".join(f"{k}={str(v)[:50]!r}" for k, v in args.items())
            self.emit("tool", id=mid, name=name, args=shown)

        def on_status(msg):
            self.emit("note", text=msg)

        def on_engine(label):
            engine[0] = label

        def work():
            t0 = time.time()
            try:
                reply = self.brain.ask(text, on_text=on_text, on_tool=on_tool,
                                       on_status=on_status, on_engine=on_engine, attachments=attachments)
                if not parts:
                    self.emit("delta", id=mid, text=reply)
                    speech.feed(reply)
                speech.flush()
                self.emit("ai_end", id=mid, meta=f"{time.time() - t0:.1f}s · {_short_engine(engine[0])}")
                self.emit("caption", text=_caption(reply))
                self.set_phase("idle")
            except Exception as e:  # noqa: BLE001
                self.emit("ai_end", id=mid, meta="")
                self.emit("note", text=f"Couldn't answer: {e}", error=True)
                self.set_phase("error")
                threading.Timer(3, lambda: self.phase == "error" and self.set_phase("idle")).start()
            finally:
                self.busy = False
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------- conversation ---
    def start_conversation(self) -> None:
        if self.conversing or not self.brain:
            return
        self.conversing = True
        self._last_user_speech = time.time()
        if self._live_off and self.live and config.VOICE_ENGINE == "live":
            from providers import online
            if online():
                self._live_off = False                 # Live failed earlier (e.g. offline): try it again
        self.push_settings()
        if self.live and not self._live_off:
            if self.speaker:
                self.speaker.stop()
            self._live_reset_turn()
            self.live.start()                          # real-time Gemini Live conversation
        else:
            threading.Thread(target=self._converse_loop, daemon=True).start()

    def stop_conversation(self) -> None:
        self.conversing = False
        if self.live and self.live.running:
            self._live_finish_turn()
            self.live.stop()
        if self.phase in ("listening", "thinking"):
            self.set_phase("idle")
        self.emit("level", v=0)
        self.push_settings()

    # ------------------------------------------------- Gemini Live hooks ---
    # live.py calls these from its own thread as the conversation streams in.
    def _live_reset_turn(self) -> None:
        self._lv = {"user": "", "edith": "", "mid": None, "shown": False, "typed": False,
                    "t_user": 0.0, "t_first": 0.0}

    def live_connected(self, model: str) -> None:
        self.live.failed_reason = ""
        self.set_phase("listening")

    def live_reconnecting(self, why: str) -> None:
        self.emit("note", text="Voice connection hiccup, reconnecting…")

    def live_failed(self, reason: str) -> None:
        """Live can't be used right now: carry on with the classic pipeline instead."""
        self._live_off = True
        self.emit("note", text=f"{reason}. Switching to the classic voice.", error=True)
        self.push_settings()
        if self.conversing:
            threading.Thread(target=self._converse_loop, daemon=True).start()

    def live_stopped(self) -> None:
        if self.conversing and not self._live_off:
            self.conversing = False
            self.push_settings()
        if self.phase in ("listening", "thinking"):
            self.set_phase("idle")

    def live_level(self, v: float) -> None:
        self._level(v)

    def live_user_speaking(self) -> None:
        self._last_user_speech = time.time()           # you started talking (EDITH's own detector)

    def live_user_text(self, chunk: str) -> None:
        lv = self._lv
        self._last_user_speech = time.time()
        lv["user"] += chunk
        lv["t_user"] = time.time()
        if lv["mid"] is None:
            self.emit("you_live", text=lv["user"].strip())

    def _live_begin_reply(self) -> None:
        lv = self._lv
        if lv["mid"] is not None:
            return
        user = lv["user"].strip()
        if user and not lv["shown"]:
            self.emit("user", text=user, voice=not lv["typed"])
            lv["shown"] = True
        mid = self._current_mid = next(self._ids)
        lv["mid"] = mid
        lv["t_first"] = time.time()
        self.emit("ai_start", id=mid)

    def live_audio(self) -> None:
        self._live_begin_reply()

    def live_edith_text(self, chunk: str) -> None:
        self._live_begin_reply()
        self._lv["edith"] += chunk
        self.emit("delta", id=self._lv["mid"], text=chunk)

    def live_tool(self, name: str, args: dict) -> None:
        self._live_begin_reply()
        shown = ", ".join(f"{k}={str(v)[:50]!r}" for k, v in args.items())
        self.emit("tool", id=self._lv["mid"], name=name, args=shown)

    def live_tool_result(self, name: str, result) -> None:
        """Long tool results she only summarises out loud (web research) go to the chat in full."""
        mid = next(self._ids)
        self.emit("ai_start", id=mid)
        self.emit("delta", id=mid, text=str(result))
        self.emit("ai_end", id=mid, meta="web research")

    def live_interrupted(self) -> None:
        self._live_finish_turn(interrupted=True)

    def live_turn_complete(self) -> None:
        self._live_finish_turn()

    def _live_finish_turn(self, interrupted: bool = False) -> None:
        lv = self._lv
        if lv["mid"] is not None:
            measured = self.live.turn_latency if self.live else None    # you stopped → her voice
            if measured is not None:
                self.live.turn_latency = None
                lat = f"{measured:.1f}s · "
            else:
                lat = f"{max(0.0, lv['t_first'] - lv['t_user']):.1f}s · " if lv["t_user"] else ""
            self.emit("ai_end", id=lv["mid"], meta=f"{lat}live{' · interrupted' if interrupted else ''}")
            if lv["edith"].strip():
                self.emit("caption", text=_caption(lv["edith"]))
        user, reply = lv["user"].strip(), lv["edith"].strip()
        if user and reply and self.brain:
            self.brain._remember_turn(user, reply)        # chat context + saved conversation
        self._live_reset_turn()
        if user and _is_stop_phrase(user) and self.conversing:
            threading.Timer(1.5, self.stop_conversation).start()   # let her say goodbye first

    def _level(self, v: float) -> None:
        if abs(v - self._last_level) > 0.03:
            self._last_level = v
            self.emit("level", v=round(v, 3))

    def _voice_turn(self, wav: bytes) -> str | None:
        """Run one spoken turn through brain.ask_voice. Returns the outcome ("done", "stop",
        "instant", "noise") or None if the one-call path isn't available."""
        import commands
        from voice import looks_like_speech
        if not looks_like_speech(wav):
            _log_voice(wav, "(ignored: noise, not speech)")
            return "noise"
        self.busy = True
        mid = self._current_mid = next(self._ids)
        speech = SentenceSpeaker(self.speaker)
        engine, parts, t0 = [""], [], time.time()
        started = [False]

        def on_transcript(text):
            _log_voice(wav, text)
            if _is_stop_phrase(text):
                self.emit("user", text=text, voice=True)
                return "stop"
            if commands.try_instant(text):
                return "instant"
            self.emit("user", text=text, voice=True)
            self.emit("caption", text=text, dim=True)
            self.emit("ai_start", id=mid)
            started[0] = True
            return None

        def on_text(d):
            parts.append(d)
            self.emit("delta", id=mid, text=d)
            speech.feed(d)

        def on_tool(name, args):
            if started[0]:
                shown = ", ".join(f"{k}={str(v)[:50]!r}" for k, v in args.items())
                self.emit("tool", id=mid, name=name, args=shown)

        try:
            res = self.brain.ask_voice(wav, on_transcript, on_text, on_tool,
                                       lambda m: self.emit("note", text=m), lambda e: engine.__setitem__(0, e))
        except Exception as e:  # noqa: BLE001
            self.busy = False
            if started[0]:
                self.emit("ai_end", id=mid, meta="")
            self.emit("note", text=f"Couldn't answer: {e}", error=True)
            self.set_phase("idle")
            return "done"
        if res is None:
            self.busy = False
            return None
        if res["outcome"] == "instant":
            self.busy = False
            self.handle(res["transcript"], voice=True)   # instant command, no AI
            return "done"
        if res["outcome"] == "done":
            if not parts and res["reply"]:
                self.emit("delta", id=mid, text=res["reply"])
                speech.feed(res["reply"])
            speech.flush()
            self.emit("ai_end", id=mid, meta=f"{time.time() - t0:.1f}s · voice · {_short_engine(engine[0])}")
            self.emit("caption", text=_caption(res["reply"]))
        self.set_phase("idle")
        self.busy = False
        return res["outcome"]

    def _converse_loop(self) -> None:
        """Listen → answer → listen again until the user says stop. Never listens while
        EDITH is talking, so she can't hear herself."""
        from voice import record_utterance
        idle_since, idle_limit = time.time(), config.IDLE_MINUTES * 60
        while self.conversing:
            # With interrupting on, she listens WHILE speaking (stricter gate), so you can cut in.
            barge = bool(config.BARGE_IN and self.speaker)
            while self.conversing and (self.busy or (not barge and self.speaker and self.speaker.busy())):
                time.sleep(0.1)
            if self.speaker and not barge:
                self.speaker.wait_until_quiet(settle=0.25)
            if not self.conversing:
                break
            self.set_phase("listening")

            def cut_in():
                if self.speaker and self.speaker.busy():
                    self.speaker.stop()           # you started talking: she stops at once
            try:
                wav = record_utterance(wait_seconds=8, silence_seconds=config.END_SILENCE,
                                       level_callback=self._level,
                                       should_stop=lambda: not self.conversing or self.busy,
                                       gate=(lambda: self.speaker.busy()) if barge else None,
                                       on_start=cut_in if barge else None)
            except Exception as e:  # noqa: BLE001
                self.emit("note", text=f"Microphone problem: {e}", error=True)
                self.stop_conversation()
                return
            self._level(0)
            if not wav:
                if idle_limit and time.time() - idle_since > idle_limit and not self.busy:
                    self.notify("I'll go quiet now. Press Ctrl+Space when you need me.")
                    self.stop_conversation()
                    return
                continue
            self.set_phase("thinking")
            # Fast path: Gemini hears the audio and answers in ONE call.
            result = self._voice_turn(wav)
            if result is not None:
                idle_since = time.time() if result != "noise" else idle_since
                if result == "stop":
                    self.stop_conversation()
                    self.set_phase("idle")
                    self.notify(f"Okay, {config.USER_NAME}. Press Ctrl+Space whenever you need me.")
                    return
                if result == "noise" and self.conversing:
                    self.set_phase("listening")
                continue
            # Fallback (offline, local brain, Gemini busy): transcribe, then answer.
            try:
                heard = self.brain.transcribe(wav).strip()
            except Exception as e:  # noqa: BLE001
                self.emit("note", text=f"Couldn't understand the audio: {e}", error=True)
                continue
            _log_voice(wav, heard)
            if not heard or not self.conversing:
                self.set_phase("listening" if self.conversing else "idle")
                continue
            idle_since = time.time()
            if _is_stop_phrase(heard):
                self.emit("user", text=heard, voice=True)
                self.stop_conversation()
                self.set_phase("idle")
                self.notify(f"Okay, {config.USER_NAME}. Press Ctrl+Space whenever you need me.")
                return
            self.handle(heard, voice=True)
        if self.phase == "listening":
            self.set_phase("idle")


UPLOADS = config.DATA_DIR / "uploads"
MAX_UPLOAD = 30 * 1024 * 1024


def _human(n: int) -> str:
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, n // 1000)} KB"


def _kind(p: Path) -> str:
    ext = p.suffix.lower()
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff"):
        return "image"
    return {".pdf": "pdf", ".docx": "word", ".doc": "word", ".xlsx": "excel", ".xls": "excel",
            ".csv": "excel", ".pptx": "slides", ".zip": "zip"}.get(ext, "file")


def _thumb(p: Path) -> str:
    """Small JPEG preview as a data URL (for chat cards)."""
    import base64
    import io
    try:
        from PIL import Image
        img = Image.open(p)
        img.thumbnail((360, 360))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=80)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:  # noqa: BLE001
        return ""


def _log_voice(wav: bytes, heard: str) -> None:
    """Keep a small log of what was heard (helps diagnose mishearing). Audio is not kept."""
    import datetime as dt
    import io
    import wave

    import numpy as np
    try:
        with wave.open(io.BytesIO(wav)) as w:
            secs = w.getnframes() / w.getframerate()
            audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
        rms = float(np.sqrt(np.mean(audio ** 2)))
        path = config.DATA_DIR / "voice_log.txt"
        lines = path.read_text(encoding="utf-8").splitlines()[-99:] if path.exists() else []
        lines.append(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} | {secs:4.1f}s | rms {rms:5.0f} | heard: {heard!r}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _short_engine(label: str) -> str:
    if "instant" in label:
        return "instant"
    if "→" in label:
        label = label.split("→", 1)[1]
    return label.replace("  [won race]", " · won race").replace("  [council lead]", " · council").strip()


def _caption(reply: str) -> str:
    text = reply.split("```")[0].strip().replace("\n", " ")
    return text if len(text) <= 160 else text[:157].rsplit(" ", 1)[0] + "…"


class Api:
    """Methods the page can call (window.pywebview.api.*)."""

    def __init__(self, controller: Controller) -> None:
        self._c = controller

    def ready(self):
        c = self._c
        if not c.ready.is_set():
            c.ready.set()
            threading.Thread(target=c.boot, daemon=True).start()
        else:
            c.push_settings()

    def send(self, text, attachments=None):
        c = self._c
        if c.busy:
            c.emit("note", text="Still working on the last request…")
            return
        paths = [str(a) for a in (attachments or []) if Path(str(a)).exists()]
        text = str(text or "")
        if text and not paths and c.live and c.live.connected:
            # In a live conversation, typed messages go to the same session (same voice, same chat).
            c._live_finish_turn()
            c._lv.update(user=text, typed=True, shown=True, t_user=time.time())
            c.emit("user", text=text, voice=False)
            c.live.clear_playback()
            c.live.send_text(text)
            return
        c.handle(text, attachments=paths)

    def set_voice_engine(self, engine):
        c = self._c
        if engine not in ("live", "classic"):
            return
        config.VOICE_ENGINE = engine
        config.save_env_value("EDITH_VOICE_ENGINE", engine)
        was = c.conversing
        if was:
            c.stop_conversation()
        if engine == "live" and config.api_key():
            from live import LiveVoice
            c._live_off = False
            c.live = c.live or LiveVoice(c)
        else:
            c._live_off = True
        c.push_settings()
        if was:
            threading.Timer(1.0, c.start_conversation).start()

    def set_speech_speed(self, speed):
        speed = min(1.5, max(1.0, float(speed)))
        config.SPEECH_SPEED = speed
        config.save_env_value("EDITH_SPEECH_SPEED", f"{speed:.2f}")
        if self._c.live:
            self._c.live.set_speed(speed)              # takes effect from her next words
        self._c.push_settings()

    def set_live_voice(self, name):
        c = self._c
        if name not in dict(LIVE_VOICES):
            return
        config.LIVE_VOICE = name
        config.save_env_value("EDITH_LIVE_VOICE", name)
        c.push_settings()
        if c.live and c.live.running:              # a new voice needs a fresh session
            c.stop_conversation()
            threading.Timer(1.0, c.start_conversation).start()
        else:
            self.preview_live_voice(name)

    def preview_live_voice(self, name):
        if name not in dict(LIVE_VOICES):
            return
        import live
        threading.Thread(target=live.preview_voice, daemon=True,
                         args=(name, f"Hi {config.USER_NAME}, I'm EDITH. This is how I sound.")).start()

    def upload(self, name, data_b64):
        """Save a file the user attached (sent from the page as base64). Returns its path."""
        import base64
        import re
        raw = base64.b64decode(data_b64.split(",", 1)[-1])
        if len(raw) > MAX_UPLOAD:
            return {"error": f"{name} is too big (max 30 MB)."}
        UPLOADS.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r'[<>:"/\\|?*]+', "_", str(name)).strip() or "file"
        p = UPLOADS / f"{time.strftime('%Y%m%d_%H%M%S')}_{safe}"
        p.write_bytes(raw)
        return {"path": str(p), "name": safe, "kind": _kind(p), "size": _human(len(raw))}

    def open_file(self, path):
        import os
        if Path(path).exists():
            os.startfile(path)

    def show_in_folder(self, path):
        import subprocess
        if Path(path).exists():
            subprocess.Popen(["explorer", "/select,", str(Path(path))])

    def toggle_talk(self):
        c = self._c
        c.stop_conversation() if c.conversing else c.start_conversation()

    def stop_speaking(self):
        if self._c.speaker:
            self._c.speaker.stop()

    def new_chat(self):
        if self._c.brain:
            self._c.brain.new_chat()

    def set_mode(self, mode):
        c = self._c
        if c.brain and not c.busy:
            c.brain.set_mode(str(mode))
        c.push_settings()

    def set_team(self, team):
        if self._c.brain:
            self._c.brain.set_team(str(team))
        self._c.push_settings()

    def set_voice(self, on):
        sp = self._c.speaker
        if sp:
            sp.enabled = bool(on)
            if not on:
                sp.stop()
        self._c.push_settings()

    def set_voice_name(self, name):
        """Choose a neural voice, remember it, and say hello in it."""
        sp = self._c.speaker
        if not sp or not hasattr(sp, "voice"):
            return
        sp.voice = str(name)
        config.save_env_value("EDITH_VOICE_NAME", sp.voice)
        self.preview_voice(sp.voice)
        self._c.push_settings()

    def preview_voice(self, name):
        sp = self._c.speaker
        if sp and hasattr(sp, "voice"):
            sp.stop()
            sp.say(f"Hi {config.USER_NAME}, this is how I sound. How can I help you today?", voice=str(name))

    def set_barge(self, on):
        config.BARGE_IN = bool(on)
        config.save_env_value("EDITH_BARGE_IN", "on" if on else "off")
        self._c.push_settings()

    def set_ack(self, on):
        config.QUICK_ACK = bool(on)
        config.save_env_value("EDITH_QUICK_ACK", "on" if on else "off")
        if on and self._c.live:
            import live
            threading.Thread(target=live.render_acks, args=(config.LIVE_VOICE,), daemon=True).start()
        self._c.push_settings()

    def set_language(self, code):
        from voice import LANG_NAME
        code = str(code)
        if code == "auto" or code in LANG_NAME:
            config.REPLY_LANGUAGE = code
            config.save_env_value("EDITH_LANGUAGE", code)
        self._c.push_settings()

    def set_permission(self, mode):
        if mode in ("full", "ask", "auto"):
            config.CONFIRM_MODE = mode
            config.save_env_value("EDITH_CONFIRM", mode)
        self._c.push_settings()

    def answer_confirm(self, cid, allow):
        ev, ans = self._c._confirms.pop(int(cid), (None, None))
        if ev:
            ans[0] = bool(allow)
            ev.set()

    def save_key(self, key):
        if key:
            config.save_env_value("GEMINI_API_KEY", str(key).strip())
        else:
            self._c.emit("note", text="No Gemini key: using other engines and local AI only.")
        self._c._key_event.set()

    def get_memory(self):
        import tools
        return tools.load_memory()

    def forget_memory(self, item):
        import tools
        facts = [f for f in tools.load_memory() if f != item]
        tools.MEMORY_FILE.write_text(json.dumps(facts, indent=2), encoding="utf-8")
        return facts

    def open_url(self, url):
        if str(url).startswith(("http://", "https://")):
            webbrowser.open(url)


def main() -> None:
    c = Controller()
    # Fit the window to the screen's usable area (display scaling makes 780px too tall on laptops).
    width, height = 1200, 780
    try:
        import ctypes
        from ctypes import wintypes
        area = wintypes.RECT()
        ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(area), 0)   # SPI_GETWORKAREA
        # This process isn't DPI-aware, so Windows already reports the work area in scaled units.
        work_w, work_h = area.right - area.left, area.bottom - area.top
        width, height = int(min(width, work_w * 0.9)), int(min(height, work_h * 0.92))
    except Exception:  # noqa: BLE001
        pass
    c.window = webview.create_window("EDITH", url=UI.as_uri(), js_api=Api(c), width=width, height=height,
                                     min_size=(760, 520), background_color="#06080f")
    threading.Thread(target=c._pump, daemon=True).start()
    webview.start(gui="edgechromium", debug=False)


if __name__ == "__main__":
    main()
