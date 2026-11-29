import os
import subprocess
import sys

here = os.path.dirname(os.path.abspath(__file__))
pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
script = os.path.join(here, "bimo.py")
icon = os.path.join(here, "bimo.ico")

mode = sys.argv[1] if len(sys.argv) > 1 else "desktop"
folder = "Startup" if mode == "startup" else "Desktop"

ps = (
    f"$dir = [Environment]::GetFolderPath('{folder}'); "
    "$s = (New-Object -ComObject WScript.Shell)"
    ".CreateShortcut((Join-Path $dir 'BIMO.lnk')); "
    f"$s.TargetPath = '{pythonw}'; "
    f"$s.Arguments = '\"{script}\"'; "
    f"$s.WorkingDirectory = '{here}'; "
)
if os.path.exists(icon):
    ps += f"$s.IconLocation = '{icon}'; "
ps += "$s.Save()"

subprocess.run(["powershell", "-NoProfile", "-Command", ps])
print(f"BIMO shortcut created in your {folder} folder.")