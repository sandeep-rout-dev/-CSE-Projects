"""E.D.I.T.H. - HUD window. Run:  python edith.py"""
import math
import queue
import re
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog

import config

BG, PANEL, CYAN, AMBER, GREEN, RED, DIM, TEXT = (
    "#04070c", "#0a121c", "#00e5ff", "#ffb300", "#39ff88", "#ff4d6d", "#1d3a4a", "#cfe9f2")
STATE_COLORS = {"online": CYAN, "listening": GREEN, "thinking": AMBER, "error": RED}


_STOP = re.compile(r"(ok(ay)?,? )?(edith,? )?(stop( listening| talking| the conversation)?|goodbye|good ?bye|bye"
                   r"(,? edith)?|good night|go to sleep|sleep|that'?s all( for now)?|that'?s it|"
                   r"(thank you|thanks),? that'?s all|pause( conversation)?|end( the)? conversation)"
                   r"(,? edith)?[.!]*", re.I)


_STOP_OTHER = {  # Hindi (Devanagari and romanised) and a few other languages
    "रुको", "रुक जाओ", "बस", "बस करो", "बंद करो", "अलविदा", "चुप", "चुप हो जाओ", "बाय", "ठीक है बस",
    "ruko", "ruk jao", "bas", "bas karo", "band karo", "alvida", "chup", "theek hai bas",
    "adiós", "para", "au revoir", "arrête", "tschüss", "stopp",
}


def _is_stop_phrase(text: str) -> bool:
    # Transcripts come with any punctuation ("Okay. Goodbye.", "Stop!"), so compare the words only.
    plain = re.sub(r"[.,!?;:।॥\"“”‘’()\[\]\-–—…]+", " ", text.lower())   # punctuation only (keeps Hindi vowel signs)
    plain = re.sub(r"\s+", " ", plain).strip()
    plain = re.sub(r"^(edith|एडिथ) |( edith| एडिथ)$", "", plain).strip()
    return bool(_STOP.fullmatch(plain)) or plain in _STOP_OTHER or \
        bool(re.fullmatch(r"(ok(ay)? )?(thank you |thanks )?(that'?s all|goodbye|good bye|bye|stop)( for now)?", plain))


class SentenceSpeaker:
    """Speaks a streaming reply one sentence at a time, skipping ``` code blocks."""

    def __init__(self, speaker) -> None:
        self.speaker, self.buf, self.in_code = speaker, "", False
        self.spoken = False          # has anything been spoken yet in this reply?

    def feed(self, text: str) -> None:
        if not self.speaker:
            return
        self.buf += text
        while True:
            if "```" in self.buf:
                before, _, after = self.buf.partition("```")
                if not self.in_code:
                    self._say(before)
                    self._say("I've put the code on screen.")
                self.in_code = not self.in_code
                self.buf = after
                continue
            if self.in_code:
                return
            # Sentence ends: . ! ? and Hindi danda । (followed by a space), or CJK 。！？ (no space needed).
            # A "." at the very end of the buffer might be part of "3.5", so only cut where the
            # next character has already arrived.
            ends = [i for i, ch in enumerate(self.buf)
                    if (ch in ".!?\n।॥" and i + 1 < len(self.buf) and self.buf[i + 1] in " \n")
                    or (ch in "。！？" and i + 1 < len(self.buf))]
            if not ends and not self.spoken and len(self.buf) > 60:
                # Long first sentence still coming: start talking at a comma to cut the wait.
                commas = [i for i, ch in enumerate(self.buf) if ch in ",;:，、" and 25 <= i < len(self.buf) - 1
                          and self.buf[i + 1] == " "]
                if commas:
                    ends = [commas[-1]]
            if not ends:
                return
            cut = ends[-1] + 1
            self._say(self.buf[:cut])
            self.buf = self.buf[cut:]

    def flush(self) -> None:
        if self.speaker and not self.in_code:
            self._say(self.buf)
        self.buf = ""

    def _say(self, text: str) -> None:
        text = text.strip()
        if text and any(c.isalnum() for c in text):
            self.spoken = True
            self.speaker.say(text)


