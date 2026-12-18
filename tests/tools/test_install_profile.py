"""Intent (run recording): install.py --firmware and --code-version write the declared firmware and
the installed commit into the laptop profile, so every run's log carries them, and a reinstall that
keeps the rest of the profile still refreshes them. Nothing is installed or downloaded here."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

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

    def test_a_reinstall_with_neither_leaves_the_profile_as_it_was(self):
        install.write_profile(self.dest, "http://10.0.0.5:4747/video", "10.0.0.6", 90, False, "9d6999d", None)
        before = self.target.read_bytes()
        install.write_profile(self.dest, "http://other:1/video", "other", 0, False)
        self.assertEqual(self.target.read_bytes(), before)

    def test_the_code_version_is_a_short_commit(self):
        self.assertRegex(install.code_version(), r"^[0-9a-f]{7,12}\+?$")


if __name__ == "__main__":
    unittest.main()
