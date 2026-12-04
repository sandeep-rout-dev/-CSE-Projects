"""E.D.I.T.H. - HUD window. Run:  python edith.py"""
import math
import queue
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog

import config

BG, PANEL, CYAN, AMBER, GREEN, RED, DIM, TEXT = (
    "#04070c", "#0a121c", "#00e5ff", "#ffb300", "#39ff88", "#ff4d6d", "#1d3a4a", "#cfe9f2")
STATE_COLORS = {"online": CYAN, "listening": GREEN, "thinking": AMBER, "error": RED}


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
        btns = tk.Frame(left, bg=BG)
        btns.pack(side="bottom", fill="x")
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
        self.log.tag_config("body", spacing3=10)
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
            if not key:
                self.set_state("error", "No API key")
                self.write("SYSTEM", "No API key. Add GEMINI_API_KEY to EDITH\\.env and restart.")
                return
            config.save_env_value("GEMINI_API_KEY", key.strip())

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
        except Exception as e:  # noqa: BLE001
            self.set_state("error", "Brain offline")
            self.write("SYSTEM", f"Could not start Gemini: {e}")
            return
        self.set_state("online", "Online")
        greeting = f"E.D.I.T.H. online. How can I help, {config.USER_NAME}?"
        self.write("E.D.I.T.H.", greeting)
        if self.speaker:
            self.speaker.say(greeting)
        self._tick_sys()

    def _tick_sys(self) -> None:
        import psutil
        b = psutil.sensors_battery()
        bat = f"{b.percent:.0f}%{' ⚡' if b.power_plugged else ''}" if b else "n/a"
        self.sys_label.config(text=f"CPU {psutil.cpu_percent():>3.0f}%   RAM {psutil.virtual_memory().percent:>3.0f}%"
                                   f"   BAT {bat}\nMODEL {config.MODEL}")
        self.root.after(3000, self._tick_sys)

    def send_text(self) -> None:
        text = self.entry.get().strip()
        if not text or self.busy or not self.brain:
            return
        self.entry.delete(0, "end")
        self._handle(text)

    def _handle(self, text: str) -> None:
        self.write("YOU", text)
        self.busy = True
        self.set_state("thinking", "Thinking…")
        if self.speaker:
            self.speaker.stop()

        def work():
            try:
                reply = self.brain.ask(text)
                self.write("E.D.I.T.H.", reply)
                if self.speaker:
                    self.speaker.say(reply)
                self.ui(lambda: self.set_state("online", "Online"))
            except Exception as e:  # noqa: BLE001
                self.write("SYSTEM", f"Error: {e}")
                self.ui(lambda: self.set_state("error", "Error"))
            finally:
                self.busy = False
        threading.Thread(target=work, daemon=True).start()

    def listen(self) -> None:
        if self.busy or not self.brain:
            return
        self.busy = True
        if self.speaker:
            self.speaker.stop()
        self.set_state("listening", "Listening…")

        def work():
            try:
                from voice import record_utterance
                wav = record_utterance(level_callback=lambda v: setattr(self, "level", v))
                self.level = 0
                if not wav:
                    self.ui(lambda: self.set_state("online", "Didn't hear anything"))
                    self.busy = False
                    return
                self.ui(lambda: self.set_state("thinking", "Transcribing…"))
                text = self.brain.transcribe(wav)
                self.busy = False
                if text:
                    self.ui(lambda: self._handle(text))
                else:
                    self.ui(lambda: self.set_state("online", "Didn't catch that"))
            except Exception as e:  # noqa: BLE001
                self.busy = False
                self.write("SYSTEM", f"Microphone error: {e}")
                self.ui(lambda: self.set_state("error", "Mic error"))
        threading.Thread(target=work, daemon=True).start()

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
