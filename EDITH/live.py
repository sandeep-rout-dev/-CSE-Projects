"""Gemini Live voice engine: real-time spoken conversation.

Instead of record → upload → wait → synthesise → play, your speech streams to Gemini while
you talk and her voice streams back as it is generated (sped up, same pitch). EDITH detects
your turns herself, so Google starts answering the moment you stop.

  mic (16 kHz) ──► turn detector ──► Gemini Live (native audio model) ──► speed-up ──► speaker (24 kHz)
                   (your speech only)  │  tool calls ─► tools.py ─► results back
                                       └─ transcripts ─► captions, chat, memory

The session reconnects by itself (session resumption) if Google drops it, and keeps
running indefinitely thanks to context-window compression.
"""
import asyncio
import random
import re
import threading
import time
from collections import deque

import numpy as np
import sounddevice as sd

import config
import memory
import tools

LIVE_MODELS = ["gemini-2.5-flash-native-audio-latest",
               "gemini-2.5-flash-native-audio-preview-12-2025",
               "gemini-2.5-flash-native-audio-preview-09-2025"]
# Female voices of the native-audio models: (name, character)
LIVE_VOICES = [("Sulafat", "warm"), ("Aoede", "breezy, natural"), ("Despina", "smooth"), ("Kore", "firm, confident"),
               ("Leda", "youthful"), ("Callirrhoe", "easy-going"), ("Vindemiatrix", "gentle"), ("Achernar", "soft"),
               ("Zephyr", "bright")]
IN_RATE, OUT_RATE = 16000, 24000
FRAME = 640                                    # 20 ms of 16 kHz mono int16 per message
MIME = f"audio/pcm;rate={IN_RATE}"
CUSHION_BYTES = int(OUT_RATE * 0.3) * 2         # 0.3 s of her voice queued before playing
VOICED_MIN = 0.45                               # pitch strength that counts as a voice (0-1)
ECHO_GUARD = 0.7                                # s after she stops when her echo is still around


def _voicing(frame: np.ndarray) -> float:
    """How strongly a 20 ms frame repeats at a voice pitch (80-500 Hz): ~0.6-0.95 for spoken
    vowels, low for noise, hiss, taps and clicks. Normalised autocorrelation peak."""
    x = frame - frame.mean()
    e = float(np.dot(x, x))
    if e <= 0:
        return 0.0
    ac = np.correlate(x, x, "full")[len(x) - 1:]
    lo, hi = IN_RATE // 500, min(len(x) - 40, IN_RATE // 80)      # lags 32..200 samples
    seg = ac[lo:hi] / (e * (1 - np.arange(lo, hi) / len(x)))      # unbiased: longer lags overlap less
    return float(np.clip(seg.max(), 0, 1))
# How long you must be quiet before EDITH treats your sentence as finished (seconds; 0.54 by
# default). Shorter = she answers sooner; longer = she waits through longer pauses (commas,
# "umm") without cutting your sentence in two.
END_HOLD = min(1.5, max(0.3, config.END_SILENCE * 0.6))
STALL_SECONDS = 12                             # no sign of an answer this long → the session is stuck
# Google needs ~3 s to understand speech before she can answer, so EDITH reacts at once with a
# quick natural acknowledgement in her own voice (recorded once per voice into data/acks).
ACK_PHRASES = {"en": ["Mm-hm.", "Hmm.", "Okay.", "One sec.", "Let me see.", "Right."],
               "hi": ["हम्म।", "अच्छा।", "ठीक है।", "एक सेकंड।"]}
ACK_DIR = config.DATA_DIR / "acks"

VOICE_RULES = """
# Live voice conversation
You are talking out loud with {user} in real time, like a quick phone call.
- Speak briskly and energetically, at a fast natural pace, like a sharp, efficient assistant.
  No slow or drawn-out delivery, no long pauses.
- Answer FIRST. No preamble or filler ("Sure, I can help with that", "Okay so", "Great
  question"), don't repeat the question.
  One or two short sentences; go longer only when {user} asks for detail.
- When you need a tool, say ONE quick word first ("Checking." / "On it."), then call the
  tool, then give the answer in a sentence.
- Never shut down, restart, sign out or put the PC to sleep unless {user} clearly asked for
  exactly that ("shut down the laptop"). "Turn on", "start", "wake up" never mean shut down.
- Numbers, names and text {user} gives you: use exactly what was said (15 is not 50). If a
  number is unclear, ask. After a calculation or typing numbers, say the result out loud.
- When you do a task, say what you did and the result in a full sentence; don't stop after
  a couple of words.
- You can see through the webcam: camera_look ("what am I holding?", "what do you see?"),
  detect_objects / detect_faces (on the camera or an image file; the labelled picture
  appears in the chat) and live_camera (a live window with face boxes). Never name or
  identify people from their face.
- Never claim you can't know something a tool can check (time, battery, weather, files,
  web): use the tool.
- The internet: use Google Search for anything current or factual you're not sure of
  (news, scores, prices, people, events). When {user} wants something researched properly
  (comparisons, "find out about...", "look into...", reviews, how-tos), say "Let me look
  into it." and call research_web, then give the gist out loud; the full answer and
  sources appear in the chat. To open a page and keep following its links, use browse_page.
- Code, long lists and documents: say one sentence about them; they appear in the chat.
- Text in [square brackets] comes from the app (typed messages, reminders): act on it naturally.
"""


