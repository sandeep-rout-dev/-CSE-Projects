"""Automation module: scheduled and repeating tasks.

A task is a plain-language instruction plus a schedule. When it is due, the app
hands the instruction to the brain exactly as if the user had typed it, so a task
can do anything E.D.I.T.H. can do ("check the weather and read it to me").

Schedules
  once      at a date and time           {"type": "once", "at": "2026-12-05 18:30"}
  daily     every day at a time          {"type": "daily", "time": "09:00"}
  interval  every N minutes              {"type": "interval", "minutes": 30}
"""
import datetime as dt
import json
import threading
import uuid

import config

FILE = config.DATA_DIR / "automations.json"
_lock = threading.Lock()


def _load() -> list[dict]:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []


def _save(tasks: list[dict]) -> None:
    FILE.write_text(json.dumps(tasks, indent=2), encoding="utf-8")


def _next_run(sched: dict, after: dt.datetime) -> dt.datetime | None:
    kind = sched["type"]
    if kind == "once":
        at = dt.datetime.strptime(sched["at"], "%Y-%m-%d %H:%M")
        return at if at > after else None
    if kind == "daily":
        h, m = map(int, sched["time"].split(":"))
        run = after.replace(hour=h, minute=m, second=0, microsecond=0)
        return run if run > after else run + dt.timedelta(days=1)
    if kind == "interval":
        return after + dt.timedelta(minutes=float(sched["minutes"]))
    raise ValueError(f"Unknown schedule type {kind}")


def add(instruction: str, schedule: dict) -> dict:
    now = dt.datetime.now()
    nxt = _next_run(schedule, now)
    if nxt is None:
        raise ValueError("That time is already in the past.")
    task = {"id": uuid.uuid4().hex[:6], "instruction": instruction, "schedule": schedule,
            "next_run": nxt.strftime("%Y-%m-%d %H:%M"), "created": now.strftime("%Y-%m-%d %H:%M")}
    with _lock:
        tasks = _load()
        tasks.append(task)
        _save(tasks)
    return task


def remove(task_id: str) -> bool:
    with _lock:
        tasks = _load()
        kept = [t for t in tasks if t["id"] != task_id]
        _save(kept)
    return len(kept) != len(tasks)


def all_tasks() -> list[dict]:
    with _lock:
        return _load()


def pop_due() -> list[dict]:
    """Return tasks that are due now and reschedule (or delete) them."""
    now = dt.datetime.now()
    due = []
    with _lock:
        tasks, kept = _load(), []
        for t in tasks:
            if dt.datetime.strptime(t["next_run"], "%Y-%m-%d %H:%M") <= now:
                due.append(t)
                nxt = _next_run(t["schedule"], now) if t["schedule"]["type"] != "once" else None
                if nxt is None:
                    continue
                t["next_run"] = nxt.strftime("%Y-%m-%d %H:%M")
            kept.append(t)
        if due:
            _save(kept)
    return due


class Scheduler:
    """Background thread that fires due tasks through `run(instruction)`."""

    def __init__(self, run, is_busy) -> None:
        self.run, self.is_busy = run, is_busy
        self.pending: list[dict] = []
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        import time
        while True:
            try:
                self.pending += pop_due()
                if self.pending and not self.is_busy():
                    self.run(self.pending.pop(0)["instruction"])
            except Exception as e:  # noqa: BLE001
                print("scheduler error:", e)
            time.sleep(15)