class HUD:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("E.D.I.T.H.")
        self.root.configure(bg=BG)
        self.root.geometry("980x640")
        self.root.minsize(760, 520)
        self.ui_q: queue.Queue = queue.Queue()
        self.state, self.angle, self.level = "online", 0.0, 0.0
        self.busy = False
        self.conversing = False
        self._build()
        self.root.bind("<Control-space>", lambda e: self.listen())
        self.root.bind("<Escape>", lambda e: self.speaker and self.speaker.stop())
        self.root.after(30, self._pump)
        self.root.after(40, self._animate)
        self.speaker = None
        self.brain = None
        self.root.after(200, self._boot)

    # ------------------------------------------------------------ layout ---
    def _build(self) -> None:
        left = tk.Frame(self.root, bg=BG, width=330)
        left.pack(side="left", fill="y", padx=(18, 6), pady=18)
        left.pack_propagate(False)
        tk.Label(left, text="E.D.I.T.H.", fg=CYAN, bg=BG,
                 font=("Segoe UI Semibold", 26)).pack(anchor="w")
        tk.Label(left, text="EVEN DEAD, I'M THE HERO", fg=DIM, bg=BG,
                 font=("Consolas", 9)).pack(anchor="w")
        self.canvas = tk.Canvas(left, width=300, height=300, bg=BG, highlightthickness=0)
        self.canvas.pack(pady=14)
        self.status = tk.Label(left, text="BOOTING…", fg=CYAN, bg=BG, font=("Consolas", 12, "bold"))
        self.status.pack()
        self.sys_label = tk.Label(left, text="", fg=DIM, bg=BG, font=("Consolas", 9), justify="left")
        self.sys_label.pack(pady=(10, 0))
        self.engine_label = tk.Label(left, text="", fg=CYAN, bg=BG, font=("Consolas", 9, "bold"))
        self.engine_label.pack(pady=(6, 0))
        self.engines_label = tk.Label(left, text="", fg=DIM, bg=BG, font=("Consolas", 9), justify="left")
        self.engines_label.pack()
        btns = tk.Frame(left, bg=BG)
        btns.pack(side="bottom", fill="x")
        brain_row = tk.Frame(btns, bg=BG)
        brain_row.pack(fill="x", pady=3)
        self.mode_btn = self._button(brain_row, "🧠 BRAIN: AUTO", self.cycle_mode, AMBER)
        self.mode_btn.pack(side="left", expand=True, fill="x", padx=(0, 3))
        self.team_btn = self._button(brain_row, "🤝 TEAM: SMART", self.cycle_team, AMBER)
        self.team_btn.pack(side="left", expand=True, fill="x")
        self.mic_btn = self._button(btns, "🎙  TALK  (Ctrl+Space)", self.listen, GREEN)
        self.mic_btn.pack(fill="x", pady=3)
        row = tk.Frame(btns, bg=BG)
        row.pack(fill="x")
        self.voice_btn = self._button(row, "🔊 VOICE ON", self.toggle_voice, CYAN)
        self.voice_btn.pack(side="left", expand=True, fill="x", padx=(0, 3))
        self._button(row, "⟲ NEW CHAT", self.new_chat, CYAN).pack(side="left", expand=True, fill="x")

        right = tk.Frame(self.root, bg=PANEL, highlightbackground=DIM, highlightthickness=1)
        right.pack(side="left", fill="both", expand=True, padx=(6, 18), pady=18)
        self.log = tk.Text(right, bg=PANEL, fg=TEXT, wrap="word", bd=0, padx=14, pady=12,
                           font=("Segoe UI", 11), insertbackground=CYAN, state="disabled")
        self.log.pack(fill="both", expand=True)
        self.log.tag_config("you", foreground=GREEN, font=("Consolas", 10, "bold"))
        self.log.tag_config("edith", foreground=CYAN, font=("Consolas", 10, "bold"))
        self.log.tag_config("sys", foreground=AMBER, font=("Consolas", 9))
        self.log.tag_config("body", spacing3=4)
        self.log.tag_config("tool", foreground=DIM, font=("Consolas", 9))
        bar = tk.Frame(right, bg=PANEL)
        bar.pack(fill="x", padx=10, pady=10)
        self.entry = tk.Entry(bar, bg=BG, fg=TEXT, insertbackground=CYAN, relief="flat",
                              font=("Segoe UI", 12), highlightthickness=1,
                              highlightbackground=DIM, highlightcolor=CYAN)
        self.entry.pack(side="left", fill="x", expand=True, ipady=8)
        self.entry.bind("<Return>", lambda e: self.send_text())
        self._button(bar, "SEND ➤", self.send_text, CYAN).pack(side="left", padx=(8, 0))
        self.entry.focus_set()

    def _button(self, parent, text, cmd, color):
        return tk.Button(parent, text=text, command=cmd, bg=BG, fg=color, activebackground=DIM,
                         activeforeground=color, relief="flat", bd=0, font=("Consolas", 10, "bold"),
                         highlightthickness=1, highlightbackground=color, cursor="hand2", pady=8, padx=10)

    # --------------------------------------------------------- animation ---
    def _animate(self) -> None:
        c, cx, cy = self.canvas, 150, 150
        color = STATE_COLORS.get(self.state, CYAN)
        speed = {"thinking": 6, "listening": 3}.get(self.state, 1.2)
        self.angle = (self.angle + speed) % 360
        c.delete("all")
        pulse = 1 + 0.25 * self.level if self.state == "listening" else 1 + 0.03 * math.sin(self.angle / 12)
        for r, w in ((130, 1), (118, 1)):
            c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=DIM, width=w)
        for i in range(3):   # spinning segments
            start = self.angle * (1 if i % 2 == 0 else -1.4) + i * 120
            r = 124 - i * 22
            c.create_arc(cx - r, cy - r, cx + r, cy + r, start=start, extent=70,
                         style="arc", outline=color, width=3 - i * 0.5)
            c.create_arc(cx - r, cy - r, cx + r, cy + r, start=start + 180, extent=40,
                         style="arc", outline=color, width=2)
        for k in range(36):  # tick ring
            a = math.radians(k * 10 + self.angle / 3)
            r1, r2 = 138, 144 if k % 3 else 148
            c.create_line(cx + r1 * math.cos(a), cy + r1 * math.sin(a),
                          cx + r2 * math.cos(a), cy + r2 * math.sin(a), fill=DIM if k % 3 else color)
        core = 36 * pulse
        c.create_oval(cx - core - 10, cy - core - 10, cx + core + 10, cy + core + 10, outline=color, width=1)
        c.create_oval(cx - core, cy - core, cx + core, cy + core, fill=color, outline="")
        c.create_oval(cx - core * 0.55, cy - core * 0.55, cx + core * 0.55, cy + core * 0.55, fill=BG, outline="")
        self.root.after(40, self._animate)

    def set_state(self, state: str, label: str | None = None) -> None:
        self.state = state
        self.status.config(text=(label or state).upper(), fg=STATE_COLORS.get(state, CYAN))

    # ------------------------------------------------ thread-safe helpers ---
    def _pump(self) -> None:
        while True:
            try:
                fn = self.ui_q.get_nowait()
            except queue.Empty:
                break
            fn()
        self.root.after(30, self._pump)

    def ui(self, fn) -> None:
        """Run fn on the Tk thread."""
        self.ui_q.put(fn)

    def write(self, who: str, text: str) -> None:
        def _do():
            self.log.config(state="normal")
            tag = {"YOU": "you", "E.D.I.T.H.": "edith"}.get(who, "sys")
            self.log.insert("end", f"{who}\n", tag)
            self.log.insert("end", f"{text}\n", "body")
            self.log.config(state="disabled")
            self.log.see("end")
        self.ui(_do)

    def confirm_from_thread(self, message: str) -> bool:
        """Ask a yes/no question from a worker thread and wait for the answer."""
        done, answer = threading.Event(), [False]

        def _ask():
            self.root.deiconify()
            self.root.lift()
            answer[0] = messagebox.askyesno("E.D.I.T.H. needs your OK", message, parent=self.root)
            done.set()
        self.ui(_ask)
        done.wait()
        return answer[0]

    def notify_from_thread(self, message: str) -> None:
        self.write("E.D.I.T.H.", message)
        if self.speaker:
            self.speaker.say(message)
        self.ui(lambda: (self.root.deiconify(), self.root.lift(), self.root.bell()))

    # ------------------------------------------------------------ actions ---
    def _boot(self) -> None:
        if not config.api_key():
            key = simpledialog.askstring(
                "Gemini API key",
                "Paste your Google AI Studio API key.\n(Get one free at aistudio.google.com/apikey)\n"
                "It is saved only in EDITH\\.env on this PC.", parent=self.root, show="•")
            if key:
                config.save_env_value("GEMINI_API_KEY", key.strip())
            else:
                self.write("SYSTEM", "No Gemini key: running on OpenRouter/Ollama only. "
                                     "Add GEMINI_API_KEY to EDITH\\.env for the main brain.")

        import tools
        from brain import Brain
        tools.confirm = self.confirm_from_thread
        tools.notify = self.notify_from_thread
        try:
            from voice import Speaker
            self.speaker = Speaker()
            self.speaker.enabled = config.VOICE_ENABLED
            self._sync_voice_btn()
        except Exception as e:  # noqa: BLE001
            self.write("SYSTEM", f"Voice output unavailable: {e}")
        try:
            self.brain = Brain()
            tools.vision = self.brain.describe_image
        except Exception as e:  # noqa: BLE001
            self.set_state("error", "Brain offline")
            self.write("SYSTEM", f"Could not start Gemini: {e}")
            return
        self.set_state("online", "Online")
        self._sync_mode_btn()
        self._check_engines()
        import automation
        self.scheduler = automation.Scheduler(
            run=lambda instr: self.ui(lambda: self._handle(f"[Scheduled task] {instr}")),
            is_busy=lambda: self.busy)
        greeting = f"E.D.I.T.H. online. How can I help, {config.USER_NAME}?"
        self.write("E.D.I.T.H.", greeting)
        if self.speaker:
            self.speaker.say(greeting)
        self._tick_sys()
        if config.HANDS_FREE:
            self.start_conversation()        # starts listening once the greeting has been spoken
        else:
            self._sync_mic_btn()

    def _tick_sys(self) -> None:
        import psutil
        b = psutil.sensors_battery()
        bat = f"{b.percent:.0f}%{' ⚡' if b.power_plugged else ''}" if b else "n/a"
        self.sys_label.config(text=f"CPU {psutil.cpu_percent():>3.0f}%   RAM {psutil.virtual_memory().percent:>3.0f}%"
                                   f"   BAT {bat}")
        self.root.after(3000, self._tick_sys)

    def _check_engines(self) -> None:
        """Every 15 s, check which brains are reachable (in the background)."""
        def work():
            from providers import online
            is_online = online()
            if (not is_online and getattr(self, "_was_online", True)) or \
                    (self.brain.mode in ("local", "ollama") and not getattr(self, "_warmed", False)):
                self._warmed = True
                self.brain.warm_up_local()      # internet just dropped: get the local brain ready
            self._was_online = is_online
            st = self.brain.status()
            names = {"gemini": "Gemini", "qwen": "Qwen", "groq": "Groq", "openrouter": "OpenRouter",
                     "nvidia": "NVIDIA", "ollama": "Qwen", "deepseek": "DeepSeek", "lmstudio": "LMStudio"}
            p = self.brain.providers
            cloud = [k for k in p if p[k].cloud]
            local = [k for k in p if not p[k].cloud]
            line = lambda keys: "  ".join(f"{'●' if st[k] else '○'}{names.get(k, k)}" for k in keys)  # noqa: E731
            text = f"CLOUD  {line(cloud[:3])}\n       {line(cloud[3:])}\nLOCAL  {line(local)}"
            self.ui(lambda: self.engines_label.config(text=text, fg=CYAN if any(st.values()) else RED))
        threading.Thread(target=work, daemon=True).start()
        self.root.after(15000, self._check_engines)

    def cycle_mode(self) -> None:
        if not self.brain or self.busy:
            return
        from brain import MODES
        p = self.brain.providers
        modes = [m for m in MODES if m in ("auto", "cloud", "local")
                 or (m in p and (not p[m].cloud or m == "gemini" or getattr(p[m], "api_key", "")))]
        nxt = modes[(modes.index(self.brain.mode) + 1) % len(modes)]
        self.write("SYSTEM", self.brain.set_mode(nxt))
        self._sync_mode_btn()

    def _sync_mode_btn(self) -> None:
        self.mode_btn.config(text=f"🧠 BRAIN: {self.brain.mode.upper()}")
        self.team_btn.config(text=f"🤝 TEAM: {self.brain.team.upper()}")

    def cycle_team(self) -> None:
        if not self.brain or self.busy:
            return
        from brain import TEAM_MODES
        nxt = TEAM_MODES[(TEAM_MODES.index(self.brain.team) + 1) % len(TEAM_MODES)]
        msg = {"smart": "Engines race on quick questions and hold a council on deep ones.",
               "max": "Council on every reasoning and coding request: strongest answers, uses more quota.",
               "off": "One engine at a time: saves quota."}[nxt]
        self.write("SYSTEM", self.brain.set_team(nxt) + " " + msg)
        self._sync_mode_btn()

    def send_text(self) -> None:
        text = self.entry.get().strip()
        if not text or self.busy or not self.brain:
            return
        self.entry.delete(0, "end")
        self._handle(text)

    def _append(self, text: str, tag: str = "body") -> None:
        def _do():
            self.log.config(state="normal")
            self.log.insert("end", text, tag)
            self.log.config(state="disabled")
            self.log.see("end")
        self.ui(_do)

    def _handle(self, text: str) -> None:
        self.write("YOU", text)
        self.busy = True
        self.set_state("thinking", "Thinking…")
        if self.speaker:
            self.speaker.stop()
        speech = SentenceSpeaker(self.speaker)
        started = [False]

        def on_text(delta: str) -> None:
            if not started[0]:
                started[0] = True
                self._append("E.D.I.T.H.\n", "edith")
                self.ui(lambda: self.set_state("thinking", "Responding…"))
            self._append(delta)
            speech.feed(delta)

        def on_tool(name: str, args: dict) -> None:
            shown = ", ".join(f"{k}={str(v)[:60]!r}" for k, v in args.items())
            self._append(f"\n⚙ {name}({shown})\n", "tool")
            self.ui(lambda: self.set_state("thinking", name.replace("_", " ")))

        def on_status(msg: str) -> None:
            self._append(f"\n{msg}\n", "sys")

        def work():
            import time
            t0, engine = time.time(), [""]
            try:
                def on_engine(label: str) -> None:
                    engine[0] = label
                    self.ui(lambda: self.engine_label.config(text=f"⚡ {label}"))
                reply = self.brain.ask(text, on_text=on_text, on_tool=on_tool,
                                       on_status=on_status, on_engine=on_engine)
                if not started[0]:
                    self.write("E.D.I.T.H.", reply)
                    speech.feed(reply)
                else:
                    self._append("\n")
                self._append(f"⏱ {time.time() - t0:.1f}s · {engine[0]}\n\n", "tool")
                speech.flush()
                self.ui(lambda: self.set_state("online", "Online"))
            except Exception as e:  # noqa: BLE001
                self.write("SYSTEM", f"Error: {e}")
                self.ui(lambda: self.set_state("error", "Error"))
            finally:
                self.busy = False
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------- hands-free voice ---
    def listen(self) -> None:
        """Ctrl+Space / TALK button: switch conversation mode on or off."""
        if self.conversing:
            self.stop_conversation()
        else:
            self.start_conversation()

    def start_conversation(self) -> None:
        if self.conversing or not self.brain:
            return
        self.conversing = True
        self._sync_mic_btn()
        threading.Thread(target=self._converse_loop, daemon=True).start()

    def stop_conversation(self) -> None:
        self.conversing = False
        self.level = 0
        self._sync_mic_btn()
        if not self.busy:
            self.set_state("online", "Online")

    def _sync_mic_btn(self) -> None:
        def _do():
            if self.conversing:
                self.mic_btn.config(text="🎙  CONVERSATION ON  ·  Ctrl+Space to stop", fg=GREEN,
                                    highlightbackground=GREEN)
            else:
                self.mic_btn.config(text="🎙  START TALKING  (Ctrl+Space)", fg=DIM, highlightbackground=DIM)
        self.ui(_do)

    def _converse_loop(self) -> None:
        """Listen → answer → listen again, until the user says stop or switches it off.
        Waits for E.D.I.T.H. to finish speaking first, so she never hears herself."""
        import time
        from voice import record_utterance
        idle_since = time.time()
        idle_limit = config.IDLE_MINUTES * 60
        while self.conversing:
            while self.conversing and (self.busy or (self.speaker and self.speaker.busy())):
                time.sleep(0.1)
            if self.speaker:
                self.speaker.wait_until_quiet()
            if not self.conversing:
                break
            self.ui(lambda: self.set_state("listening", "Listening…"))
            try:
                wav = record_utterance(wait_seconds=8,
                                       level_callback=lambda v: setattr(self, "level", v),
                                       should_stop=lambda: not self.conversing or self.busy)
            except Exception as e:  # noqa: BLE001
                self.write("SYSTEM", f"Microphone error: {e}")
                self.ui(lambda: self.set_state("error", "Mic error"))
                self.stop_conversation()
                return
            self.level = 0
            if not wav:
                if idle_limit and time.time() - idle_since > idle_limit and not self.busy:
                    msg = "I'll go quiet now. Press Ctrl+Space when you need me."
                    self.write("E.D.I.T.H.", msg)
                    if self.speaker:
                        self.speaker.say(msg)
                    self.stop_conversation()
                    return
                continue
            self.ui(lambda: self.set_state("thinking", "Transcribing…"))
            try:
                text = self.brain.transcribe(wav).strip()
            except Exception as e:  # noqa: BLE001
                self.write("SYSTEM", f"Couldn't transcribe: {e}")
                continue
            if not text or not self.conversing:
                continue
            idle_since = time.time()
            if _is_stop_phrase(text):
                self.write("YOU", text)
                msg = f"Okay, {config.USER_NAME}. Press Ctrl+Space whenever you need me."
                self.write("E.D.I.T.H.", msg)
                if self.speaker:
                    self.speaker.say(msg)
                self.stop_conversation()
                return
            self.busy = True                      # claim now; _handle runs on the UI thread
            self.ui(lambda t=text: self._handle(t))
        self.ui(lambda: self.set_state("online", "Online") if not self.busy else None)

    def toggle_voice(self) -> None:
        if not self.speaker:
            return
        self.speaker.enabled = not self.speaker.enabled
        if not self.speaker.enabled:
            self.speaker.stop()
        self._sync_voice_btn()

    def _sync_voice_btn(self) -> None:
        on = bool(self.speaker and self.speaker.enabled)
        self.voice_btn.config(text="🔊 VOICE ON" if on else "🔇 VOICE OFF")

    def new_chat(self) -> None:
        if self.brain and not self.busy:
            self.brain.new_chat()
            self.write("SYSTEM", "New conversation started.")

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    HUD().run()
