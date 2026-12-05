"""Command analyser: decides what kind of job a request is, so the router can pick
the best engine for it. Rule-based on purpose: it is instant, free, and works offline.

Intents
  quick      short computer commands ("open chrome", "volume 30", "what time is it")
  coding     writing, fixing or explaining code
  reasoning  explanations, analysis, planning, maths, long questions
  general    everything else (chat, facts, web lookups)
"""
import re

_QUICK_VERBS = ("open", "close", "launch", "start", "play", "pause", "stop", "next", "previous",
                "mute", "unmute", "volume", "set volume", "lock", "screenshot", "take a screenshot",
                "search", "google", "youtube", "minimize", "type", "press", "click", "scroll")
_QUICK_PHRASES = ("what time", "what's the time", "battery", "what day", "date today")

_CODING = re.compile(
    r"\b(code|coding|program|script|function|class|method|bug|debug|error|exception|traceback|"
    r"compile|python|java|javascript|typescript|c\+\+|html|css|sql|api|regex|git|repo|"
    r"refactor|unit test|tests?|stack ?trace|algorithm|leetcode|dsa)\b|\.(py|js|ts|java|cpp|c|html|css|json)\b",
    re.I)
_REASONING = re.compile(
    r"\b(explain|why|how does|analy[sz]e|compare|difference between|pros and cons|plan|strategy|"
    r"prove|derive|solve|calculate|math|equation|reason|think through|step by step|essay|"
    r"summari[sz]e|evaluate|should i|decide)\b", re.I)


def classify(text: str) -> str:
    t = text.strip().lower()
    words = len(t.split())
    if _CODING.search(t):
        return "coding"
    if words <= 10 and (t.startswith(_QUICK_VERBS) or any(p in t for p in _QUICK_PHRASES)):
        return "quick"
    if _REASONING.search(t) or words > 45:
        return "reasoning"
    return "general"


# Preferred engine order per intent. Engines that aren't set up are skipped.
CLOUD_ORDER = {
    "quick":     ["groq", "gemini", "nvidia", "openrouter", "qwen"],
    "coding":    ["qwen", "gemini", "openrouter", "nvidia", "groq"],
    "reasoning": ["gemini", "qwen", "nvidia", "openrouter", "groq"],
    "general":   ["gemini", "groq", "qwen", "openrouter", "nvidia"],
}
# DeepSeek never leads: in testing it invented tool results (fake disk/RAM numbers) even
# when told it had no tools. It only works behind the scenes as the offline reasoning expert.
LOCAL_ORDER = {
    "quick":     ["ollama", "lmstudio"],
    "coding":    ["ollama", "lmstudio"],
    "reasoning": ["ollama", "lmstudio"],   # Qwen leads and can consult DeepSeek via ask_expert
    "general":   ["ollama", "lmstudio"],
}
