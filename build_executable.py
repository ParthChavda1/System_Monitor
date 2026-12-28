"""Build the Linux Python executable without external build dependencies."""
from pathlib import Path
import shutil
import tempfile
import zipapp

root = Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as tmp:
    stage = Path(tmp)
    shutil.copytree(root/"bootscope", stage/"bootscope",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copyfile(root/"packaging/launcher.py", stage/"__main__.py")
    output = root/"BootScope"
    zipapp.create_archive(stage, output, interpreter="/usr/bin/env python3", compressed=True)
    output.chmod(0o755)
