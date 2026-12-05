"""Long-term conversation memory.

Every exchange is saved to data/conversations/YYYY-MM-DD.jsonl, so EDITH can pick up
where she left off after a restart and search what was said days ago. Facts about the
user (tools.remember) live separately in data/memory.json.
"""
import datetime as dt
import json
import re
import threading

import config

DIR = config.DATA_DIR / "conversations"
_lock = threading.Lock()


def save_exchange(user: str, reply: str) -> None:
    if not (user or "").strip():
        return
    DIR.mkdir(exist_ok=True)
    now = dt.datetime.now()
    row = {"time": now.strftime("%Y-%m-%d %H:%M"), "user": user.strip()[:4000], "edith": (reply or "").strip()[:4000]}
    with _lock, (DIR / f"{now:%Y-%m-%d}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _rows(days: int):
    """Exchanges from the last `days` days, oldest first."""
    if not DIR.exists():
        return []
    since = (dt.date.today() - dt.timedelta(days=max(0, days - 1))).isoformat()
    rows = []
    for f in sorted(DIR.glob("*.jsonl")):
        if f.stem < since:
            continue
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def recent_turns(n_exchanges: int = 8) -> list[dict]:
    """The last few exchanges (from up to 3 days ago) as chat turns, for continuity."""
    turns = []
    for r in _rows(3)[-n_exchanges:]:
        turns += [{"role": "user", "text": f"[{r['time']}] {r['user']}"},
                  {"role": "assistant", "text": r["edith"] or "Done."}]
    return turns


def recall_conversations(query: str = "", days: int = 30) -> str:
    """Search what the user and EDITH said in past conversations (saved across restarts).
    Use when the user refers to something from before: 'what did we talk about yesterday',
    'that website I asked about last week', 'what did I tell you about my exam'. Leave
    query empty to list the most recent exchanges. `days` = how far back to look."""
    rows = _rows(max(1, min(int(days), 365)))
    if not rows:
        return "No past conversations saved yet."
    words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
    if words:
        scored = []
        for r in rows:
            hay = (r["user"] + " " + r["edith"]).lower()
            score = sum(hay.count(w) for w in words)
            if score:
                scored.append((score, r))
        rows = [r for _, r in sorted(scored, key=lambda x: (-x[0], x[1]["time"]))[:15]]
        rows.sort(key=lambda r: r["time"])
        if not rows:
            return f"Nothing about '{query}' in the last {days} days."
    else:
        rows = rows[-15:]
    return "\n".join(f"{r['time']} — You: {r['user'][:300]} | EDITH: {r['edith'][:300]}" for r in rows)
