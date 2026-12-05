"""One-time setup: let EDITH run administrator commands without a UAC prompt each time.

Creates the scheduled task "EDITH Admin" (run with highest privileges, only while you're
logged in, started on demand by EDITH). Windows asks for your OK once, to create it.
Remove it again with:  .venv\\Scripts\\python make_admin_task.py remove
"""
import ctypes
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASK = "EDITH Admin"


def task_xml(user: str) -> str:
    pyw = HERE / ".venv" / "Scripts" / "pythonw.exe"
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Runs E.D.I.T.H.'s administrator commands (started by EDITH).</Description></RegistrationInfo>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>Queue</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <ExecutionTimeLimit>PT1H</ExecutionTimeLimit>
    <Hidden>false</Hidden>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{pyw}</Command>
      <Arguments>"{HERE / 'admin_runner.pyw'}"</Arguments>
      <WorkingDirectory>{HERE}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def elevated() -> bool:
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else "create"
    user = sys.argv[2] if len(sys.argv) > 2 else f"{os.environ.get('USERDOMAIN')}\\{os.environ.get('USERNAME')}"
    if not elevated():
        # Ask Windows for admin rights once (UAC), then run this script again elevated.
        args = f'"{Path(__file__).resolve()}" {action} "{user}"'
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, args, str(HERE), 0)
        print("Approve the Windows prompt to finish." if rc > 32 else "Windows prompt was cancelled.")
        return
    if action == "remove":
        subprocess.run(["schtasks", "/delete", "/tn", TASK, "/f"])
        return
    xml = Path(tempfile.gettempdir()) / "edith_admin_task.xml"
    xml.write_text(task_xml(user), encoding="utf-16")
    r = subprocess.run(["schtasks", "/create", "/tn", TASK, "/xml", str(xml), "/f"], capture_output=True, text=True)
    (HERE / "data" / "admin_task_setup.txt").write_text((r.stdout + r.stderr).strip(), encoding="utf-8")
    xml.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
