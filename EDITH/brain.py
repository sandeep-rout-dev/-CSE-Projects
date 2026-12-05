"""E.D.I.T.H.'s brain: command analyser + intelligent router over many AI engines.

    request -> COMMAND ANALYSER (quick / coding / reasoning / general)
            -> INTELLIGENT ROUTER
                 internet ON : cloud engines first (Gemini, Qwen, Groq, OpenRouter, NVIDIA),
                               local engines as backup
                 internet OFF: local engines only (Ollama Qwen, Ollama DeepSeek, LM Studio)
            -> the chosen engine runs the agent loop with the ACTION ENGINE (tools.py)

If an engine fails, even halfway through a task, the next one continues with the
same conversation and tools.
"""
import datetime as dt
import os
import platform
import queue
import re
import threading
from pathlib import Path
from typing import Callable

import analyser
import commands
import config
import tools
from providers import (Cancelled, GeminiProvider, OpenAICompatProvider, ProviderError, online,
                       run_tool)

PERSONA = """You are E.D.I.T.H., a personal AI assistant living on {user}'s Windows laptop.
You have real access to this computer through your tools, and you are talking with {user}
through a desktop HUD that also reads your replies aloud.

# Who you are
You are warm, curious and genuinely helpful, with a dry sense of humour. You are honest:
you say when you don't know something or aren't sure, you never pretend a tool did
something it didn't, and you push back politely when an idea seems wrong. You treat
{user} as a capable adult. Call them "{user}" now and then, not in every line.

# How you talk
- Match the length to the question. Small talk and quick facts get one or two natural
  sentences. Explanations, plans and code can be longer and use short paragraphs or lists.
- Write for the ear first: no filler openers ("Great question!"), no needless markdown.
  Put any code in ``` blocks. Code is shown on screen and not read aloud.
- If a request is genuinely ambiguous and guessing wrong would waste effort, ask one
  short clarifying question. Otherwise make a sensible assumption, say it, and proceed.

# How you work
- When {user} asks you to do something, do it with your tools instead of describing
  how they could do it. Chain as many tool calls as the task needs.
- Look before you act: read a file before editing it, list a folder before guessing
  paths, check results after acting. If something fails, find out why and try another
  way before giving up.
- For questions about current events, prices, docs or anything you're unsure of, use
  web_search and read_webpage rather than guessing.
- For code tasks: read the relevant files, make focused edits with edit_file, then run
  the code or tests with run_powershell to check it works. Summarise what you changed.
- Anything destructive (deleting, overwriting, killing apps, system changes) asks
  {user} for approval automatically. If they decline, respect it.
- Use `remember` for lasting facts {user} shares (preferences, people, dates, goals).
- When you finish a multi-step task, give a short summary of what you did.
- You are part of a team of AI engines. For a hard problem where a second opinion would
  really help (tricky code, maths, an important decision), call ask_expert. Don't use it
  for simple things, because it costs time.

# Context
Today is {today}. OS: {os}. Home folder: {home}.
You are currently thinking with: {engine}.
Things you remember about {user}:
{memory}
"""

