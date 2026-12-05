"""Runs EDITH's administrator commands. Started (elevated, without a UAC prompt) by the
"EDITH Admin" scheduled task that make_admin_task.py creates; run_as_admin drops a job file
(data/admin_jobs/<id>.ps1) and starts the task. Each job's output goes to <id>.out, then
<id>.done marks it finished. Jobs older than 2 minutes are discarded, never run."""
import subprocess
import time
from pathlib import Path

JOBS = Path(__file__).resolve().parent / "data" / "admin_jobs"


def run_job(ps1: Path) -> None:
    out, done = ps1.with_suffix(".out"), ps1.with_suffix(".done")
    try:
        if time.time() - ps1.stat().st_mtime > 120:
            out.write_text("Skipped: the admin request was too old.", encoding="utf-8")
            return
        wrapper = ps1.with_suffix(".run.ps1")
        wrapper.write_text(
            "$ProgressPreference = 'SilentlyContinue'\n[Console]::OutputEncoding = [Text.Encoding]::UTF8\n"
            f"& {{\n{ps1.read_text(encoding='utf-8-sig')}\n}} *>&1 | Out-String -Width 200\n", encoding="utf-8-sig")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(wrapper)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out.write_text((r.stdout + r.stderr).strip(), encoding="utf-8")
        wrapper.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        out.write_text(f"Admin runner error: {e}", encoding="utf-8")
    finally:
        ps1.unlink(missing_ok=True)
        done.write_text("1", encoding="utf-8")


def main() -> None:
    if not JOBS.exists():
        return
    idle_since = time.time()
    while time.time() - idle_since < 3:          # pick up jobs that arrive right after us
        jobs = sorted(p for p in JOBS.glob("*.ps1") if not p.name.endswith(".run.ps1"))
        for job in jobs:
            run_job(job)
            idle_since = time.time()
        time.sleep(0.2)


if __name__ == "__main__":
    main()
