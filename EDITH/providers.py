"""The AI engines E.D.I.T.H. can think with, behind one interface.

Every provider runs the same agent loop for one user turn: stream text, call
tools, feed results back, repeat. The conversation itself is kept by the router
as plain text turns, so any provider can pick up where another left off.

  GeminiProvider      - Google AI Studio (online, main brain)
  OpenAICompatProvider - OpenRouter (online backup) and Ollama (offline, local)
"""
import inspect
import json
import socket
import types as pytypes
import typing
import urllib.error
import urllib.request
from typing import Callable

import config
import tools

Turn = dict  # {"role": "user" | "assistant", "text": str}


class ProviderError(Exception):
    """This provider can't answer right now; the router should try the next one."""


class Cancelled(Exception):
    """Another engine won the race; stop quietly."""


_LOG_LOCK = __import__("threading").Lock()


def _log_action(name: str, args: dict, result) -> None:
    """Append every action EDITH takes to data/actions_log.txt (newest 2000 kept)."""
    import datetime as dt
    try:
        shown = ", ".join(f"{k}={str(v)[:120]!r}" for k, v in args.items())
        line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} | {name}({shown}) -> {str(result)[:160]!r}"
        path = config.DATA_DIR / "actions_log.txt"
        with _LOG_LOCK:
            lines = path.read_text(encoding="utf-8").splitlines()[-1999:] if path.exists() else []
            lines.append(line.replace("\n", " "))
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def run_tool(name: str, args: dict, tool_map: dict, on_tool) -> object:
    on_tool(name, args)
    fn = tool_map.get(name)
    if fn is None:
        return f"Unknown tool {name}"
    try:
        result = fn(**args)
    except Exception as e:  # noqa: BLE001
        result = f"Tool error: {type(e).__name__}: {e}"
    _log_action(name, args, result)
    return result


_online_cache = [0.0, False]


def online(host: str = "8.8.8.8", port: int = 53, timeout: float = 1.5) -> bool:
    """Is the internet reachable? Cached for 10 seconds."""
    import time
    if time.time() - _online_cache[0] < 10:
        return _online_cache[1]
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        ok = True
    except OSError:
        ok = False
    _online_cache[:] = [time.time(), ok]
    return ok


# ------------------------------------------------------------------ Gemini ---

