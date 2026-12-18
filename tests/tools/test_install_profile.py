"""Intent (run recording): install.py --firmware and --code-version write the declared firmware and
the installed commit into the laptop profile, so every run's log carries them, and a reinstall that
keeps the rest of the profile still refreshes them. A laptop installed from a ZIP download of the
repository, which has no git history, still names its commit (the ask for an installer for other
laptops). Nothing is installed or downloaded here."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("install", ROOT / "tools" / "robot-loop" / "install.py")
install = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(install)


class Profile(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dest = Path(directory.name)
        (self.dest / "src" / "robot").mkdir(parents=True)
        self.target = self.dest / "src" / "robot" / "profile.json"

    def saved(self):
        return json.loads(self.target.read_text(encoding="utf-8"))

    def test_a_new_profile_carries_the_declared_firmware_and_code_version(self):
        install.write_profile(self.dest, "http://10.0.0.5:4747/video", "10.0.0.6", 90, False, "9d6999d", "abc1234")
        self.assertEqual((self.saved()["firmware"], self.saved()["code_version"]), ("9d6999d", "abc1234"))

    def test_a_kept_profile_keeps_its_addresses_and_takes_the_new_versions(self):
        install.write_profile(self.dest, "http://10.0.0.5:4747/video", "10.0.0.6", 90, False, "old1111", None)
        install.write_profile(self.dest, "http://other:1/video", "other", 0, False, "9d6999d", "abc1234")
        self.assertEqual(self.saved()["camera_url"], "http://10.0.0.5:4747/video")
        self.assertEqual((self.saved()["firmware"], self.saved()["code_version"]), ("9d6999d", "abc1234"))

    def test_a_new_profile_has_the_settings_floor_test_6_ran_with_and_resumes_short_camera_pauses(self):
        # Must-fix of the demo test plan: the installed profile capped speed at 150, so the mission's
        # forward step at 160 refused to start. A new profile carries the settings floor test 6 ran
        # with, kept in src/robot/examples/floor-test-6. Later ask (the robot's owner, after floor runs
        # ended on short camera pauses): it also resumes a run within 10 s of a camera pause.
        kept = json.loads((ROOT / "src" / "robot" / "examples" / "floor-test-6" / "profile.json").read_text(
            encoding="utf-8"))
        del kept["firmware"]  # written only when --firmware names the flashed version
        kept["resume_ms"] = 10000
        install.write_profile(self.dest, install.DEFAULT_CAMERA_URL, install.DEFAULT_ROBOT_ADDRESS,
                              install.DEFAULT_ROTATE, False)
        self.assertEqual(self.saved(), kept)

    def test_the_code_version_is_a_short_commit_marked_when_the_working_copy_has_edits(self):
        def git(clean):
            return lambda command, **kwargs: mock.Mock(stdout="" if clean and "status" in command else
                                                       "abc1234\n" if "rev-parse" in command else " M src/robot/run.py\n")
        (self.dest / ".git").mkdir()
        with mock.patch.object(install.shutil, "which", return_value="git"):
            with mock.patch.object(install.subprocess, "run", git(True)):
                self.assertEqual(install.code_version(self.dest), "abc1234")
            with mock.patch.object(install.subprocess, "run", git(False)):
                self.assertEqual(install.code_version(self.dest), "abc1234+")

    def test_a_zip_download_names_the_commit_git_stamped_into_it(self):
        stamped = self.dest / "tools" / "robot-loop" / "code-version.txt"
        stamped.parent.mkdir(parents=True)
        stamped.write_text("58d00c6\n", encoding="utf-8")
        self.assertEqual(install.code_version(self.dest), "58d00c6")

    def test_a_copy_with_neither_git_history_nor_a_stamp_names_no_commit(self):
        stamped = self.dest / "tools" / "robot-loop" / "code-version.txt"
        stamped.parent.mkdir(parents=True)
        stamped.write_text("$Format:%h$\n", encoding="utf-8")
        self.assertIsNone(install.code_version(self.dest))


if __name__ == "__main__":
    unittest.main()
