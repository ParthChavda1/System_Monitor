import importlib.util
import os
from pathlib import Path
import subprocess
import sys


def desktop():
    if all(importlib.util.find_spec(name) for name in ("PySide6", "pyqtgraph", "numpy")):
        return
    archive = Path(sys.argv[0]).resolve()
    base = Path(os.getenv("XDG_DATA_HOME", Path.home()/".local/share"))/"bootscope"
    env = base / f"desktop-{sys.version_info.major}.{sys.version_info.minor}"
    python = env/"bin/python"
    if Path(sys.prefix) == env:
        sys.exit("BootScope desktop dependencies are incomplete.")
    if not python.exists():
        print("Preparing BootScope desktop environment…", flush=True)
        subprocess.run([sys.executable, "-m", "venv", str(env)], check=True)
    if subprocess.run([str(python), "-c", "import PySide6, pyqtgraph"],
                      stderr=subprocess.DEVNULL).returncode:
        print("Installing desktop libraries for the first launch…", flush=True)
        subprocess.run([str(python), "-m", "pip", "install", "PySide6>=6.7,<7",
                        "pyqtgraph>=0.13.7,<0.15"], check=True)
    os.execv(str(python), [str(python), str(archive), "gui"])


if sys.version_info < (3,11):
    sys.exit("BootScope requires Python 3.11 or newer.")
os.umask(0o077)
if len(sys.argv)==1:
    sys.argv.append("gui")
if sys.argv[1:]==["gui"]:
    try:
        desktop()
    except (OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Desktop setup failed. Check python3-venv and package index access. {exc}")

from bootscope.__main__ import main
main()
