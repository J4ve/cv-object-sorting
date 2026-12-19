"""Intent (the Saturday demo plan's must-fix: the demo starts from the Desktop): the launchers that
install.py lays out run the sort-by-class mission, and the installed copy holds the five-class
model it names items with and every script the launchers call. Later ask (the robot's owner: one
file to double-click that runs the loop from the repository's own code, not a copy): install.py
can set the loop up in the repository itself. Only install.py's file copy runs here: nothing is
installed or downloaded, and nothing is sent to the robot.

Run from the repository root: python -m unittest tests.tools.test_install_loop
"""
import importlib.util
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("install", ROOT / "tools" / "robot-loop" / "install.py")
install = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install)

# Loads the policy the way run.py does, from the installed folder, and says what it is and where its
# item model is read from.
WHAT_RUNS = ("import sys; from src.robot.run import load_policy; from src.robot import item_class; "
             "print(type(load_policy(sys.argv[1])).__name__); print(item_class.MODEL_DIR)")


class InstalledLoop(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dest = Path(directory.name).resolve()
        install.copy_loop(self.dest)

    def launcher(self, name):
        return (self.dest / "tools" / "robot-loop" / name).read_text(encoding="utf-8")

    def test_both_launchers_start_the_sort_by_class_mission_with_the_installed_model(self):
        for name in install.LAUNCHERS:
            with self.subTest(name):
                policy = re.search(r"run\.py (?:watch|live) --policy (\S+)", self.launcher(name)).group(1)
                found = subprocess.run([sys.executable, "-c", WHAT_RUNS, policy], cwd=self.dest,
                                       capture_output=True, text=True, check=True).stdout.splitlines()
                self.assertEqual(found[0], "SortingMission")
                self.assertEqual(Path(found[1]).resolve(), self.dest / "models" / "five_class")
        for name in ("five_class_efficientnet_b0.pt", "five_class.json"):
            installed = self.dest / "models" / "five_class" / name
            self.assertEqual(installed.read_bytes(), (ROOT / "models" / "five_class" / name).read_bytes(), name)

    def test_every_script_a_launcher_runs_is_installed(self):
        for name in install.LAUNCHERS:
            with self.subTest(name):
                scripts = re.findall(r'"%PY%" (\S+\.py)', self.launcher(name))
                self.assertGreaterEqual(len(scripts), 3, scripts)   # run.py, copy_runs.py, make_photos.py
                missing = [s for s in scripts if not (self.dest / s.replace("\\", "/")).is_file()]
                self.assertEqual(missing, [])


class InPlace(unittest.TestCase):
    def test_setting_up_the_repository_itself_copies_nothing_and_does_not_fail(self):
        # HarveyRobot.cmd's first run passes the repository's own folder, written with a trailing
        # dot, as --dest; install.py's main resolves it before the copy.
        launcher = ROOT / "tools" / "robot-loop" / "HarveyRobot-watch.cmd"
        before = (launcher.stat().st_mtime_ns, launcher.read_bytes())
        install.copy_loop((ROOT / ".").resolve())
        self.assertEqual((launcher.stat().st_mtime_ns, launcher.read_bytes()), before)


if __name__ == "__main__":
    unittest.main()