class LiveVoice:
    def __init__(self, ctl) -> None:
        self.ctl = ctl                          # app.Controller: receives transcripts, tools, state
        self.loop: asyncio.AbstractEventLoop | None = None
        self.session = None
        self.running = False
        self.connected = False
        self.handle = None                      # session-resumption handle (reconnect, same chat)
        self._buf = bytearray()                 # her voice waiting to be played
        self._lock = threading.Lock()
        self._last_play = 0.0
        self.out_level = 0.0
        self._stop_evt: asyncio.Event | None = None
        self._greeted = False
        self.failed_reason = ""
        from timestretch import Stretcher
        self.stretch = Stretcher(config.SPEECH_SPEED, OUT_RATE)   # faster speech, same pitch
        self._last_audio_in = 0.0               # when the last chunk of her voice arrived
        self.local_end = 0.0                    # when you went quiet at the end of your last turn
        self._first_audio_for = 0.0             # local_end value we already measured latency for
        self.turn_latency = None                # seconds from you stopping to her voice starting
        self.ack_lang = _ack_language("", "en")
        self._heard = ""                        # what Google heard you say this turn
        self._acks: dict = {}                   # (voice, lang) → recorded acknowledgements
        self._spk_hist = deque(maxlen=40)       # (time, level) of what she played recently
        self._last_ack = -1

    # ------------------------------------------------------------ public ---
    def start(self) -> None:
        if self.running:
            return
        self.running = True
        threading.Thread(target=lambda: asyncio.run(self._main()), daemon=True, name="edith-live").start()
        if config.QUICK_ACK:
            threading.Thread(target=render_acks, args=(config.LIVE_VOICE,), daemon=True, name="edith-acks").start()

    def stop(self) -> None:
        import traceback
        caller = " <- ".join(f"{f.name}" for f in traceback.extract_stack(limit=6)[-5:-1])
        _log(f"conversation stopped ({caller})")
        self.running = False
        self.clear_playback()
        if self.loop and self._stop_evt:
            self.loop.call_soon_threadsafe(self._stop_evt.set)

    def playing(self) -> bool:
        """She's speaking from her first word until Google says the answer is complete AND it has
        all been played. (A short gap while more audio is on its way doesn't count as finished.)"""
        with self._lock:
            return self._generating or len(self._buf) > 0 or time.time() - self._last_play < 0.25

    def clear_playback(self) -> None:
        with self._lock:
            self._buf.clear()
            self._holding, self._hold_since = True, 0.0
        self._stretch_reset = True              # the live thread resets the speed-up state itself

    _stretch_reset = False

    def _sped(self, pcm: bytes) -> bytes:
        if self._stretch_reset:
            self._stretch_reset = False
            self.stretch.reset()
        return self.stretch.process(pcm)

    def _sped_tail(self) -> bytes:
        if self._stretch_reset:
            self._stretch_reset = False
            self.stretch.reset()
            return b""
        return self.stretch.flush()

    def _queue_audio(self, pcm: bytes) -> None:
        """Speed up a chunk of her voice and queue it. The speed-up applies fully only while
        enough audio is queued: when Google delivers slowly she eases toward normal speed
        instead of running dry and breaking up."""
        with self._lock:
            queued = len(self._buf) / (2 * OUT_RATE)
        target = config.SPEECH_SPEED
        self.stretch.speed = 1.0 + (target - 1.0) * min(1.0, queued / 0.8) if target > 1 else target
        sped = self._sped(pcm)
        with self._lock:
            self._buf.extend(sped)

    def set_speed(self, speed: float) -> None:
        self.stretch.speed = float(speed)

    def _barge_in(self) -> None:
        """Stop her immediately. Gemini generates speech faster than real time, so most of
        her answer is usually already queued here (Google has nothing left to cancel):
        clear it, and drop whatever is still arriving for that old answer."""
        if self._generating:
            self._drop_old_turn = True
        self.clear_playback()
        self.ctl.live_interrupted()

    _generating = False                         # Gemini is still sending the current answer
    _drop_old_turn = False                      # ignore the rest of an answer you talked over

    def _play_ack(self) -> None:
        """React the instant you stop ("Mm-hm.", "One sec."), while Google works on the answer."""
        lang = self.ack_lang
        key = (config.LIVE_VOICE, lang)
        if key not in self._acks:
            clips = [p.read_bytes() for i in range(len(ACK_PHRASES.get(lang, [])))
                     if (p := _ack_path(config.LIVE_VOICE, lang, i)).exists()]
            if not clips:
                return                          # not recorded (yet) for this voice/language
            self._acks[key] = clips
        clips = self._acks[key]
        i = random.choice([k for k in range(len(clips)) if k != self._last_ack] or [0])
        self._last_ack = i
        from timestretch import Stretcher
        st = Stretcher(self.stretch.speed, OUT_RATE)
        out = st.process(clips[i]) + st.flush()
        with self._lock:
            if not self._buf:
                self._buf.extend(out)

    def send_text(self, text: str) -> bool:
        """A typed message (or app note) for the live conversation. False if not connected."""
        if not (self.loop and self.session and self.connected):
            return False
        asyncio.run_coroutine_threadsafe(self._send_text(text), self.loop)
        return True

    # ----------------------------------------------------------- audio io ---
    def _mic_cb(self, indata, frames, t, status) -> None:
        if self.loop and self._mic_q is not None:
            data = bytes(indata)
            self.loop.call_soon_threadsafe(self._put_mic, (time.time(), data))

    def _put_mic(self, item) -> None:
        if self._mic_q.full():
            try:
                self._mic_q.get_nowait()        # never fall behind real time
            except asyncio.QueueEmpty:
                pass
        self._mic_q.put_nowait(item)

    # Smooth playback: Google streams her voice in uneven bursts and sometimes slower than she
    # speaks it, so playing every chunk the moment it lands made her voice break up. Start (and,
    # after running dry mid-sentence, resume) only with a small cushion of audio queued.
    _spk_hist: deque = deque(maxlen=40)         # (time, level) of what she played recently
    _holding = True                             # waiting for the cushion before playing
    _hold_since = 0.0
    _underruns = 0                              # mid-answer gaps (logged per answer)

    def _spk_cb(self, outdata, frames, t, status) -> None:
        need = frames * 2
        now = time.time()
        with self._lock:
            avail = len(self._buf)
            if self._holding and avail:
                if not self._hold_since:
                    self._hold_since = now
                # go when there's a cushion, when nothing more is coming (answer complete, or a
                # local "Mm-hm"), or after waiting 0.8 s anyway
                # (a bigger cushion once delivery has proved slow in this answer)
                cushion = CUSHION_BYTES * (1 + min(2, self._underruns))
                if avail >= cushion or not self._generating or now - self._hold_since > 0.8 + 0.4 * min(2, self._underruns):
                    self._holding, self._hold_since = False, 0.0
            if self._holding:
                chunk = b""
            else:
                chunk = bytes(self._buf[:need])
                del self._buf[:need]
                if len(chunk) < need and self._generating:      # ran dry mid-answer: rebuffer
                    self._holding, self._hold_since = True, 0.0
                    self._underruns += 1
                elif not self._buf and not self._generating:
                    self._holding = True                        # next answer starts with a cushion
        if chunk:
            self._last_play = now
            a = np.frombuffer(chunk, dtype=np.int16)
            spk = float(np.sqrt(np.mean(a.astype(np.float32) ** 2)))
            self.out_level = spk / 6000
        else:
            spk, self.out_level = 0.0, 0.0
        self._spk_hist.append((now, spk))           # what she's playing, for the echo check
        if len(chunk) < need:
            chunk += bytes(need - len(chunk))
        outdata[:] = np.frombuffer(chunk, dtype=np.int16).reshape(-1, 1)

    # -------------------------------------------------------------- main ---
    async def _main(self) -> None:
        from google import genai
        from google.genai import errors, types
        self.loop = asyncio.get_running_loop()
        self._stop_evt = asyncio.Event()
        self._mic_q = asyncio.Queue(maxsize=50)
        client = genai.Client(api_key=config.api_key(), http_options=types.HttpOptions(api_version="v1beta"))
        tool_map = {f.__name__: f for f in tools.ALL_TOOLS}
        # Google's own search is built in below (fresher and faster), so EDITH's DuckDuckGo
        # search isn't offered here.
        decls = [types.FunctionDeclaration.from_callable(client=client._api_client, callable=f)
                 for f in tools.ALL_TOOLS if f.__name__ != "web_search"]
        try:
            mic = sd.InputStream(samplerate=IN_RATE, channels=1, dtype="int16", blocksize=FRAME // 2, callback=self._mic_cb)
            spk = sd.OutputStream(samplerate=OUT_RATE, channels=1, dtype="int16", blocksize=480,
                                  latency="low", callback=self._spk_cb)       # 20 ms blocks: starts playing sooner
            mic.start()
            spk.start()
        except Exception as e:  # noqa: BLE001
            self._fail(f"Microphone/speaker problem: {e}")
            return
        models = [config.LIVE_MODEL] + [m for m in LIVE_MODELS if m != config.LIVE_MODEL]
        failures = 0
        try:
            while self.running and not self._stop_evt.is_set():
                model = models[min(failures, len(models) - 1)]
                cfg = types.LiveConnectConfig(
                    response_modalities=["AUDIO"],
                    # The voice model "thinks" before some answers by default, which delays her
                    # voice by ~1 s. Off unless EDITH_LIVE_THINKING=on.
                    thinking_config=None if config.LIVE_THINKING else types.ThinkingConfig(thinking_budget=0),
                    system_instruction=self._instructions(),
                    tools=[types.Tool(google_search=types.GoogleSearch()),    # live internet answers
                           types.Tool(function_declarations=decls)],
                    speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=config.LIVE_VOICE))),
                    input_audio_transcription=types.AudioTranscriptionConfig(),
                    output_audio_transcription=types.AudioTranscriptionConfig(),
                    # Keep the session's memory small so replies stay fast however long you talk
                    # (by default it would grow to ~100k tokens before trimming). Older context is
                    # dropped here; the full history is still saved and searchable (recall_conversations).
                    context_window_compression=(types.ContextWindowCompressionConfig(
                        trigger_tokens=config.LIVE_TRIGGER_TOKENS,
                        sliding_window=types.SlidingWindow(target_tokens=config.LIVE_TRIGGER_TOKENS // 2))
                        if config.LIVE_TRIGGER_TOKENS else
                        types.ContextWindowCompressionConfig(sliding_window=types.SlidingWindow())),
                    session_resumption=types.SessionResumptionConfig(handle=self.handle),
                    # EDITH detects your turns herself (see _sender): Google answers on "activity end".
                    realtime_input_config=types.RealtimeInputConfig(
                        automatic_activity_detection=types.AutomaticActivityDetection(disabled=True)),
                )
                try:
                    async with client.aio.live.connect(model=model, config=cfg) as s:
                        self.session, self.connected, failures = s, True, 0
                        while not self._mic_q.empty():          # drop audio that piled up while connecting
                            self._mic_q.get_nowait()
                        self.ctl.live_connected(model)
                        if not self._greeted:
                            self._greeted = True
                            h = time.localtime().tm_hour
                            part = "morning" if 4 <= h < 12 else "afternoon" if h < 17 else "evening" if h < 22 else "night"
                            await self._send_text(f"[The conversation just started. It is {part} now. Greet "
                                                  f"{config.USER_NAME} in one short, warm sentence.]")
                        if self._resend:                # the turn the old session never answered
                            frames, self._resend = self._resend, None
                            await s.send_realtime_input(activity_start=types.ActivityStart())
                            for f in frames:
                                await s.send_realtime_input(audio=types.Blob(data=f, mime_type=MIME))
                            await s.send_realtime_input(activity_end=types.ActivityEnd())
                            self.local_end, self.awaiting_reply = time.time(), True
                        sender = asyncio.create_task(self._sender(s, types))
                        receiver = asyncio.create_task(self._receiver(s, types, tool_map))
                        helper = asyncio.create_task(self._housekeeping(s, types))
                        stopper = asyncio.create_task(self._stop_evt.wait())
                        done, _ = await asyncio.wait({sender, receiver, helper, stopper},
                                                     return_when=asyncio.FIRST_COMPLETED)
                        for t in (sender, receiver, helper, stopper):
                            t.cancel()
                        for t in done:
                            if t is not stopper and t.exception():
                                raise t.exception()
                except Exception as e:  # noqa: BLE001
                    self.connected, self.session = False, None
                    import traceback
                    _log(f"session error: {e!r} at {traceback.extract_tb(e.__traceback__)[-1].name}:"
                         f"{traceback.extract_tb(e.__traceback__)[-1].lineno}" if e.__traceback__ else f"session error: {e!r}")
                    if not self.running or self._stop_evt.is_set():
                        break
                    failures += 1
                    msg = str(e)
                    if "not found" in msg or "1008" in msg:
                        self.handle = None              # another model can't resume this one's session
                    if failures > len(models) + 2:
                        self._fail(f"Live voice unavailable: {msg[:160]}")
                        return
                    self.ctl.live_reconnecting(msg)
                    await asyncio.sleep(min(4, 0.5 * failures))
                    continue
                self.connected, self.session = False, None
                if self._reconnect_now:                # Google asked us to move: reconnect at once
                    self._reconnect_now = False
                    continue
        finally:
            self.connected, self.session = False, None
            self.clear_playback()
            for st in (mic, spk):
                try:
                    st.stop()
                    st.close()
                except Exception:  # noqa: BLE001
                    pass
            self.running = False
            self.ctl.live_stopped()

    _reconnect_now = False
    _mic_q = None
    _resend = None                              # your last turn's audio, to send again after a stall
    _retried = False                            # already resent the current turn once
    _reply_seen = 0.0                           # last sign Google is answering your turn
    _heard_at = 0.0                             # last time Google transcribed your words

    def _fail(self, reason: str) -> None:
        self.failed_reason = reason
        self.running = False
        self.ctl.live_failed(reason)

    def _instructions(self) -> str:
        brain = self.ctl.brain
        recent = memory.recent_turns(6)
        history = "\n".join(f"{'Boss' if t['role'] == 'user' else 'EDITH'}: {t['text'][:300]}" for t in recent)
        now = time.strftime("%I:%M %p").lstrip("0")
        return (brain._system("Gemini Live (real-time voice)") + VOICE_RULES.format(user=config.USER_NAME)
                + f"\nThe conversation started at {now} local time.\n"
                + (f"\n# Recent conversation (for continuity)\n{history}\n" if history else ""))

    async def _send_text(self, text: str) -> None:
        from google.genai import types
        if self.session:
            await self.session.send_client_content(
                turns=types.Content(role="user", parts=[types.Part(text=text)]), turn_complete=True)

    async def _sender(self, s, types) -> None:
        """EDITH decides when you are talking (manual turn-taking).

        Google only ever receives your speech, framed by "activity start/end" signals: a short
        lead-in before your first word, your words, then "end" as soon as you've been quiet for
        END_HOLD seconds. Google starts answering the instant it gets "end", instead of waiting
        for its own silence detector, and it never gets room noise or the echo of her own voice
        (continuously streamed audio made it fall seconds behind). Talking over her (much louder
        and sustained than her echo) starts a new turn, which stops her mid-sentence."""
        hold = END_HOLD
        lead = deque(maxlen=15)                 # the last 0.3 s, so your first syllable isn't cut
        recent = deque(maxlen=150)              # 3 s of quiet levels → the room's noise floor
        noise = 150.0
        talk = deque(maxlen=3)                  # "something started": 2 of 3 frames clearly above it
        barge = deque(maxlen=7)                 # talking over her: 5 of 7 voiced frames above her echo
        echo = deque(maxlen=250)                # mic level ÷ her playback level while she talks
        active, t_start, quiet_since = False, 0.0, 0.0
        cand: list = []                         # a sound being checked: is it a voice?
        cand_rms: list = []                     # its loud frames' levels
        voiced = quiet_run = 0
        pending = b""
        lag_logged = 0.0
        while True:
            stamp, chunk = await self._mic_q.get()
            pending += chunk
            age = time.time() - stamp
            if age > 0.3 and time.time() - lag_logged > 10:
                lag_logged = time.time()
                _log(f"delay: your voice reached the sender {age:.2f}s late (queue {self._mic_q.qsize()})")
            if len(pending) < FRAME:
                continue
            data, pending = pending[:FRAME], pending[FRAME:]
            a = np.frombuffer(data, dtype=np.int16).astype(np.float32)
            rms = float(np.sqrt(np.mean(a * a)))
            now = time.time()
            over_her = False
            if not active and cand:
                # Checking a sound: start your turn only once it proves to be a voice (about
                # 0.1 s of voiced, pitched sound). Fans, taps, clicks, breaths and hiss have no
                # pitch, so they're dropped instead of reaching Google as "<noise>".
                cand.append(data)
                recent.append(rms)                  # a steady new noise (fan) joins the floor
                loud = rms > max(220.0, noise * 2.5)
                if loud:
                    cand_rms.append(rms)
                if loud and _voicing(a) >= VOICED_MIN:
                    voiced += 1
                quiet_run = quiet_run + 1 if rms < max(130.0, noise * 1.4) else 0
                # a voice also rises and falls with syllables; a fan or hum stays flat
                lv = np.array(cand_rms[:25]) if len(cand_rms) > 2 else None
                varies = lv is not None and float(lv.std() / lv.mean()) >= 0.3
                if voiced < 5 or not varies:
                    if quiet_run >= 15 or len(cand) >= 45:     # 0.3 s quiet / 0.9 s undecided
                        if config.LIVE_DEBUG:
                            _log(f"[ignored a sound] {len(cand) * 0.02:.2f}s, voiced frames {voiced}")
                        lead.extend(cand)                      # (lead keeps only the last 0.3 s)
                        cand, cand_rms, voiced, quiet_run = [], [], 0, 0
                        noise = max(40.0, float(np.percentile(recent, 20)))
                    continue
            elif not active:
                # Just after she stops, her voice still echoes in the room: keep the stricter
                # "talking over her" test for a moment so the echo isn't taken for you.
                if not self.playing() and now - self._last_play > ECHO_GUARD:
                    recent.append(rms)
                    if len(recent) >= 20:
                        noise = max(40.0, float(np.percentile(recent, 20)))
                    barge.clear()
                    talk.append(rms > max(220.0, noise * 2.2))
                    self.ctl.live_level(min(1.0, rms / 2000))
                    if sum(talk) >= 2:                         # a sound: check it is a voice
                        cand = [data]
                        cand_rms = [rms] if rms > max(220.0, noise * 2.5) else []
                        voiced = int(rms > max(220.0, noise * 2.5) and _voicing(a) >= VOICED_MIN)
                        quiet_run = 0
                        talk.clear()
                    else:
                        lead.append(data)
                    continue
                talk.clear()
                # Talking over her: her own voice comes back through the mic too (that's what
                # cut her off mid-answer). Learn how loud her echo is relative to what she's
                # playing, and only count a frame as you when it's a voice clearly above that.
                spk = max((v for t_, v in list(self._spk_hist) if now - t_ < 0.25), default=0.0)
                if spk > 300:
                    echo.append(rms / spk)
                gain = float(np.percentile(echo, 90)) if len(echo) >= 25 else 1.0   # cautious until measured
                over = rms > max(600.0, noise * 3.0, spk * gain * 2.5)
                barge.append(config.BARGE_IN and over and _voicing(a) >= VOICED_MIN)
                if sum(barge) < 5:
                    lead.append(data)
                    continue
                if config.LIVE_DEBUG:
                    _log(f"[barge] mic {rms:.0f} vs her playback {spk:.0f} (echo gain {gain:.2f})")
                over_her = True
                cand = [data]
            # ---- your turn starts: the 0.3 s before the sound, the sound so far, then live audio
            if not active:
                active, t_start, quiet_since = True, now, 0.0
                self.awaiting_reply, self._heard, self._retried = False, "", False
                talk.clear()
                barge.clear()
                if over_her:
                    self._barge_in()            # you cut in: she stops now
                if config.LIVE_DEBUG:
                    _log(f"[you start] {'over her ' if over_her else ''}(generating={self._generating})")
                self._utt = list(lead) + cand
                lead.clear()
                cand, cand_rms, voiced, quiet_run = [], [], 0, 0
                await s.send_realtime_input(activity_start=types.ActivityStart())
                for f in self._utt:
                    await s.send_realtime_input(audio=types.Blob(data=f, mime_type=MIME))
                self.ctl.live_user_speaking()
                continue
            if len(self._utt) < 3000:                # keep up to 60 s, in case it must be resent
                self._utt.append(data)
            await s.send_realtime_input(audio=types.Blob(data=data, mime_type=MIME))
            self.ctl.live_level(min(1.0, rms / 2000))
            if rms > max(130.0, noise * 1.4):
                quiet_since = 0.0
            elif not quiet_since:
                quiet_since = now
            elif now - quiet_since >= hold or now - t_start > 60:
                active = False
                await s.send_realtime_input(activity_end=types.ActivityEnd())   # "your turn, EDITH"
                self.local_end, self.awaiting_reply = quiet_since, True
                self._utt_len = quiet_since - t_start
                self.ctl.live_level(0.0)
                if config.LIVE_DEBUG:
                    _log(f"[you stop] after {quiet_since - t_start:.1f}s (generating={self._generating}, "
                         f"dropping={self._drop_old_turn})")
                if config.QUICK_ACK and quiet_since - t_start >= 0.5:      # a sentence, not a click
                    self._play_ack()

    awaiting_reply = False                      # you've finished; her answer hasn't started yet

    _utt: list = []                             # your current/last turn's audio frames
    _utt_len = 0.0                              # how long you spoke (s)

    async def _housekeeping(self, s, types) -> None:
        """Every 50 ms: release the tail of her sped-up speech (the speed-up holds back ~70 ms
        waiting for more audio; e.g. after "Checking." before a tool runs nothing more comes),
        and rescue a turn Google never reacts to (a stuck session): reconnect, say it again."""
        while True:
            await asyncio.sleep(0.05)
            now = time.time()
            # Only when nothing more is coming soon (a pause before a tool runs): flushing during
            # a short delivery hiccup faded out mid-word and made her voice sound broken.
            if len(self.stretch.inbuf) and now - self._last_audio_in > (0.15 if not self._generating else 0.6):
                tail = self._sped_tail()
                with self._lock:
                    self._buf.extend(tail)
            # Stuck = nothing from her side for STALL_SECONDS; if Google has at least written down
            # what you said it is probably just slow, so give it longer before reconnecting.
            limit = STALL_SECONDS * (2 if self._heard_at > self.local_end else 1)
            if (self.awaiting_reply and self.local_end and now - self.local_end > limit
                    and self._reply_seen < self.local_end):
                if not self._retried and self._utt:
                    self._retried, self._resend, self._reconnect_now = True, list(self._utt), True
                    _log(f"no sign of an answer {STALL_SECONDS} s after you stopped: reconnecting and resending your words")
                    self.ctl.live_reconnecting("stalled")
                    return                              # → _main reconnects (same conversation)
                # Already resent once and still nothing: don't go silent. Start a fresh session
                # (the resumed one may be what is stuck; recent turns are in the instructions)
                # and ask you to say it again.
                self.awaiting_reply, self._reconnect_now, self.handle = False, True, None
                _log("still no answer after resending: fresh session, asking you to repeat")
                emit = getattr(self.ctl, "emit", None)
                if emit:
                    emit("note", text="Google didn't answer that. Please say it again.", error=True)
                return

    async def _receiver(self, s, types, tool_map) -> None:
        while True:
            async for msg in s.receive():
                if config.LIVE_DEBUG:
                    _trace(msg, self.local_end)
                if msg.session_resumption_update and msg.session_resumption_update.new_handle:
                    self.handle = msg.session_resumption_update.new_handle
                if msg.go_away:
                    self._reconnect_now = True
                    return
                sc = msg.server_content
                # Only her side counts as "answering": Google can transcribe what you said and
                # still never reply, which is exactly the stall to rescue.
                if msg.tool_call or (sc and (sc.model_turn or sc.output_transcription
                                             or sc.turn_complete or sc.interrupted)):
                    self._reply_seen = time.time()      # Google is answering your turn
                if sc and sc.input_transcription:
                    self._heard_at = time.time()        # Google got your words (maybe still slow)
                # Safety net: her answer (or an action) is starting, but what Google heard was only
                # noise or a few words of gibberish in an unexpected script → don't act on it.
                if sc and sc.input_transcription and sc.input_transcription.text:
                    heard_now = self._heard + sc.input_transcription.text
                else:
                    heard_now = self._heard
                if (self.awaiting_reply and not self._drop_old_turn and heard_now
                        and (msg.tool_call or (sc and (sc.model_turn or sc.output_transcription)))
                        and _is_noise(heard_now, self._utt_len)):
                    _log(f"ignored a turn Google heard as noise: {heard_now.strip()[:40]!r}")
                    self.awaiting_reply, self._generating, self._drop_old_turn = False, True, True
                    self.clear_playback()
                    self.ctl.live_interrupted()
                if msg.tool_call and self._drop_old_turn:
                    await s.send_tool_response(function_responses=[types.FunctionResponse(
                        id=fc.id, name=fc.name, response={"result": "Ignored: the user didn't say anything (it was noise)."})
                        for fc in msg.tool_call.function_calls or []])
                elif msg.tool_call:
                    self.awaiting_reply = False
                    for fc in msg.tool_call.function_calls or []:
                        asyncio.create_task(self._run_tool(s, types, tool_map, fc))
                if not sc:
                    continue
                if sc.interrupted:
                    self.clear_playback()
                    if not self._drop_old_turn:
                        self.ctl.live_interrupted()
                    self._generating = self._drop_old_turn = False
                if sc.input_transcription and sc.input_transcription.text:
                    self._heard += sc.input_transcription.text
                    shown = sc.input_transcription.text.replace("<noise>", "")
                    if shown.strip():
                        self.ctl.live_user_text(shown)
                    self.ack_lang = _ack_language(self._heard, self.ack_lang)
                if self._drop_old_turn:
                    if sc.turn_complete:                # the old answer has finished arriving
                        self._generating = self._drop_old_turn = False
                    continue
                if sc.output_transcription and sc.output_transcription.text:
                    self.ctl.live_edith_text(sc.output_transcription.text)
                if sc.model_turn:
                    for part in sc.model_turn.parts or []:
                        if part.inline_data and part.inline_data.data:
                            now = time.time()
                            self._generating, self._last_audio_in, self.awaiting_reply = True, now, False
                            if self.local_end and self._first_audio_for != self.local_end and now > self.local_end:
                                self._first_audio_for = self.local_end
                                self.turn_latency = now - self.local_end
                                _log(f"you stopped → her voice: {self.turn_latency:.2f}s")
                            self._queue_audio(part.inline_data.data)
                            self.ctl.live_audio()
                if sc.turn_complete:
                    self._generating = self.awaiting_reply = False
                    if self._underruns:
                        _log(f"her voice ran dry {self._underruns}x in that answer (slow delivery from Google)")
                        self._underruns = 0
                    tail = self._sped_tail()
                    with self._lock:
                        self._buf.extend(tail)
                    self.ctl.live_turn_complete()

    async def _run_tool(self, s, types, tool_map, fc) -> None:
        from providers import run_tool
        args = dict(fc.args or {})
        self.ctl.live_tool(fc.name, args)
        t0 = time.time()
        result = await asyncio.to_thread(run_tool, fc.name, args, tool_map, lambda n, a: None)
        _log(f"tool {fc.name} took {time.time() - t0:.2f}s")
        if fc.name == "research_web" and hasattr(self.ctl, "live_tool_result"):
            self.ctl.live_tool_result(fc.name, result)    # full answer + sources into the chat
        if isinstance(result, str) and len(result) > 20000:
            result = result[:20000] + "…(truncated)"
        try:
            await s.send_tool_response(function_responses=[types.FunctionResponse(
                id=fc.id, name=fc.name, response={"result": result})])
        except Exception:  # noqa: BLE001
            pass


_LOG = config.DATA_DIR / "live_log.txt"
_log_lock = threading.Lock()


def _log(line: str) -> None:
    """Timing log of real conversations (data/live_log.txt, newest 600 lines): no transcripts."""
    try:
        with _log_lock:
            old = _LOG.read_text(encoding="utf-8").splitlines()[-599:] if _LOG.exists() else []
            old.append(f"{time.strftime('%Y-%m-%d %H:%M:%S')} | {line}")
            _LOG.write_text("\n".join(old) + "\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _trace(msg, local_end: float) -> None:
    """Debug: one line per message from Google, timed from when you last stopped talking."""
    t = time.time() - local_end if local_end else 0.0
    sc = msg.server_content
    parts = []
    if msg.tool_call:
        parts.append("TOOL_CALL " + ",".join(fc.name for fc in msg.tool_call.function_calls or []))
    if sc:
        if sc.input_transcription and sc.input_transcription.text:
            parts.append(f"heard {sc.input_transcription.text!r}")
        if sc.model_turn and any(p.inline_data for p in (sc.model_turn.parts or [])):
            parts.append("audio")
        if sc.output_transcription and sc.output_transcription.text:
            parts.append(f"says {sc.output_transcription.text!r}")
        if sc.interrupted:
            parts.append("INTERRUPTED")
        if sc.generation_complete:
            parts.append("generation_complete")
        if sc.turn_complete:
            parts.append("TURN_COMPLETE")
    if msg.go_away:
        parts.append("GO_AWAY")
    if parts and parts != ["audio"]:
        _log(f"[{t:+6.2f}s] " + " | ".join(parts))


# Scripts Boss doesn't speak: a short "sentence" in one of these is Google misreading noise
# (seen: "うん 。", "ไม่ เห็น เลย", "하트 나왔어.", "близько.", "بتاع ال").
_FOREIGN_SCRIPT = re.compile(r"[぀-ヿ一-鿿가-힯฀-๿"
                             r"؀-ۿЀ-ӿ֐-׿Ͱ-Ͽ]")
_SCRIPT_LANGS = {"ja", "zh", "ko", "th", "ar", "ur", "ru", "he", "el"}


def _is_noise(heard: str, spoke_for: float) -> bool:
    """True when Google's transcript of a turn is noise, not words: "<noise>", only
    punctuation, or a short phrase in a script you don't speak."""
    text = re.sub(r"<noise>", " ", heard, flags=re.I)
    letters = re.sub(r"[\W\d_]+", "", text)
    if len(letters) < 2:
        return True
    if config.REPLY_LANGUAGE in _SCRIPT_LANGS:
        return False
    foreign = len(_FOREIGN_SCRIPT.findall(text))
    return foreign >= len(letters) * 0.5 and spoke_for < 2.5


def _ack_path(voice: str, lang: str, i: int):
    return ACK_DIR / f"{voice}-{lang}-{i}.pcm"


def _ack_language(heard: str, current: str) -> str:
    """Which acknowledgements fit: Hindi if you speak Hindi, English for English, none otherwise."""
    if config.REPLY_LANGUAGE != "auto":
        return config.REPLY_LANGUAGE if config.REPLY_LANGUAGE in ACK_PHRASES else "none"
    if re.search(r"[ऀ-ॿ]", heard):
        return "hi"
    if re.search(r"[^\x00-\x7F]", heard):
        return "none"                           # another script: Tamil, Bengali, Arabic, ...
    return "en" if re.search(r"[A-Za-z]", heard) else current


def _trim_pcm(pcm: bytes) -> bytes:
    """Cut the silence around a recorded clip, with tiny fades so it starts and ends cleanly."""
    a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    loud = np.nonzero(np.abs(a) > 500)[0]
    if not len(loud):
        return b""
    a = a[max(0, loud[0] - int(OUT_RATE * 0.03)): loud[-1] + int(OUT_RATE * 0.08)].copy()
    f = min(len(a) // 4, int(OUT_RATE * 0.006))
    if f:
        a[:f] *= np.linspace(0, 1, f)
        a[-f:] *= np.linspace(1, 0, f)
    return a.astype(np.int16).tobytes()


def render_acks(voice: str) -> None:
    """Record the quick acknowledgements once in a Live voice (data/acks), in the background."""
    todo = [(lang, i, phrase) for lang, phrases in ACK_PHRASES.items() for i, phrase in enumerate(phrases)
            if not _ack_path(voice, lang, i).exists()]
    if not todo or not config.api_key():
        return

    async def run():
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=config.api_key(), http_options=types.HttpOptions(api_version="v1beta"))
        cfg = types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))),
            output_audio_transcription=types.AudioTranscriptionConfig())
        async with client.aio.live.connect(model=config.LIVE_MODEL, config=cfg) as s:
            for lang, i, phrase in todo:
                for _attempt in range(3):
                    await s.send_client_content(turns=types.Content(role="user", parts=[types.Part(
                        text=f'Say exactly this, quickly and casually, and nothing else: "{phrase}"')]),
                        turn_complete=True)
                    pcm, said = bytearray(), ""
                    async for msg in s.receive():
                        sc = msg.server_content
                        if sc and sc.model_turn:
                            for p in sc.model_turn.parts or []:
                                if p.inline_data and p.inline_data.data:
                                    pcm.extend(p.inline_data.data)
                        if sc and sc.output_transcription and sc.output_transcription.text:
                            said += sc.output_transcription.text
                        if sc and sc.turn_complete:
                            break
                    clip = _trim_pcm(bytes(pcm))
                    # keep it only if she said just the phrase (a short clip, no extra words)
                    if 0.15 <= len(clip) / (2 * OUT_RATE) <= 1.4 and len(said.split()) <= len(phrase.split()) + 1:
                        ACK_DIR.mkdir(parents=True, exist_ok=True)
                        _ack_path(voice, lang, i).write_bytes(clip)
                        break
                    _log(f"ack {phrase!r} retry: {len(clip) / (2 * OUT_RATE):.2f}s, heard {said.strip()[:40]!r}")
    try:
        asyncio.run(run())
    except Exception as e:  # noqa: BLE001
        _log(f"acks: {str(e)[:150]}")


def preview_voice(name: str, text: str) -> None:
    """Say a sample line in one of the Live voices (blocking, ~3 s)."""
    async def run():
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=config.api_key(), http_options=types.HttpOptions(api_version="v1beta"))
        cfg = types.LiveConnectConfig(response_modalities=["AUDIO"], speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=name))))
        out = sd.RawOutputStream(samplerate=OUT_RATE, channels=1, dtype="int16")
        out.start()
        try:
            async with client.aio.live.connect(model=config.LIVE_MODEL, config=cfg) as s:
                await s.send_client_content(turns=types.Content(role="user", parts=[types.Part(
                    text=f"Say exactly this, warmly and naturally: {text}")]), turn_complete=True)
                async for msg in s.receive():
                    sc = msg.server_content
                    if sc and sc.model_turn:
                        for p in sc.model_turn.parts or []:
                            if p.inline_data and p.inline_data.data:      # play as it arrives
                                await asyncio.to_thread(out.write, p.inline_data.data)
                    if sc and sc.turn_complete:
                        break
            await asyncio.sleep(0.3)
        finally:
            out.stop()
            out.close()
    asyncio.run(run())
