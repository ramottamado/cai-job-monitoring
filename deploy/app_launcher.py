"""CAI Application launcher: installs deps with uv, then runs the server in the foreground."""
import os, shutil, subprocess, sys
from pathlib import Path

port = os.environ.get("CDSW_APP_PORT") or sys.exit("CDSW_APP_PORT is not set: run this as a Cloudera AI Application.")
root = Path(os.environ.get("PROJECT_ROOT", "/home/cdsw")) / "job-monitoring"   # fixed path, never __file__
uv = shutil.which("uv") or str(Path.home() / ".local/bin/uv")
if not Path(uv).exists():
    sys.exit("uv not found: run `pip install --user uv`")

env = {**os.environ}
rc = subprocess.run([uv, "sync", "--frozen", "--no-dev", "--inexact"], cwd=root, env=env).returncode
if rc:
    sys.exit(rc)
sys.exit(subprocess.run([uv, "run", "--frozen", "--no-sync", "cml-jobs"], cwd=root, env=env).returncode)
