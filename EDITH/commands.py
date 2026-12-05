"""Instant command engine: common commands handled on the PC with no AI call.

"open chrome", "volume 40", "mute", "next song", "screenshot", "what time is it",
"play lofi on youtube"... run in well under a second. Anything that doesn't match
exactly goes to the AI brain as usual, so this can only make E.D.I.T.H. faster.
"""
import datetime as dt
import random
import re

import config
import tools

SITES = {
    "youtube": "youtube.com", "google": "google.com", "gmail": "mail.google.com",
    "github": "github.com", "instagram": "instagram.com", "facebook": "facebook.com",
    "linkedin": "linkedin.com", "netflix": "netflix.com", "amazon": "amazon.in",
    "whatsapp web": "web.whatsapp.com", "maps": "maps.google.com", "google maps": "maps.google.com",
    "chatgpt": "chatgpt.com", "claude": "claude.ai", "x": "x.com", "twitter": "x.com",
    "reddit": "reddit.com", "stackoverflow": "stackoverflow.com", "stack overflow": "stackoverflow.com",
    "leetcode": "leetcode.com", "spotify web": "open.spotify.com", "drive": "drive.google.com",
    "google drive": "drive.google.com", "calendar": "calendar.google.com", "wikipedia": "wikipedia.org",
}

_FILLER = re.compile(r"^(hey |ok |okay )?(edith[, ]*)?(please |can you |could you |would you )?", re.I)


def _clean(text: str) -> str:
    t = text.strip().lower().rstrip(".!?")
    t = _FILLER.sub("", t).strip()
    return re.sub(r"\s+(please|for me|now|right now)$", "", t).strip()


def _ok() -> str:
    return random.choice(["Done.", "On it.", "Done, " + config.USER_NAME + ".", "Right away."])


def try_instant(text: str):
    """Return (reply, [(tool_name, args), ...]) if this is a simple command, else None."""
    t = _clean(text)

    m = re.fullmatch(r"(open|launch|start|run) (?:the )?(.+?)(?: app| website| site)?", t)
    if m:
        target = m.group(2)
        if target in tools._APP_ALIASES:
            return f"Opening {target}.", [("open_app", {"name": target})]
        if target in SITES:
            return f"Opening {target}.", [("open_website", {"url": SITES[target]})]
        if re.fullmatch(r"[\w-]+(\.[\w-]+)+(/\S*)?", target):          # "open github.com"
            return f"Opening {target}.", [("open_website", {"url": target})]
        return None

    m = re.fullmatch(r"(close|quit|exit|kill) (?:the )?(.+?)(?: app)?", t)
    if m and m.group(2) in tools._APP_ALIASES:
        return None if m.group(2) in ("settings", "store") else \
            (f"Closing {m.group(2)}.", [("close_app", {"name": m.group(2)})])

    m = re.fullmatch(r"(?:set |change |turn )?(?:the )?volume(?: to| at)? (\d{1,3})(?: ?%| percent)?", t) \
        or re.fullmatch(r"(?:set )?(\d{1,3})(?: ?%| percent)? volume", t)
    if m:
        return f"Volume {m.group(1)} percent.", [("set_volume", {"percent": int(m.group(1))})]
    if t in ("mute", "unmute", "mute volume", "mute the volume", "toggle mute", "mute sound", "unmute sound"):
        return _ok(), [("toggle_mute", {})]
    if t in ("volume up", "louder", "increase volume", "turn it up"):
        return "Louder.", [("set_volume_step", {"up": True})]
    if t in ("volume down", "quieter", "decrease volume", "turn it down"):
        return "Quieter.", [("set_volume_step", {"up": False})]

    if re.fullmatch(r"(pause|play|resume|stop)( the)?( music| song| video| playback)?", t):
        return _ok(), [("media_control", {"action": "play_pause"})]
    if re.fullmatch(r"(next|skip)( the)?( song| track| video)?|skip this( song)?", t):
        return "Next one.", [("media_control", {"action": "next"})]
    if re.fullmatch(r"(previous|last|go back)( song| track| video)", t) or t == "previous":
        return "Going back.", [("media_control", {"action": "previous"})]

    if re.fullmatch(r"(take (a )?)?screenshot|capture (the )?screen", t):
        return "Screenshot saved.", [("take_screenshot", {})]
    if re.fullmatch(r"lock (my |the )?(pc|computer|laptop|screen|system)", t):
        return "Locking.", [("lock_computer", {})]

    m = re.fullmatch(r"play (.+?) on youtube|youtube (.+)|search youtube for (.+)", t)
    if m:
        q = next(g for g in m.groups() if g)
        return f"Playing {q} on YouTube.", [("play_youtube", {"query": q})]
    m = re.fullmatch(r"(?:google|search google for|search for|look up) (.+)", t)
    if m:
        return f"Searching for {m.group(1)}.", [("show_search_results", {"query": m.group(1)})]

    if re.fullmatch(r"(what('s| is) the )?time( is it)?( now)?|what time is it( now)?|tell me the time", t):
        return f"It's {dt.datetime.now():%I:%M %p}.".replace(" 0", " "), []
    if re.fullmatch(r"(what('s| is) )?(the |today's )?date( today)?|what day is (it|today)|today's date", t):
        return f"It's {dt.datetime.now():%A, %d %B %Y}.", []
    if re.fullmatch(r"(what('s| is) (my |the )?)?battery( level| status| percentage)?|how much battery( is left| do i have)?", t):
        import psutil
        b = psutil.sensors_battery()
        if b is None:
            return "I can't read a battery on this machine.", []
        plug = "and charging" if b.power_plugged else "on battery power"
        return f"Battery is at {b.percent:.0f} percent, {plug}.", []

    m = re.fullmatch(r"(?:what's |what is |how's |how is )?(?:the )?weather(?: like)?(?: in| at| for) ([a-z .'-]+)", t)
    if m:
        return "__WEATHER__", [("get_weather", {"city": m.group(1).strip().title()})]
    return None
