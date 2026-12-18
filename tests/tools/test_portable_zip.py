"""Intent (the captain's choice to build an offline zip beside the installer for other laptops): the
portable zip made by tools/laptop-setup/build_portable.py holds Python, the packages and YOLO26n,
runs from any folder it is unzipped to with no Internet, and never holds the robot's secrets.h,
its Wi-Fi password, a firmware .bin, lsdata or .env files, or camera frames. Nor does it hold
AI instruction files such as AGENTS.md or CLAUDE.md (the captain's rule for files handed to them).

The content tests need no download. The offline test needs a built zip: it runs only with
HARVEYROBOT_PORTABLE_E2E=1, and builds one (about 250 MB downloaded unless pip's cache holds it)
unless HARVEYROBOT_PORTABLE_ZIP names one already built. It unzips into a fresh folder named like a
second browser download ("... (1)"), with a scratch user profile and only Windows' own folders on
PATH, refuses every network call of the zip's Python to anything but this computer, and runs the
zip's own watch launcher against a stand-in camera serving real robot camera frames.
HARVEYROBOT_PORTABLE_KEEP=<folder> keeps that folder afterwards.

Run from the repository root: python -m unittest tests.tools.test_portable_zip
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path

from tests.tools.standin_camera import StandinCamera
from tests.tools.test_laptop_setup import PAGE, clean_env, read_json

ROOT = Path(__file__).resolve().parents[2]
FRAMES = ROOT / "tests" / "robot" / "frames" / "items"
WINDOWS = sys.platform == "win32"

spec = importlib.util.spec_from_file_location("build_portable", ROOT / "tools" / "laptop-setup" / "build_portable.py")
build_portable = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_portable)


class Contents(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.folder = self.work / "HarveyRobotLoop"
        self.frame = sorted(FRAMES.glob("*.jpg"))[0]
        # A folder as the build leaves it: the loop, a package and a picture that ships inside one.
        for rel in ("src/robot/run.py", "src/robot/goto_item.py", "tools/robot-loop/copy_runs.py"):
            (self.folder / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, self.folder / rel)
        package = self.folder / "python" / "Lib" / "site-packages" / "ultralytics" / "assets"
        package.mkdir(parents=True)
        (package / "bus.jpg").write_bytes(b"\xff\xd8\xff\xe0 a picture that ships inside the package")

    def found(self):
        return {rel.as_posix() for rel, why in
                build_portable.forbidden(self.folder, build_portable.camera_frames(), [self.work])}

    def add(self, rel, body):
        path = self.folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)

    def test_a_folder_with_only_the_loop_and_packages_may_be_shared(self):
        self.assertEqual(self.found(), set())

    def test_each_file_that_must_never_be_shared_stops_the_build(self):
        secrets = (ROOT / "firmware" / "HarveyRobot" / "secrets.example.h").read_bytes()
        frame = self.frame.read_bytes()
        cases = {
            "src/robot/secrets.h": secrets,
            "firmware/HarveyRobot/secrets.example.h": secrets,
            "AGENTS.md": (ROOT / "AGENTS.md").read_bytes(),
            "src/robot/CLAUDE.md": (ROOT / "CLAUDE.md").read_bytes(),
            ".claude/settings.json": b"{}",
            "lsdata/.env": b"LABEL_STUDIO_API_KEY=0123456789abcdef\n",
            "lsdata/export.json": b"[]",
            "tools/robot-loop/robot.env": b"ROBOT_TOKEN=0123456789abcdef\n",
            "src/robot/HarveyRobot.ino.bin": b"\xe9\x03\x02\x20 firmware image",
            "src/robot/logs/watch-20261218-082009.jsonl": b'{"event": "session"}\n',
            "src/robot/logs/watch-20261218-082009-frames/000001.jpg": frame,
            "python/Lib/site-packages/ultralytics/assets/robot.png": frame,
            "src/robot/last.jpg": frame,
            "python/Lib/site-packages/pkg-1.0.dist-info/direct_url.json":
                json.dumps({"url": self.work.as_uri()}).encode("utf-8"),
            "python/Scripts/yolo.exe": b"MZ launcher #!" + str(self.work / "python" / "python.exe").encode("utf-8"),
            "python/Lib/site-packages/pkg/__pycache__/__init__.cpython-312.pyc":
                str(self.work / "python" / "Lib" / "site-packages" / "pkg" / "__init__.py").encode("utf-16-le"),
        }
        for rel, body in cases.items():
            with self.subTest(rel):
                self.add(rel, body)
                self.assertEqual(self.found(), {rel})
                (self.folder / rel).unlink()


def offline_guard(site_packages):
    """A sitecustomize.py, added only to the test's unzipped copy, that refuses every name lookup and
    connection of that Python to anything but this computer, as a laptop with no Internet would, and
    writes each refusal to the file HARVEYROBOT_OFFLINE_LOG names."""
    (site_packages / "sitecustomize.py").write_text('''import os, socket, sys
LOG = os.environ.get("HARVEYROBOT_OFFLINE_LOG")
LOCAL = {"127.0.0.1", "localhost", "::1", "0.0.0.0", "", None}

def _host(value):
    return value.decode() if isinstance(value, bytes) else value

def _refuse(event, host):
    with open(LOG, "a", encoding="utf-8") as log:
        log.write("%s %s\\n" % (event, host))

def _hook(event, args):
    if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex", "socket.gethostbyaddr"):
        host = _host(args[0])
        if host not in LOCAL:
            _refuse(event, host)
            raise socket.gaierror(11001, "getaddrinfo failed (no Internet in this test)")
    elif event in ("socket.connect", "socket.sendto"):
        address = args[1] if event == "socket.connect" else args[-1]
        host = _host(address[0]) if isinstance(address, tuple) else address
        if host not in LOCAL:
            _refuse(event, host)
            raise OSError(10051, "network unreachable (no Internet in this test)")

if LOG:
    sys.addaudithook(_hook)
''', encoding="utf-8")


@unittest.skipUnless(WINDOWS and os.environ.get("HARVEYROBOT_PORTABLE_E2E") == "1",
                     "needs a built portable zip; set HARVEYROBOT_PORTABLE_E2E=1 to run")
class Offline(unittest.TestCase):
    def setUp(self):
        keep = os.environ.get("HARVEYROBOT_PORTABLE_KEEP")
        if keep:
            self.work = Path(keep)
            shutil.rmtree(self.work, ignore_errors=True)
            self.work.mkdir(parents=True)
        else:
            directory = tempfile.TemporaryDirectory(prefix="hr-portable-test-", ignore_cleanup_errors=True)
            self.addCleanup(directory.cleanup)
            self.work = Path(directory.name)

    def transcript(self, name, text):
        (self.work / name).write_text(text, encoding="utf-8")

    def built_zip(self):
        named = os.environ.get("HARVEYROBOT_PORTABLE_ZIP")
        if named:
            return Path(named)
        self.assertEqual(build_portable.main(["--out", str(self.work / "out")]), 0)
        return next((self.work / "out").glob("HarveyRobotLoop-portable-*.zip"))

    def test_the_zip_runs_offline_from_a_fresh_folder(self):
        package = self.built_zip()
        commit = package.stem.rsplit("-", 1)[1]
        unzipped = self.work / "Downloads" / (package.stem + " (1)")
        with zipfile.ZipFile(package) as opened:
            opened.extractall(unzipped)
        folder = unzipped / "HarveyRobotLoop"
        self.assertEqual(build_portable.forbidden(folder, build_portable.camera_frames(), [Path.home()]), [])
        self.assertFalse((folder / ".venv-detector").exists())

        profile_folder = self.work / "profile"
        env = clean_env(profile_folder)
        env.pop("HARVEYROBOT_LOOP_DIR")
        refusals = self.work / "refused.txt"
        env["HARVEYROBOT_OFFLINE_LOG"] = str(refusals)
        offline_guard(folder / "python" / "Lib" / "site-packages")

        profile_path = folder / "src" / "robot" / "profile.json"
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        self.assertEqual(profile["code_version"], commit)
        with StandinCamera([frame.read_bytes() for frame in sorted(FRAMES.glob("*.jpg"))], fps=10) as camera:
            profile["camera_url"] = camera.url
            profile_path.write_text(json.dumps(profile, indent=2), encoding="utf-8")
            state, page, first_move_s = self.watch(folder, env)
        self.assertEqual((state["mode"], state["camera"]), ("watch", True))
        self.assertFalse(state["move"]["sent"])
        self.assertIn("HarveyRobot loop", page)
        self.assertEqual(set(camera.requests), {"/video"})
        self.transcript("timing.txt", "first decided move %.0f s after the launcher started\n" % first_move_s)

        logs = sorted((folder / "src" / "robot" / "logs").glob("watch-*.jsonl"))
        self.assertEqual(len(logs), 1)
        lines = [json.loads(line) for line in logs[0].read_text(encoding="utf-8").splitlines()]
        session = next(line for line in lines if line["event"] == "session")
        self.assertEqual((session["test_id"], session["versions"]["code"]), ("portable-offline", commit))
        results = {line["result"] for line in lines if line["event"] == "command"}
        self.assertTrue(results)
        self.assertNotIn("sent", results)
        # The loop decided above although every call beyond this computer was refused; these are the calls.
        refused = refusals.read_text(encoding="utf-8") if refusals.exists() else ""
        self.transcript("refused-network.txt", refused)

    def watch(self, folder, env):
        """Starts the zip's own HarveyRobot-watch.cmd as a double-click would, waits for a decided
        frame on the page, reads the page, then quits. Returns (state, page HTML, seconds to first move)."""
        began = time.monotonic()
        launcher = subprocess.Popen(["cmd", "/c", str(folder / "HarveyRobot-watch.cmd")], env=env,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = []
        reader = threading.Thread(target=lambda: output.extend(launcher.stdout), daemon=True)
        reader.start()
        try:
            launcher.stdin.write(b"portable-offline\r\n")
            launcher.stdin.flush()
            state, deadline = None, time.monotonic() + 300
            while time.monotonic() < deadline:
                try:
                    state = read_json(PAGE + "/state.json")
                except OSError:
                    state = None
                if state and state["camera"] and state["move"]:
                    break
                time.sleep(0.5)
            first_move_s = time.monotonic() - began
            self.assertTrue(state and state["move"], b"".join(output).decode(errors="replace")[-3000:])
            with urllib.request.urlopen(PAGE + "/", timeout=5) as answer:
                page = answer.read().decode("utf-8")
            launcher.stdin.write(b"quit\r\n")
            launcher.stdin.flush()
            launcher.stdin.close()
            launcher.wait(timeout=120)
        finally:
            if launcher.poll() is None:
                # The end of its input quits the run, so the loop under cmd.exe never outlives the test.
                launcher.stdin.close()
                try:
                    launcher.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    launcher.kill()
            reader.join(10)
            self.transcript("watch-transcript.txt", b"".join(output).decode(errors="replace"))
        return state, page, first_move_s


if __name__ == "__main__":
    unittest.main()
