"""CAI Application launcher.

If the cml-jobs wheel is installed as a uv tool (uv tool install dist/cml_jobs-*.whl), run it.
Otherwise install the project's dependencies with uv and run it from source.
Set CML_JOBS_FROM_SOURCE=1 to run from source even when the tool is installed.
"""
import os, shutil, subprocess, sys
from pathlib import Path

port = os.environ.get("CDSW_APP_PORT") or sys.exit("CDSW_APP_PORT is not set: run this as a Cloudera AI Application.")
env = {**os.environ}
uv = shutil.which("uv") or str(Path.home() / ".local/bin/uv")
if not Path(uv).exists():
    sys.exit("uv not found: run `pip install --user uv`")


def installed_tool() -> tuple[str, Path] | None:
    """(version, executable) of the cml-jobs uv tool; None if it is not installed.

    uv is asked for plain output: CAI runs this launcher in a Jupyter kernel, which sets
    FORCE_COLOR, and uv would otherwise wrap the tool folder and names in colour codes."""
    listing = subprocess.run([uv, "--color", "never", "tool", "list"], capture_output=True, text=True, env=env)
    version = next((line.split()[1].lstrip("v") for line in listing.stdout.splitlines()
                    if line.startswith("cml-jobs v")), None)
    tool_dir = subprocess.run([uv, "--color", "never", "tool", "dir"], capture_output=True, text=True, env=env).stdout.strip()
    exe = Path(tool_dir) / "cml-jobs" / "bin" / "cml-jobs"
    if version and exe.exists():
        return version, exe
    # say why, so the app log explains a fall back to source
    said = " | ".join(line.strip() for line in (listing.stdout + listing.stderr).splitlines() if line.strip())
    print(f"[launcher] no usable cml-jobs uv tool (uv={uv}, tool dir={tool_dir or '?'}, "
          f"exe exists={exe.exists()}, uv tool list: {said or 'nothing'})", flush=True)
    return None


tool = None if env.get("CML_JOBS_FROM_SOURCE", "").lower() in ("1", "true", "yes") else installed_tool()
if tool:
    version, exe = tool
    print(f"[launcher] running uv tool cml-jobs {version} ({exe})", flush=True)
    sys.exit(subprocess.run([str(exe)], env=env).returncode)

root = Path(os.environ.get("PROJECT_ROOT", "/home/cdsw")) / "job-monitoring"   # fixed path, never __file__
if not (root / "pyproject.toml").exists():
    sys.exit(f"cml-jobs is not installed as a uv tool and there is no source in {root}: "
             "run `uv tool install <path-or-URL-of-the-wheel>`, or check out the source there.")
print(f"[launcher] running from source in {root}", flush=True)
rc = subprocess.run([uv, "sync", "--frozen", "--no-dev", "--inexact"], cwd=root, env=env).returncode
if rc:
    sys.exit(rc)
sys.exit(subprocess.run([uv, "run", "--frozen", "--no-sync", "cml-jobs"], cwd=root, env=env).returncode)