class _QuotaBook:
    """Remembers which models ran out of free quota and when they come back, so E.D.I.T.H.
    doesn't waste seconds re-trying them after a restart. Behaves like a set of names."""

    def __init__(self) -> None:
        import config
        self.file = config.DATA_DIR / "quota.json"
        try:
            self.until = json.loads(self.file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            self.until = {}

    def __contains__(self, model: str) -> bool:
        import time
        return self.until.get(model, 0) > time.time()

    def __len__(self) -> int:
        import time
        return sum(1 for v in self.until.values() if v > time.time())

    def add(self, model: str, error_text: str = "") -> None:
        import re
        import time
        m = re.search(r"retryDelay'?:\s*'(\d+)s", error_text) or re.search(r"retry in (\d+)s", error_text)
        wait = int(m.group(1)) if m else 6 * 3600
        self.until[model] = time.time() + wait
        try:
            self.file.write_text(json.dumps(self.until), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

class GeminiProvider:
    name = "Gemini"
    cloud = True

    # Each model has its own free daily quota, so rotating through them multiplies it.
    MODELS_FALLBACK = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite",
                       "gemini-3.8-flash", "gemini-3.7-flash"]
    RETRYABLE = {429, 500, 503, 504}

    def __init__(self, api_key: str, model: str) -> None:
        from google import genai
        from google.genai import types
        self.types = types
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
            timeout=45_000, retry_options=types.HttpRetryOptions(attempts=1)))
        self.models = [model] + [m for m in self.MODELS_FALLBACK if m != model]
        self.model = model
        self.exhausted = _QuotaBook()       # models out of daily quota (remembered across restarts)
        self.speed = "normal"               # "fast" = think less (quick/general requests)

    def available(self) -> bool:
        return len(self.exhausted) < len(self.models) and online()

    def label(self) -> str:
        return f"Gemini · {self.model}"

    def _history(self, turns: list[Turn]):
        t = self.types
        return [t.Content(role="user" if x["role"] == "user" else "model",
                          parts=[t.Part(text=x["text"])]) for x in turns]

    def _attachment_parts(self, paths) -> list:
        """Images and PDFs as inline parts, so Gemini sees them directly (other files are read
        with tools). Big images are shrunk; very large PDFs are left to the tools."""
        from pathlib import Path
        t, parts = self.types, []
        for a in paths:
            p, ext = Path(a), Path(a).suffix.lower()
            try:
                if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
                    import io
                    from PIL import Image
                    img = Image.open(p)
                    img.thumbnail((2000, 2000))
                    buf = io.BytesIO()
                    img.convert("RGB").save(buf, format="JPEG", quality=88)
                    parts.append(t.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg"))
                elif ext == ".pdf" and p.stat().st_size <= 15_000_000:
                    parts.append(t.Part.from_bytes(data=p.read_bytes(), mime_type="application/pdf"))
                elif ext in (".wav", ".mp3"):          # a spoken message: Gemini listens to it directly
                    parts.append(t.Part.from_bytes(data=p.read_bytes(),
                                                   mime_type="audio/wav" if ext == ".wav" else "audio/mp3"))
            except Exception:  # noqa: BLE001
                continue
        return parts

    def run(self, system, turns, user_text, tool_list, on_text, on_tool, on_status, max_steps,
            attachments=None) -> str:
        from google.genai import errors
        t = self.types
        tool_map = {f.__name__: f for f in tool_list}
        carried = ""   # what an earlier model already said/did, if it died mid-task
        for model in [m for m in self.models if m not in self.exhausted]:
            self.model = model
            chat = self.client.chats.create(model=model, history=self._history(turns), config=t.GenerateContentConfig(
                system_instruction=system, tools=tool_list,
                thinking_config=t.ThinkingConfig(thinking_level="low") if self.speed == "fast" else None,
                automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True)))
            message = user_text
            if carried:
                message += ("\n\n[Note: you started this task with another model that stopped partway. "
                            f"Progress so far:\n{carried[-3000:]}\nContinue from there; don't repeat finished steps.]")
            if attachments:
                message = [message] + self._attachment_parts(attachments)
            full, produced = "", False
            try:
                for _ in range(max_steps):
                    text, calls = "", []
                    for chunk in chat.send_message_stream(message):
                        for cand in chunk.candidates or []:
                            for part in (cand.content.parts if cand.content else None) or []:
                                if part.thought:
                                    continue
                                if part.text:
                                    text += part.text
                                    produced = True
                                    on_text(part.text)
                                if part.function_call:
                                    calls.append(part.function_call)
                    full += text
                    if not calls:
                        return full
                    produced = True
                    message = []
                    for c in calls:
                        result = run_tool(c.name, dict(c.args or {}), tool_map, on_tool)
                        carried += f"\n- ran {c.name}({dict(c.args or {})}) -> {str(result)[:300]}"
                        message.append(t.Part.from_function_response(name=c.name, response={"result": result}))
                    if text and not text.endswith("\n"):
                        full += "\n"
                        on_text("\n")
                return full + "\n(Stopped after many steps. Say 'continue' to keep going.)"
            except errors.APIError as e:
                if e.code == 404 or (e.code == 429 and "per day" in str(e).lower()):
                    self.exhausted.add(model, str(e))   # gone or out of quota until tomorrow
                if e.code in self.RETRYABLE or e.code == 404:
                    carried += full
                    on_status(f"{model} unavailable ({e.code}), trying another Gemini model…")
                    continue
                raise ProviderError(f"Gemini error: {e}") from e
            except (TimeoutError, OSError) as e:
                raise ProviderError(f"Gemini unreachable: {e}") from e
        raise ProviderError("All Gemini models are busy.")

    def complete(self, system: str, turns: list[Turn], text: str) -> str:
        """One plain answer, no tools (used by the council and expert consults)."""
        from google.genai import errors
        t = self.types
        for model in [m for m in self.models if m not in self.exhausted]:
            try:
                r = self.client.models.generate_content(
                    model=model, contents=self._history(turns) + [t.Content(role="user", parts=[t.Part(text=text)])],
                    config=t.GenerateContentConfig(system_instruction=system))
                return r.text or ""
            except errors.APIError as e:
                if e.code == 404 or (e.code == 429 and "per day" in str(e).lower()):
                    self.exhausted.add(model, str(e))
                if e.code in self.RETRYABLE or e.code == 404:
                    continue
                raise ProviderError(str(e)) from e
            except (TimeoutError, OSError) as e:
                raise ProviderError(str(e)) from e
        raise ProviderError("All Gemini models are busy.")

    # Extras only Gemini offers (speech + vision).
    def transcribe(self, wav: bytes) -> str:
        from google.genai import errors
        t = self.types
        # Lite models first: transcription is easy, and this keeps the main model's quota for thinking.
        order = sorted(self.models, key=lambda m: 0 if "lite" in m else 1)
        for model in [m for m in order if m not in self.exhausted]:
            try:
                r = self.client.models.generate_content(
                    model=model,
                    contents=[t.Part.from_bytes(data=wav, mime_type="audio/wav"),
                              "Transcribe this voice command to a desktop assistant called EDITH, word for "
                              f"word. About the speaker: {config.SPEECH_HINT} "
                              "Write it in the language actually spoken, in that language's own script: "
                              "English in English, Hindi in Devanagari (हिन्दी), Odia in Odia script, Bengali in "
                              "Bengali script, and so on. If Hindi and English are mixed, write the Hindi words "
                              "in Devanagari and the English words (app names, technical terms) in English. "
                              "Only use a language that is clearly spoken; never guess an unrelated one. Do not "
                              "translate, summarise or answer it. Common words: EDITH, YouTube, Chrome, VS Code, "
                              "Bhubaneswar. Return only the transcript. If there is no clear speech, return nothing."],
                    config=t.GenerateContentConfig(thinking_config=t.ThinkingConfig(thinking_level="low")))
                return (r.text or "").strip().strip('"')
            except errors.APIError as e:
                if e.code == 404 or (e.code == 429 and "per day" in str(e).lower()):
                    self.exhausted.add(model, str(e))
                continue
            except Exception:  # noqa: BLE001
                continue
        return ""

    def describe_image(self, png: bytes, question: str) -> str:
        r = self.client.models.generate_content(model=self.model, contents=[
            self.types.Part.from_bytes(data=png, mime_type="image/png"), question])
        return r.text or ""


