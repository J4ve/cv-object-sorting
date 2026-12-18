"""Intent (a later ask of the picture-saving work): after each watch or live run, that run's log and
saved pictures are copied off the laptop automatically, so nothing is lost if the laptop dies, and
the copy never carries secrets.h, the Wi-Fi password or firmware .bin files.

The remote is a local bare git repository; nothing leaves this computer.

Run from the repository root: python -m unittest tests.tools.test_copy_runs
"""
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
FRAMES = ROOT / "tests" / "robot" / "frames" / "items"

_spec = importlib.util.spec_from_file_location("copy_runs", ROOT / "tools" / "robot-loop" / "copy_runs.py")
copy_runs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(copy_runs)


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def log_of(n_first):
    """Two command lines in the loop's log format, as a watch run writes them."""
    lines = [{"schema": 1, "n": n_first + i, "event": "command", "t_s": 12.5 + i, "clock": "laptop_monotonic",
              "state": "armed", "command": "S", "speed": 0, "reason": "no target", "frame_id": 40 + i,
              "result": "not sent: no-motion replay"} for i in range(2)]
    return "".join(json.dumps(line) + "\n" for line in lines)


class Rig:
    """A loop folder as install.py lays it out, and a bare repository standing in for the remote."""

    def __init__(self, folder, branch="robot-runs", remote_exists=True):
        self.root = Path(folder) / "HarveyRobotLoop"
        self.logs = self.root / "src" / "robot" / "logs"
        self.logs.mkdir(parents=True)
        self.remote = Path(folder) / "remote.git"
        self.branch = branch
        if remote_exists:
            self.make_remote()
        (self.root / "src" / "robot" / "runs.json").write_text(
            json.dumps({"remote": str(self.remote), "branch": branch}), encoding="utf-8")

    def make_remote(self):
        git("init", "-q", "--bare", "-b", "main", str(self.remote))

    def add_run(self, stem, frames=("frame-2.jpg", "frame-3.jpg")):
        (self.logs / (stem + ".jsonl")).write_text(log_of(5), encoding="utf-8")
        pictures = self.logs / (stem + "-pictures")
        pictures.mkdir()
        for index, name in enumerate(frames):
            (pictures / ("%06d-S.jpg" % (5 + index))).write_bytes((FRAMES / name).read_bytes())
        return pictures

    def on_remote(self):
        return git("ls-tree", "-r", "--name-only", self.branch, cwd=self.remote).split()

    def blob(self, path):
        return subprocess.run(["git", "show", "%s:%s" % (self.branch, path)], cwd=self.remote,
                              capture_output=True, check=True).stdout

    def commits(self):
        return git("rev-list", "--count", self.branch, cwd=self.remote).strip()


