"""Copies each robot loop run's log and pictures off this computer by pushing them to a git repository.

    python tools/robot-loop/copy_runs.py [--root FOLDER]

The launchers call it after every watch or live run. It reads `src/robot/runs.json` under the root
({"remote": "<git address>", "branch": "<branch>"}, written by install.py), keeps a clone of that
branch in `runs-repo` under the root, copies each run from `src/robot/logs` into it under `runs/`,
commits what is new and pushes. Only `.jsonl` logs and the `.jpg` files of each run's `-pictures`
folder are copied, so nothing else in the folder (a profile, a firmware file, a password) can leave
this computer. A run copied while offline stays committed here, and the next call that reaches the
remote pushes it. Nothing is deleted from the logs folder.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SETTINGS = Path("src") / "robot" / "runs.json"
LOGS = Path("src") / "robot" / "logs"
REPO_NAME = "runs-repo"
# Commits name the loop, not a person: the laptop that pushes may have no git identity of its own.
AUTHOR = ("HarveyRobot runs", "runs@harveyrobot.invalid")
PUSH_TIMEOUT_S = 300  # long enough for a one-time sign-in window, short enough not to hang the console


class CopyError(Exception):
    pass


def load_settings(root):
    path = Path(root) / SETTINGS
    if not path.exists():
        return None
    settings = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(settings, dict) or not settings.get("remote") or not settings.get("branch"):
        raise CopyError("%s needs remote and branch" % SETTINGS)
    return settings


def git(repo, *args, timeout=60, check=True):
    # Output is captured, so a question typed in the console could never be answered: git's own
    # sign-in window (Git Credential Manager on Windows) still opens.
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=timeout, env=env)
    if check and done.returncode:
        raise CopyError("git %s failed: %s" % (args[0], (done.stderr or done.stdout).strip().splitlines()[-1:]))
    return done


def runs_in(logs):
    """(source, path under runs/) for each log and picture; nothing else is ever listed."""
    found = []
    for log in sorted(Path(logs).glob("*.jsonl")):
        found.append((log, Path(log.name)))
        pictures = log.with_name(log.stem + "-pictures")
        for picture in sorted(pictures.glob("*.jpg")) if pictures.is_dir() else []:
            found.append((picture, Path(pictures.name) / picture.name))
    return found


def prepare(repo, settings):
    """The clone, created on first use, with the remote's newest commits under any made here."""
    if not (repo / ".git").exists():
        repo.mkdir(parents=True, exist_ok=True)
        git(repo, "init", "-q", "-b", settings["branch"])
        git(repo, "remote", "add", "origin", settings["remote"])
        git(repo, "config", "user.name", AUTHOR[0])
        git(repo, "config", "user.email", AUTHOR[1])
    branch = settings["branch"]
    # Offline, or a branch the first push will create: carry on with what is here.
    if git(repo, "fetch", "-q", "origin", branch, timeout=PUSH_TIMEOUT_S, check=False).returncode:
        return
    if git(repo, "rev-parse", "-q", "--verify", "HEAD", check=False).returncode:
        git(repo, "reset", "-q", "--hard", "origin/" + branch)
    elif git(repo, "rebase", "-q", "origin/" + branch, check=False).returncode:
        # Left half done, every later call would fail too; the runs stay committed here either way.
        git(repo, "rebase", "--abort", check=False)
        raise CopyError("the runs here and on the remote could not be put in one line")


def copy_runs(root=ROOT):
    """Returns (runs copied in this call, whether the remote now holds every commit), or raises CopyError."""
    root = Path(root)
    settings = load_settings(root)
    if settings is None:
        raise CopyError("runs are not copied off: %s is missing (see tools/robot-loop/README.md)" % SETTINGS)
    repo = root / REPO_NAME
    prepare(repo, settings)
    added = set()
    for source, relative in runs_in(root / LOGS):
        target = repo / "runs" / relative
        if target.exists() and target.stat().st_size == source.stat().st_size:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        added.add(relative.parts[0].replace("-pictures", "").replace(".jsonl", ""))
    if added:
        git(repo, "add", "runs")
        git(repo, "commit", "-q", "-m", "Add runs " + ", ".join(sorted(added)))
    if git(repo, "rev-parse", "-q", "--verify", "HEAD", check=False).returncode:
        return 0, True  # no run yet, nothing to push
    pushed = git(repo, "push", "-q", "origin", "HEAD:" + settings["branch"], timeout=PUSH_TIMEOUT_S, check=False)
    return len(added), pushed.returncode == 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="the loop's folder (default: the one holding this file)")
    args = parser.parse_args(argv)
    try:
        added, pushed = copy_runs(args.root)
    except (CopyError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        print("Runs not copied off: %s" % error)
        return 1
    settings = load_settings(args.root)
    if pushed:
        print("Runs copied off: %d new, all pushed to %s branch %s" % (added, settings["remote"], settings["branch"]))
        return 0
    print("Runs not copied off yet: %d new, saved in %s; the next run tries the push again"
          % (added, Path(args.root) / REPO_NAME))
    return 1


if __name__ == "__main__":
    sys.exit(main())