# ---------------------------------------- OpenAI-compatible (OpenRouter, Ollama) ---

_JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean",
               list: "array", dict: "object"}


def _json_type(annotation) -> dict:
    origin = typing.get_origin(annotation) or annotation
    if origin in (typing.Union, pytypes.UnionType):
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        return _json_type(args[0]) if args else {"type": "string"}
    schema = {"type": _JSON_TYPES.get(origin, "string")}
    if schema["type"] == "array":
        schema["items"] = {"type": "string"}
    return schema


def openai_tool_schema(fn) -> dict:
    sig = inspect.signature(fn)
    hints = typing.get_type_hints(fn)
    props, required = {}, []
    for name, p in sig.parameters.items():
        props[name] = _json_type(hints.get(name, str))
        if p.default is inspect.Parameter.empty:
            required.append(name)
    return {"type": "function", "function": {
        "name": fn.__name__,
        "description": inspect.getdoc(fn) or fn.__name__,
        "parameters": {"type": "object", "properties": props, "required": required}}}


class OpenAICompatProvider:
    """Any server speaking the OpenAI chat-completions API with tool calling."""

    def __init__(self, name: str, base_url: str, model: str, api_key: str = "",
                 needs_internet: bool = True, extra_headers: dict | None = None,
                 extra_body: dict | None = None, local_kind: str = "ollama") -> None:
        self.name, self.base_url, self.model = name, base_url.rstrip("/"), model
        self.api_key, self.needs_internet = api_key, needs_internet
        self.cloud = needs_internet
        self.extra_headers = extra_headers or {}
        self.extra_body = extra_body or {}
        self.local_kind = local_kind      # "ollama" (check /api/tags) or "openai" (check /v1/models)
        self.speed = "normal"
        self._avail = (0.0, False)        # cached local check, so routing stays instant

    def label(self) -> str:
        return f"{self.name} · {self.model or 'auto'}"

    def available(self) -> bool:
        if self.needs_internet:
            return bool(self.api_key) and online()
        import threading
        import time
        age = time.time() - self._avail[0]
        if self._avail[0] == 0:                 # very first check: do it now (fast on 127.0.0.1)
            self._avail = (time.time(), self._check_local())
        elif age > 15 and not getattr(self, "_refreshing", False):
            self._refreshing = True             # stale: refresh in the background, answer instantly

            def refresh():
                self._avail = (time.time(), self._check_local())
                self._refreshing = False
            threading.Thread(target=refresh, daemon=True).start()
        return self._avail[1]

    def _check_local(self) -> bool:
        try:  # local server: is it up and is the model there?
            if self.local_kind == "ollama":
                with urllib.request.urlopen(self.base_url.replace("/v1", "") + "/api/tags", timeout=1) as r:
                    names = [m["name"] for m in json.load(r).get("models", [])]
                return any(n == self.model or n == self.model + ":latest" for n in names)
            with urllib.request.urlopen(self.base_url + "/models", timeout=1) as r:
                ids = [m["id"] for m in json.load(r).get("data", [])]
            if not self.model and ids:     # LM Studio: use whatever model is loaded
                self.model = next((i for i in ids if "embed" not in i.lower()), ids[0])
            return bool(ids)
        except Exception:  # noqa: BLE001
            return False

    def _stream(self, messages, tool_schemas, on_text):
        body = {"model": self.model, "messages": messages, "stream": True, **self.extra_body}
        if tool_schemas:
            body["tools"] = tool_schemas
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(self.base_url + "/chat/completions",
                                     data=json.dumps(body).encode(), headers=headers)
        text, calls = "", {}
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                for raw in r:
                    line = raw.decode("utf-8", "ignore").strip()
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    if "error" in chunk:
                        raise ProviderError(f"{self.name}: {chunk['error']}")
                    for choice in chunk.get("choices", []):
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            text += delta["content"]
                            on_text(delta["content"])
                        for tc in delta.get("tool_calls") or []:
                            slot = calls.setdefault(tc.get("index", len(calls)),
                                                    {"id": "", "name": "", "args": ""})
                            slot["id"] = tc.get("id") or slot["id"]
                            if tc.get("extra_content"):    # e.g. Gemini thought signatures
                                slot["extra"] = tc["extra_content"]
                            fn = tc.get("function") or {}
                            slot["name"] += fn.get("name") or ""
                            slot["args"] += fn.get("arguments") or ""
        except urllib.error.HTTPError as e:
            raise ProviderError(f"{self.name} HTTP {e.code}: {e.read().decode('utf-8', 'ignore')[:300]}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise ProviderError(f"{self.name} unreachable: {e}") from e
        return text, [calls[k] for k in sorted(calls)]

    def complete(self, system: str, turns: list[Turn], text: str, timeout: float = 240) -> str:
        """One plain answer, no tools (used by the council and expert consults)."""
        messages = [{"role": "system", "content": system}]
        messages += [{"role": x["role"], "content": x["text"]} for x in turns]
        messages.append({"role": "user", "content": text})
        body = {"model": self.model, "messages": messages, **self.extra_body}
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(self.base_url + "/chat/completions",
                                     data=json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = json.load(r)
            return out["choices"][0]["message"].get("content") or ""
        except urllib.error.HTTPError as e:
            raise ProviderError(f"{self.name} HTTP {e.code}") from e
        except (urllib.error.URLError, TimeoutError, OSError, KeyError) as e:
            raise ProviderError(f"{self.name}: {e}") from e

    def warm_up(self, system: str, tool_list) -> None:
        """Load a local model into memory and pre-read the system prompt + tools, so the
        first real question doesn't pay the cold-start cost."""
        body = {"model": self.model, "max_tokens": 1, **self.extra_body,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": "hi"}],
                "tools": [openai_tool_schema(f) for f in tool_list]}
        req = urllib.request.Request(self.base_url + "/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=600).read()
        except Exception:  # noqa: BLE001
            pass

    def run(self, system, turns, user_text, tool_list, on_text, on_tool, on_status, max_steps,
            attachments=None) -> str:
        # Attachments reach these engines as file paths in user_text; they read them with tools.
        tool_map = {f.__name__: f for f in tool_list}
        schemas = [openai_tool_schema(f) for f in tool_list]
        messages = [{"role": "system", "content": system}]
        messages += [{"role": x["role"], "content": x["text"]} for x in turns]
        messages.append({"role": "user", "content": user_text})
        full = ""
        for _ in range(max_steps):
            text, calls = self._stream(messages, schemas, on_text)
            full += text
            if not calls:
                return full
            tool_calls = []
            for i, c in enumerate(calls):
                entry = {"id": c["id"] or f"call_{i}", "type": "function",
                         "function": {"name": c["name"], "arguments": c["args"] or "{}"}}
                if c.get("extra"):
                    entry["extra_content"] = c["extra"]
                tool_calls.append(entry)
            messages.append({"role": "assistant", "content": text or None, "tool_calls": tool_calls})
            for i, c in enumerate(calls):
                try:
                    args = json.loads(c["args"] or "{}")
                except json.JSONDecodeError:
                    result = "Invalid JSON arguments; please retry the call."
                else:
                    result = run_tool(c["name"], args, tool_map, on_tool)
                messages.append({"role": "tool", "tool_call_id": c["id"] or f"call_{i}",
                                 "content": json.dumps(result, default=str)[:20000]})
            if text and not text.endswith("\n"):
                full += "\n"
                on_text("\n")
        return full + "\n(Stopped after many steps. Say 'continue' to keep going.)"