class CopyRuns(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = directory.name

    def test_only_logs_and_pictures_leave_and_they_land_under_runs(self):
        rig = Rig(self.folder)
        pictures = rig.add_run("watch-20261217-150000-000001")
        # Files that must never leave, put where a careless copy would pick them up.
        (pictures / "secrets.h").write_text('#define WIFI_PASSWORD "hunter22"\n', encoding="utf-8")
        (rig.logs / "HarveyRobot.ino.bin").write_bytes(b"\xe9\x03\x02\x20firmware")
        (rig.logs / "profile.json").write_text('{"robot_address": "10.0.0.2"}', encoding="utf-8")
        self.assertEqual(copy_runs.copy_runs(rig.root), (1, True))
        self.assertEqual(sorted(rig.on_remote()), [
            "runs/watch-20261217-150000-000001-pictures/000005-S.jpg",
            "runs/watch-20261217-150000-000001-pictures/000006-S.jpg",
            "runs/watch-20261217-150000-000001.jsonl"])
        self.assertEqual(rig.blob("runs/watch-20261217-150000-000001-pictures/000006-S.jpg"),
                         (FRAMES / "frame-3.jpg").read_bytes())
        self.assertEqual(rig.blob("runs/watch-20261217-150000-000001.jsonl"), log_of(5).encode("utf-8"))

    def test_a_runs_recorded_frames_never_leave_the_laptop(self):
        # Later ask (run recording): raw frames, frames.csv and run.json stay where the run was made.
        rig = Rig(self.folder)
        rig.add_run("watch-20261217-160000-000002")
        frames = rig.logs / "watch-20261217-160000-000002-frames"
        frames.mkdir()
        (frames / "000005.jpg").write_bytes((FRAMES / "frame-1.jpg").read_bytes())
        (frames / "frames.csv").write_text("file,t_s,frame_id,n,segment\n000005.jpg,12.5,40,5,1\n", encoding="utf-8")
        (frames / "run.json").write_text('{"profile": {"rotate": 90}}', encoding="utf-8")
        (rig.logs / "replay-20261217-160500-000003-SIMULATION-compare.csv").write_text("segment\n", encoding="utf-8")
        copy_runs.copy_runs(rig.root)
        self.assertEqual(sorted(rig.on_remote()), [
            "runs/watch-20261217-160000-000002-pictures/000005-S.jpg",
            "runs/watch-20261217-160000-000002-pictures/000006-S.jpg",
            "runs/watch-20261217-160000-000002.jsonl"])

    def test_a_run_made_offline_is_pushed_by_the_next_run(self):
        rig = Rig(self.folder, remote_exists=False)
        rig.add_run("live-20261217-150000-000001")
        self.assertEqual(copy_runs.copy_runs(rig.root), (1, False))
        rig.make_remote()
        rig.add_run("live-20261217-151000-000002")
        self.assertEqual(copy_runs.copy_runs(rig.root), (1, True))
        self.assertEqual(sorted(name for name in rig.on_remote() if name.endswith(".jsonl")),
                         ["runs/live-20261217-150000-000001.jsonl", "runs/live-20261217-151000-000002.jsonl"])

    def test_a_call_with_nothing_new_adds_no_commit(self):
        rig = Rig(self.folder)
        rig.add_run("watch-20261217-150000-000001")
        copy_runs.copy_runs(rig.root)
        self.assertEqual(copy_runs.copy_runs(rig.root), (0, True))
        self.assertEqual(rig.commits(), "1")

    def test_runs_land_on_top_of_what_the_remote_branch_already_holds(self):
        # A new GitHub repository made with a README holds one commit on main before any run.
        rig = Rig(self.folder, branch="main")
        with tempfile.TemporaryDirectory() as seed:
            git("clone", "-q", str(rig.remote), seed)
            Path(seed, "README.md").write_text("# Robot runs\n", encoding="utf-8")
            git("add", "README.md", cwd=seed)
            git("-c", "user.name=seed", "-c", "user.email=seed@example.invalid", "commit", "-q", "-m", "seed", cwd=seed)
            git("push", "-q", "origin", "HEAD:main", cwd=seed)
        rig.add_run("watch-20261217-150000-000001")
        self.assertEqual(copy_runs.copy_runs(rig.root), (1, True))
        self.assertIn("README.md", rig.on_remote())
        self.assertIn("runs/watch-20261217-150000-000001.jsonl", rig.on_remote())
        self.assertEqual(rig.commits(), "2")

    def test_main_says_where_the_runs_went(self):
        rig = Rig(self.folder)
        rig.add_run("watch-20261217-150000-000001")
        with mock.patch("builtins.print") as said:
            self.assertEqual(copy_runs.main(["--root", str(rig.root)]), 0)
        self.assertIn("all pushed to %s branch robot-runs" % rig.remote, said.call_args.args[0])

    def test_a_loop_folder_with_no_runs_settings_copies_nothing_and_says_why(self):
        rig = Rig(self.folder)
        (rig.root / "src" / "robot" / "runs.json").unlink()
        with mock.patch("builtins.print") as said:
            self.assertEqual(copy_runs.main(["--root", str(rig.root)]), 1)
        self.assertIn("runs.json is missing", said.call_args.args[0])
        self.assertFalse((rig.root / "runs-repo").exists())


if __name__ == "__main__":
    unittest.main()
