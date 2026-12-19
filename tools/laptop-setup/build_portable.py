"""Builds the portable zip of the robot loop: one folder with Python 3.12.10, CPU PyTorch,
Ultralytics, YOLO26n, the loop and its launchers, which runs offline from wherever it is unzipped.

Run it again after every code change, from the repository root on a 64-bit Windows computer with
Git and the Internet (about 250 MB is downloaded unless pip's cache already holds it):

    python tools/laptop-setup/build_portable.py --out <folder>

It builds from a commit (HEAD unless --ref names another), never from uncommitted files, so
files git ignores (secrets.h, .env files, run logs, camera frames) cannot reach the zip. Before
zipping, it checks the folder again for each of those and for this computer's folder names, and
stops without a zip if one is found.
"""
import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SETUP = ROOT / "tools" / "laptop-setup"
FRAMES = ROOT / "tests" / "robot" / "frames"
TOP = "HarveyRobotLoop"
PORTABLE_FILES = ["HarveyRobot-watch.cmd", "HarveyRobot-live.cmd", "README.txt"]
AI_INSTRUCTIONS = {"agents.md", "claude.md", "gemini.md", "copilot-instructions.md", ".cursorrules"}


def run(cmd, **kwargs):
    print("  >", " ".join(str(part) for part in cmd), flush=True)
    subprocess.run([str(part) for part in cmd], check=True, **kwargs)


def export(ref, work):
    """The commit's files as git archive gives them (what GitHub's Download ZIP serves), with the
    commit stamped into tools/robot-loop/code-version.txt. Returns (folder, short commit id)."""
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", ref], capture_output=True, text=True,
                            check=True).stdout.strip()
    archive = work / "source.zip"
    run(["git", "-C", ROOT, "-c", "core.autocrlf=false", "archive", "--format=zip", "-o", archive, ref])
    source = work / "source"
    with zipfile.ZipFile(archive) as opened:
        opened.extractall(source)
    archive.unlink()
    return source, commit


def camera_frames(frames=FRAMES):
    """SHA-256 of every camera frame kept in the repository for tests."""
    return {hashlib.sha256(path.read_bytes()).hexdigest() for path in frames.rglob("*") if path.is_file()}


def forbidden(folder, frames, build_folders):
    """Every file in folder that must never be shared, as (path relative to folder, why): the robot's
    Wi-Fi secrets, environment files, firmware images, label data, run logs and camera frames, and
    files naming a folder of the computer that built it (its user name is in that path)."""
    needles = set()
    for built in build_folders:
        for text in {str(built).lower(), str(built).lower().replace("\\", "/")}:
            needles.add(text.encode("utf-8"))
            needles.add(text.encode("utf-16-le"))
    found = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(folder)
        parts = [part.lower() for part in rel.parts]
        name = parts[-1]
        why = None
        if name == "secrets.h":
            why = "the robot's Wi-Fi secrets"
        elif name == ".env" or name.endswith(".env"):
            why = "an environment file, which can hold keys"
        elif name.endswith(".bin"):
            why = "a firmware image"
        elif parts[0] == "firmware":
            why = "robot firmware source"
        elif "lsdata" in parts:
            why = "label data"
        elif name in AI_INSTRUCTIONS or ".claude" in parts:
            why = "an AI instruction file, which the zip's users are not handed"
        elif parts[:3] == ["src", "robot", "logs"]:
            why = "a run's log, pictures or recorded frames"
        elif name.endswith((".jpg", ".jpeg")) and parts[0] != "python":
            why = "a picture outside the Python packages, possibly a camera frame"
        else:
            body = path.read_bytes()
            if hashlib.sha256(body).hexdigest() in frames:
                why = "a camera frame from the robot"
            elif any(needle in body.lower() for needle in needles):
                why = "names a folder of the computer that built it"
        if why:
            found.append((rel, why))
    return found


def stage(source, folder):
    """Python, the loop, its packages and YOLO26n in folder, with the portable launchers on top."""
    run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", SETUP / "get_python.ps1",
         "-Folder", folder / "python"])
    env = {name: value for name, value in os.environ.items() if name not in ("PYTHONHOME", "PYTHONPATH")}
    env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    run([folder / "python" / "python.exe", source / "tools" / "robot-loop" / "install.py", "--dest", folder,
         "--into-this-python", "--code-version"], cwd=source, env=env)
    for name in PORTABLE_FILES:
        shutil.copy2(source / "tools" / "laptop-setup" / "portable" / name, folder / name)
    # pip's .exe commands name this computer's python.exe by its full path, so they break when moved.
    shutil.rmtree(folder / "python" / "Scripts", ignore_errors=True)
    for cache in [path for path in folder.rglob("__pycache__") if path.is_dir()]:
        shutil.rmtree(cache)


def write_zip(folder, target, top=TOP):
    files = sorted(path for path in folder.rglob("*") if path.is_file())
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in files:
            archive.write(path, (Path(top) / path.relative_to(folder)).as_posix())
    return files


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="folder to write the zip and its .sha256 file into")
    parser.add_argument("--ref", default="HEAD", help="the commit to build from")
    parser.add_argument("--work", type=Path, help="scratch folder (default: a new one in TEMP, deleted afterwards)")
    args = parser.parse_args(argv)
    if sys.platform != "win32":
        print("PROBLEM: The portable zip holds Windows programs, so it is built on Windows.")
        return 2

    work = args.work.resolve() if args.work else Path(tempfile.mkdtemp(prefix="hr-portable-"))
    work.mkdir(parents=True, exist_ok=True)
    try:
        source, commit = export(args.ref, work)
        folder = work / TOP
        print(f"Building the portable loop of commit {commit} in {folder}", flush=True)
        stage(source, folder)
        problems = forbidden(folder, camera_frames(), [work, Path.home()])
        if problems:
            print("PROBLEM: These files must not be shared, so no zip was made:")
            for rel, why in problems:
                print(f"  {rel}: {why}")
            return 1
        args.out.mkdir(parents=True, exist_ok=True)
        target = args.out.resolve() / f"{TOP}-portable-{commit}.zip"
        print(f"Zipping into {target}", flush=True)
        files = write_zip(folder, target)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        target.with_name(target.name + ".sha256").write_text(f"{digest}  {target.name}\n", encoding="utf-8")
        unpacked = sum(path.stat().st_size for path in files)
        longest = max(len(str(Path(TOP) / path.relative_to(folder))) for path in files)
        print(f"Made {target.name}: {target.stat().st_size / 1e6:.0f} MB zipped, {unpacked / 1e6:.0f} MB in "
              f"{len(files)} files unpacked, longest path inside {longest} characters, SHA-256 {digest}")
        return 0
    finally:
        if not args.work:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