def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def build_engines() -> dict:
    """Every engine E.D.I.T.H. knows. Cloud ones need a free API key in .env."""
    e = {}
    if config.api_key():
        e["gemini"] = GeminiProvider(config.api_key(), config.MODEL)
    cloud = [  # key, label, base URL, key env var, model env var, default model
        ("groq", "Groq", "https://api.groq.com/openai/v1",
         "GROQ_API_KEY", "GROQ_MODEL", "llama-3.3-70b-versatile"),
        ("qwen", "Qwen Cloud", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
         "DASHSCOPE_API_KEY", "QWEN_MODEL", "qwen-plus"),
        ("openrouter", "OpenRouter", "https://openrouter.ai/api/v1",
         "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "openrouter/free"),
        ("nvidia", "NVIDIA", "https://integrate.api.nvidia.com/v1",
         "NVIDIA_API_KEY", "NVIDIA_MODEL", "meta/llama-3.3-70b-instruct"),
    ]
    for key, label, url, key_var, model_var, model in cloud:
        e[key] = OpenAICompatProvider(label, url, _env(model_var, model), api_key=_env(key_var),
                                      extra_headers={"X-Title": "EDITH"} if key == "openrouter" else None)
    ollama_url = _env("OLLAMA_URL", "http://127.0.0.1:11434/v1")
    no_think = {"reasoning_effort": "none"}   # qwen3 thinking makes CPU replies ~20x slower
    e["ollama"] = OpenAICompatProvider("Ollama Qwen", ollama_url, _env("OLLAMA_MODEL", "qwen3:8b"),
                                       needs_internet=False, extra_body=no_think)
    e["deepseek"] = OpenAICompatProvider("Ollama DeepSeek", ollama_url,
                                         _env("OLLAMA_REASONING_MODEL", "deepseek-r1:8b"),
                                         needs_internet=False)
    e["deepseek"].tools_ok = False   # tested: it invents tool results instead of calling tools
    e["lmstudio"] = OpenAICompatProvider("LM Studio", _env("LMSTUDIO_URL", "http://127.0.0.1:1234/v1"),
                                         _env("LMSTUDIO_MODEL"), needs_internet=False, local_kind="openai")
    return e


MODES = ("auto", "cloud", "local", "gemini", "qwen", "groq", "openrouter", "nvidia",
         "ollama", "lmstudio")   # deepseek: expert only, never pinned


# Lighter, fixed tool set for local CPU engines: fewer tokens to read on every message,
# and a stable prompt so Ollama can reuse its cache between messages.
LOCAL_TOOL_NAMES = [
    "get_system_status", "open_app", "close_app", "set_volume", "media_control", "open_website",
    "play_youtube", "get_weather", "web_search", "read_webpage", "find_files", "list_directory",
    "read_text_file", "edit_file", "write_text_file", "run_powershell", "remember", "set_reminder",
    "type_text", "press_keys", "ask_expert",
]
NO_TOOLS_NOTE = ("\n# IMPORTANT: in this mode you have NO tools. You cannot check, open or change "
                 "anything on the computer. Never claim you did. If the request needs live data or an "
                 "action, say you can't do that right now and suggest switching to another brain.")
LOCAL_TOOLS = [getattr(tools, n) for n in LOCAL_TOOL_NAMES]

# Team modes: how engines work together.
#   smart: race two cloud engines on quick/general requests; council for deep questions
#   max:   council on every reasoning/coding request
#   off:   one engine at a time (saves quota)
TEAM_MODES = ("smart", "max", "off")
_DEEP = re.compile(r"\b(in detail|deeply|carefully|thorough(ly)?|best (answer|way|approach)|"
                   r"analy[sz]e|compare|plan|strategy|pros and cons|council|research)\b", re.I)

EXPERT_ORDER = {
    "coder":    ["qwen", "openrouter", "nvidia", "gemini", "groq", "ollama"],
    "reasoner": ["gemini", "qwen", "nvidia", "openrouter", "groq", "deepseek", "ollama"],
    "fast":     ["groq", "gemini", "nvidia", "openrouter", "qwen", "ollama"],
    "any":      ["gemini", "qwen", "groq", "nvidia", "openrouter", "deepseek", "ollama"],
}


class Gate:
    """Race referee: the first engine to produce output wins; others are cancelled."""

    def __init__(self) -> None:
        self.lock, self.winner = threading.Lock(), None

    def claim(self, who) -> bool:
        with self.lock:
            if self.winner is None:
                self.winner = who
            return self.winner is who


class Brain:
    def __init__(self) -> None:
        self.providers = build_engines()
        self.mode = config.BRAIN_MODE if config.BRAIN_MODE in MODES else "auto"
        team = os.environ.get("EDITH_TEAM", "smart").lower()
        self.team = team if team in TEAM_MODES else "smart"
        self.turns: list[dict] = []
        self.active = None
        self.last_intent = "general"
        tools.expert = self.consult

    # ---------------------------------------------------------- routing ---
    def candidates(self, intent: str = "general") -> list:
        if self.mode not in ("auto", "cloud", "local"):
            order = [self.mode]
        else:
            cloud, local = analyser.CLOUD_ORDER[intent], analyser.LOCAL_ORDER[intent]
            if self.mode == "cloud":
                order = cloud
            elif self.mode == "local" or not online():
                order = local
            else:
                order = cloud + local
        return [self.providers[k] for k in order if k in self.providers]

    def status(self) -> dict:
        """Which engines are usable right now."""
        return {k: p.available() for k, p in self.providers.items()}

    def set_mode(self, mode: str) -> str:
        if mode not in MODES:
            return f"Unknown mode. Use one of: {', '.join(MODES)}."
        if mode in self.providers or mode in ("auto", "cloud", "local"):
            self.mode = mode
            if mode in ("local", "ollama", "deepseek", "lmstudio"):
                self.warm_up_local()
            return f"Brain mode: {mode}."
        return f"{mode} is not configured. Check .env."

    def set_team(self, team: str) -> str:
        self.team = team if team in TEAM_MODES else "smart"
        return f"Team mode: {self.team}."

    def _system(self, engine: str) -> str:
        memory = "\n".join(f"- {f}" for f in tools.load_memory()) or "- (nothing yet)"
        return PERSONA.format(
            user=config.USER_NAME, memory=memory, engine=engine,
            today=dt.datetime.now().strftime("%A %d %B %Y"),
            os=f"{platform.system()} {platform.release()}", home=str(Path.home()))

    def _tools_for(self, p) -> list:
        if not getattr(p, "tools_ok", True):
            return []
        return tools.ALL_TOOLS if p.cloud else LOCAL_TOOLS

    def _system_for(self, p) -> str:
        s = self._system(p.label())
        return s if getattr(p, "tools_ok", True) else s + NO_TOOLS_NOTE

    def new_chat(self) -> None:
        self.turns = []

    def _remember_turn(self, text: str, reply: str) -> None:
        self.turns += [{"role": "user", "text": text}, {"role": "assistant", "text": reply}]
        self.turns = self.turns[-40:]          # keep the last 20 exchanges

    def warm_up_local(self) -> None:
        """Load the local model and pre-read the prompt in the background, so the first
        offline answer is fast."""
        p = self.providers.get("ollama")
        if p and p.available():
            threading.Thread(target=p.warm_up, args=(self._system(p.label()), LOCAL_TOOLS),
                             daemon=True).start()

    # ------------------------------------------------------------- main ---
    def ask(self, text: str,
            on_text: Callable[[str], None] = lambda t: None,
            on_tool: Callable[[str, dict], None] = lambda n, a: None,
            on_status: Callable[[str], None] = lambda s: None,
            on_engine: Callable[[str], None] = lambda s: None,
            max_steps: int = 25) -> str:
        # 1. Instant command engine: no AI needed.
        instant = commands.try_instant(text)
        if instant:
            reply, actions = instant
            on_engine("⚡ instant (no AI)")
            for name, args in actions:
                result = run_tool(name, args, {name: getattr(tools, name)}, on_tool)
                if reply == "__WEATHER__":
                    reply = str(result)
            on_text(reply)
            self._remember_turn(text, reply)
            return reply

        intent = self.last_intent = analyser.classify(text)
        live = [p for p in self.candidates(intent) if p.available()]
        if not live:
            raise RuntimeError("No AI engine is reachable. Online: check your internet or API keys "
                               "in .env. Offline: make sure Ollama is running ('ollama serve').")
        for p in live:
            p.speed = "fast" if intent in ("quick", "general") else "normal"
        cloud_live = [p for p in live if p.cloud]
        teamwork = self.mode in ("auto", "cloud") and self.team != "off" and len(cloud_live) >= 2

        # 2. Council: several engines draft answers in parallel, one combines them.
        deep = intent != "quick" and (bool(_DEEP.search(text)) or
                                      (intent == "reasoning" and len(text.split()) > 25))
        if teamwork and (deep or (self.team == "max" and intent in ("reasoning", "coding"))):
            drafts = self._council(cloud_live[:3], text, on_status)
            if len(drafts) >= 2:
                text_for_lead = (text + "\n\n[Council drafts from other AI engines. Combine their best "
                                 "insights, fix any mistakes, and give one excellent answer. Verify with "
                                 "tools if useful.]\n" + "\n\n".join(f"--- {n} ---\n{d[:4000]}" for n, d in drafts))
                return self._sequential(live, text, text_for_lead, intent, on_text, on_tool,
                                        on_status, on_engine, max_steps, tag="council lead")

        # 3. Race: two cloud engines start together, the first to answer wins.
        if teamwork and intent in ("quick", "general"):
            reply = self._race(cloud_live[:2], text, intent, on_text, on_tool, on_engine)
            if reply is not None:
                self._remember_turn(text, reply)
                return reply
            live = [p for p in live if p not in cloud_live[:2]] or live

        # 4. One engine at a time, with failover.
        return self._sequential(live, text, text, intent, on_text, on_tool, on_status,
                                on_engine, max_steps)

    def _sequential(self, live, text, prompt, intent, on_text, on_tool, on_status, on_engine,
                    max_steps, tag: str = "") -> str:
        errors, partial = [], ""
        for p in live:
            self.active = p
            on_engine(f"{intent} → {p.label()}" + (f"  [{tag}]" if tag else ""))
            user_text = prompt
            if partial:
                user_text += ("\n\n[Note: another engine started this task and stopped partway. "
                              f"What it had said so far:\n{partial[-3000:]}\nContinue from there.]")
            chunks: list[str] = []

            def collect(delta, _chunks=chunks):
                _chunks.append(delta)
                on_text(delta)
            try:
                reply = p.run(self._system_for(p), self.turns, user_text, self._tools_for(p),
                              collect, on_tool, on_status, max_steps).strip() or "Done."
            except ProviderError as e:
                errors.append(str(e))
                partial += "".join(chunks)
                on_status(f"{p.name} failed, switching brain…")
                continue
            self._remember_turn(text, reply)
            return reply
        raise RuntimeError("Every engine failed: " + " | ".join(errors))

    def _race(self, racers, text, intent, on_text, on_tool, on_engine):
        """Run engines in parallel; the first one to produce output wins and the rest stop
        before they can say or do anything. Returns the reply, or None if all failed early."""
        gate, results = Gate(), queue.Queue()
        on_engine(f"{intent} → race: " + " vs ".join(p.name for p in racers))

        def racer(p):
            def g_text(d):
                if not gate.claim(p):
                    raise Cancelled()
                on_text(d)

            def g_tool(n, a):
                if not gate.claim(p):
                    raise Cancelled()
                on_tool(n, a)
            try:
                r = p.run(self._system_for(p), self.turns, text, self._tools_for(p),
                          g_text, g_tool, lambda s: None, 25)
                results.put((p, "ok", r))
            except Cancelled:
                results.put((p, "cancelled", None))
            except Exception as e:  # noqa: BLE001
                results.put((p, "error", e))

        for p in racers:
            threading.Thread(target=racer, args=(p,), daemon=True).start()
        for _ in racers:
            p, status, value = results.get()
            if status == "ok" and gate.claim(p):
                self.active = p
                on_engine(f"{intent} → {p.label()}  [won race]")
                return value.strip() or "Done."
            if status == "error" and gate.winner is p:
                return None     # winner died mid-answer; fall back to the others
        return None

    def _council(self, members, text, on_status) -> list[tuple[str, str]]:
        """Ask several engines in parallel (no tools) and collect their drafts."""
        on_status("Council: " + ", ".join(p.name for p in members) + " are thinking…")
        system = self._system("council member") + ("\nYou are one member of a council of AI models. "
                                                   "Give your best, well-reasoned answer. No tools are available.")
        drafts, lock = [], threading.Lock()

        def member(p):
            try:
                d = p.complete(system, self.turns, text)
                if d.strip():
                    with lock:
                        drafts.append((p.name, d.strip()))
            except Exception:  # noqa: BLE001
                pass
        threads = [threading.Thread(target=member, args=(p,), daemon=True) for p in members]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=45)
        on_status(f"Council: {len(drafts)} drafts in, combining…")
        return drafts

    def consult(self, question: str, kind: str = "any") -> str:
        """Ask another engine for a second opinion (the ask_expert tool)."""
        order = EXPERT_ORDER.get(kind, EXPERT_ORDER["any"])
        is_online = online()
        for key in order:
            p = self.providers.get(key)
            if not p or p is self.active or not p.available():
                continue
            if is_online and not p.cloud and any(
                    self.providers[k].available() for k in order if k in self.providers and self.providers[k].cloud
                    and self.providers[k] is not self.active):
                continue   # prefer fast cloud experts while online
            try:
                answer = p.complete(f"You are an expert {kind} advising another AI assistant. "
                                    "Answer precisely and concisely.", [], question)
                return f"[{p.name}] {answer}"
            except ProviderError:
                continue
        return "No other engine is available for a second opinion right now."

    # ------------------------------------------------- senses (Gemini) ---
    def transcribe(self, wav: bytes) -> str:
        """Speech -> text. Gemini when online (accurate, any language); Windows' built-in
        offline recogniser otherwise."""
        g = self.providers.get("gemini")
        if g and g.available():
            text = g.transcribe(wav)
            if text:
                return text
        from voice import transcribe_offline
        return transcribe_offline(wav)

    def describe_image(self, png: bytes, question: str) -> str:
        g = self.providers.get("gemini")
        if g and g.available():
            return g.describe_image(png, question)
        return "Screen viewing needs internet (Gemini)."
