"""Installs the robot loop (camera in, guarded drive out, sort-by-class mission) into a folder of its own.

Copies the loop's files and the five-class item model from this repository into `--dest` in the same
layout, creates a Python environment there at the versions pinned in requirements-detector.txt (CPU
PyTorch, torchvision and Ultralytics), downloads the YOLO26n weights, checks that the five-class model
loads, writes profile.json and runs.json (where copy_runs.py pushes each run's log and pictures), and
writes the two launchers into `--launchers`.
Run it while online, from the repository root. With `--dest` naming this repository itself, nothing is
copied: the loop is set up to run from the repository's own files, as HarveyRobot.cmd does on its first run.

Run with Python 3.12: python tools/robot-loop/install.py --dest C:\\Users\\<you>\\Desktop\\HarveyRobotLoop --launchers C:\\Users\\<you>\\Desktop
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PINNED = "requirements-detector.txt"
LOOP_FILES = ["src/robot/README.md", "src/robot/profile.example.json", "src/robot/goto_item.example.json",
              "src/robot/figure8.example.json", "tools/robot-loop/README.md",
              "tools/robot-loop/HarveyRobot-watch.cmd", "tools/robot-loop/HarveyRobot-live.cmd",
              "tools/robot-loop/copy_runs.py", "tools/robot-loop/make_photos.py",
              # The sort-by-class mission's item model; src/robot/item_class.py reads it from here.
              "models/five_class/five_class_efficientnet_b0.pt", "models/five_class/five_class.json"]
LAUNCHERS = ["HarveyRobot-watch.cmd", "HarveyRobot-live.cmd"]
WEIGHTS_NAME = "yolo26n.pt"
DEFAULT_CAMERA_URL = "http://10.131.59.191:4747/video"
DEFAULT_ROBOT_ADDRESS = "10.131.59.242"
DEFAULT_ROTATE = 90
DEFAULT_RUNS_REMOTE = "https://github.com/J4ve/harveyrobot-runs.git"
DEFAULT_RUNS_BRANCH = "main"
CODE_VERSION_FILE = Path("tools") / "robot-loop" / "code-version.txt"


def run(cmd: list, cwd=None) -> None:
    print("  >", " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True, cwd=cwd)


def copy_loop(dest: Path) -> None:
    if dest.exists() and dest.samefile(ROOT):
        print(f"Setting up the loop to run from this repository, {dest}: nothing to copy")
        return
    print(f"Copying the loop into {dest}")
    for rel in [PINNED] + LOOP_FILES:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, target)
    for path in sorted((ROOT / "src" / "robot").glob("*.py")):
        shutil.copy2(path, dest / "src" / "robot" / path.name)


def code_version(root: Path = ROOT):
    """The commit this copy of the loop is installed from, with a + when the working copy has edits.

    A ZIP download has no .git: its commit comes from code-version.txt, which git stamps when it
    makes the archive. None when neither names one. git is asked only inside a checkout, so a ZIP
    unpacked under some other repository never reports that repository's commit."""
    root = Path(root)
    if (root / ".git").exists() and shutil.which("git"):
        def git(*args):
            return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                                  check=True).stdout.strip()
        return git("rev-parse", "--short", "HEAD") + ("+" if git("status", "--porcelain", "--", "src", "tools") else "")
    stamped = root / CODE_VERSION_FILE
    text = stamped.read_text(encoding="utf-8").strip() if stamped.exists() else ""
    return text if text and not text.startswith("$Format") else None


def write_profile(dest: Path, camera_url: str, robot_address: str, rotate: int, force: bool,
                  firmware: str = None, code: str = None) -> None:
    """firmware and code go into the profile on every install, even one that keeps the rest of it:
    they describe what was just installed, and each run's log carries them."""
    target = dest / "src" / "robot" / "profile.json"
    if target.exists() and not force:
        profile = json.loads(target.read_text(encoding="utf-8-sig"))
        print(f"Keeping the existing {target} (pass --force-profile to rewrite it)")
    else:
        profile = json.loads((ROOT / "src" / "robot" / "profile.example.json").read_text(encoding="utf-8"))
        profile["camera_url"] = camera_url
        profile["robot_address"] = robot_address
        profile["rotate"] = rotate
    for key, value in (("firmware", firmware), ("code_version", code)):
        if value:
            profile[key] = value
    target.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {target}")


def write_runs_settings(dest: Path, remote: str, branch: str, force: bool) -> None:
    target = dest / "src" / "robot" / "runs.json"
    if target.exists() and not force:
        print(f"Keeping the existing {target} (pass --force-profile to rewrite it)")
        return
    target.write_text(json.dumps({"remote": remote, "branch": branch}, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {target}: each run is pushed to {remote} branch {branch}")


def write_launchers(dest: Path, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in LAUNCHERS:
        inner = dest / "tools" / "robot-loop" / name
        (folder / name).write_text(f'@call "{inner}" %*\r\n', encoding="ascii")
        print(f"Wrote the launcher {folder / name}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dest", type=Path, required=True, help="folder to install the loop into")
    parser.add_argument("--launchers", type=Path, help="folder for the two one-line launchers, such as the Desktop")
    parser.add_argument("--camera-url", default=DEFAULT_CAMERA_URL, help="the phone camera's MJPEG stream")
    parser.add_argument("--robot-address", default=DEFAULT_ROBOT_ADDRESS, help="the robot's address")
    parser.add_argument("--rotate", type=int, default=DEFAULT_ROTATE, choices=[0, 90, 180, 270])
    parser.add_argument("--runs-remote", default=DEFAULT_RUNS_REMOTE, help="git repository that receives each run")
    parser.add_argument("--runs-branch", default=DEFAULT_RUNS_BRANCH, help="branch of --runs-remote for the runs")
    parser.add_argument("--firmware", help="the robot's firmware version (commit) as flashed, written to the profile and each run's log")
    parser.add_argument("--code-version", action="store_true", help="write the commit this install is made from to the profile and each run's log")
    parser.add_argument("--force-profile", action="store_true", help="rewrite profile.json and runs.json if they exist")
    parser.add_argument("--skip-weights", action="store_true", help="do not download YOLO26n now")
    parser.add_argument("--into-this-python", action="store_true",
                        help="install the packages into the Python running this script, with no .venv-detector "
                             "(the portable zip: a venv records its folder, so it stops working when moved)")
    args = parser.parse_args(argv)

    dest = args.dest.resolve()
    copy_loop(dest)

    py = Path(sys.executable) if args.into_this_python else dest / ".venv-detector" / "Scripts" / "python.exe"
    if not py.exists():
        print("Creating the Python environment")
        run([sys.executable, "-m", "venv", dest / ".venv-detector"])
    print("Installing the pinned CPU PyTorch, torchvision and Ultralytics")
    # A portable build ships no .pyc: pip would compile them with this computer's folder names inside.
    run([py, "-m", "pip", "install", "--disable-pip-version-check", *(["--no-compile"] if args.into_this_python else []),
         "--index-url", "https://download.pytorch.org/whl/cpu", "--extra-index-url", "https://pypi.org/simple",
         "-r", dest / PINNED])

    if not args.skip_weights:
        print("Downloading YOLO26n (needs the Internet once)")
        weights = dest / "src" / "robot" / WEIGHTS_NAME
        check = ("import sys; from ultralytics import YOLO; "
                 "YOLO(sys.argv[1]); print('YOLO26n loads from', sys.argv[1])")
        run([py, "-c", check, weights], cwd=dest)

    print("Checking that the five-class item model loads")
    check = ("from PIL import Image; from src.robot import item_class; c = item_class.ItemClassifier(); "
             "c.probabilities(Image.new('RGB', (64, 64))); "
             "print('Five-class model runs:', ', '.join(c.classes), 'from', item_class.MODEL_DIR)")
    run([py, "-c", check], cwd=dest)

    code = code_version() if args.code_version else None
    if args.code_version and not code:
        print("No code version: this copy has no git history and no stamped code-version.txt")
    write_profile(dest, args.camera_url, args.robot_address, args.rotate, args.force_profile,
                  args.firmware, code)
    write_runs_settings(dest, args.runs_remote, args.runs_branch, args.force_profile)
    if args.launchers:
        write_launchers(dest, args.launchers.resolve())
    if not shutil.which("git"):
        print(f"Git is not installed: each run's log and pictures stay in {dest / 'src' / 'robot' / 'logs'}. "
              "To copy them off after each run, install Git for Windows (https://git-scm.com/download/win).")
    print("Done. Watch runs with no robot connection. Live can move the wheels.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
