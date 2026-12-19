"""Intent (the captain's ask): "make an installer for other laptops, just in case that this device is
not available for use next time". tools/laptop-setup/Install-HarveyRobot.cmd sets up the robot loop,
its page on 127.0.0.1:8765 and YOLO26n on a Windows laptop that has no Python, from a ZIP download of
the repository; it runs only a Python download that matches its pinned SHA-256, and the install holds
no Wi-Fi password, secrets.h, .env or firmware .bin file.

A release offers the setup as its own zip, built by tools/laptop-setup/build_setup.py with only the
files the setup installs ("like when we open released, can we see both the installer and the zip").

The download tests serve a stand-in file on this computer and need no Internet. The setup zip test
builds from the committed HEAD, so commit first.

The end-to-end test downloads about 250 MB and takes about 20 minutes, so it runs only with
HARVEYROBOT_SETUP_E2E=1. It runs the setup zip of HEAD from a fresh folder, with a scratch user profile
(home, AppData and temp folders) and a PATH holding only Windows' own folders, so no Python, Git, pip
cache or setting of this computer takes part. Then it runs the Desktop watch launcher against a
stand-in camera serving real robot camera frames and reads the page. HARVEYROBOT_SETUP_KEEP=<folder>
keeps that folder afterwards.

Run from the repository root: python -m unittest tests.tools.test_laptop_setup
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tests.tools.standin_camera import StandinCamera

ROOT = Path(__file__).resolve().parents[2]
SETUP = Path("tools") / "laptop-setup"
FRAMES = ROOT / "tests" / "robot" / "frames" / "items"
WINDOWS = sys.platform == "win32"
PAGE = "http://127.0.0.1:8765"

_spec = importlib.util.spec_from_file_location("build_setup", ROOT / SETUP / "build_setup.py")
build_setup = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_setup)


def get_python(folder, url):
    """get_python.ps1 as Install-HarveyRobot.cmd runs it, with the download address replaced."""
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                           str(ROOT / SETUP / "get_python.ps1"), "-Folder", str(folder), "-Url", url],
                          capture_output=True, text=True, timeout=120)


class OneFile:
    """Serves the given bytes at any path on this computer, as nuget.org would serve the package."""

    def __init__(self, body):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d/python.3.12.10.nupkg" % self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()


@unittest.skipUnless(WINDOWS, "Install-HarveyRobot.cmd runs on Windows")
class PythonDownload(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name) / "HarveyRobotLoop" / "python"

    def test_a_download_that_is_not_the_pinned_file_is_deleted_unopened(self):
        # A zip in the package's layout, holding a python.exe that is not the pinned one.
        package = self.folder.parent.parent / "tampered.nupkg"
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("tools/python.exe", b"MZ not the Python Software Foundation's build")
        with OneFile(package.read_bytes()) as server:
            done = get_python(self.folder, server.url)
        self.assertEqual(done.returncode, 4, done.stdout + done.stderr)
        self.assertIn("PROBLEM: The downloaded Python is not the expected file", done.stdout)
        self.assertEqual(list(self.folder.parent.iterdir()), [])

    def test_a_download_that_cannot_reach_its_server_says_so_and_leaves_nothing(self):
        with OneFile(b"") as server:
            url = server.url
        done = get_python(self.folder, url)
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertIn("PROBLEM: Python could not be downloaded", done.stdout)
        self.assertEqual(list(self.folder.parent.iterdir()), [])


def clean_env(profile):
    """This computer's Windows settings with a new, empty user profile and no programs on PATH but
    Windows' own: no Python, Git or pip cache of this computer can take part."""
    system_root = os.environ["SystemRoot"]
    system32 = os.path.join(system_root, "System32")
    env = {name: os.environ[name] for name in ("SystemRoot", "SystemDrive", "windir", "ComSpec", "PATHEXT", "OS",
                                               "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER",
                                               "NUMBER_OF_PROCESSORS") if name in os.environ}
    env["PATH"] = ";".join([system32, system_root, os.path.join(system32, "Wbem"),
                            os.path.join(system32, "WindowsPowerShell", "v1.0")])
    folders = {"USERPROFILE": profile, "APPDATA": profile / "AppData" / "Roaming",
               "LOCALAPPDATA": profile / "AppData" / "Local", "TEMP": profile / "AppData" / "Local" / "Temp",
               "TMP": profile / "AppData" / "Local" / "Temp"}
    for name, folder in folders.items():
        folder.mkdir(parents=True, exist_ok=True)
        env[name] = str(folder)
    env["HOMEDRIVE"], env["HOMEPATH"] = profile.drive, str(profile)[len(profile.drive):]
    env["HARVEYROBOT_LOOP_DIR"] = str(profile / "HarveyRobotLoop")
    # A launcher whose loop runs with --open would start this computer's browser. Python's webbrowser
    # runs BROWSER instead, and this one only notes the address.
    opener = profile / "open-page.cmd"
    opener.write_text('@echo %1>>"%~dp0opened-pages.txt"\r\n', encoding="ascii")
    env["BROWSER"] = str(opener)
    return env


def head_commit():
    return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                          check=True).stdout.strip()


def unzip_setup(work):
    """The setup zip of HEAD, as a release offers it, extracted in Downloads. Returns (folder, names
    inside the zip)."""
    if build_setup.main(["--out", str(work / "out")]) != 0:
        raise AssertionError("build_setup.py made no zip")
    with zipfile.ZipFile(work / "out" / f"{build_setup.TOP}-{head_commit()}.zip") as opened:
        names = opened.namelist()
        opened.extractall(work / "Downloads")
    return work / "Downloads" / build_setup.TOP, names


# install.py's own copy step: it stops at the first file the folder it is run from lacks.
COPY_LOOP = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import install; "
             "install.copy_loop(Path(sys.argv[2]))")


class SetupZip(unittest.TestCase):
    def test_the_setup_zip_holds_every_file_the_setup_copies_and_nothing_else(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        work = Path(directory.name)
        folder, names = unzip_setup(work)

        self.assertIn(f"{build_setup.TOP}/Install-HarveyRobot.cmd", names)
        self.assertEqual((folder / "tools" / "robot-loop" / "code-version.txt").read_text().strip(), head_commit())
        dest = work / "HarveyRobotLoop"
        copied = subprocess.run([sys.executable, "-c", COPY_LOOP, str(folder / "tools" / "robot-loop"), str(dest)],
                                capture_output=True, text=True)
        self.assertEqual(copied.returncode, 0, copied.stderr)
        self.assertTrue((dest / "models" / "five_class" / "five_class_efficientnet_b0.pt").is_file())
        self.assertTrue((dest / "src" / "robot" / "run.py").is_file())
        tops = {name.split("/")[1] for name in names}
        self.assertEqual(tops, {"Install-HarveyRobot.cmd", "README.txt", "requirements-detector.txt", "models",
                                "src", "tools"})


def read_json(url):
    with urllib.request.urlopen(url, timeout=5) as answer:
        return json.loads(answer.read())


@unittest.skipUnless(WINDOWS and os.environ.get("HARVEYROBOT_SETUP_E2E") == "1",
                     "downloads about 250 MB; set HARVEYROBOT_SETUP_E2E=1 to run")
class CleanLaptop(unittest.TestCase):
    def setUp(self):
        keep = os.environ.get("HARVEYROBOT_SETUP_KEEP")
        if keep:
            self.work = Path(keep)
            shutil.rmtree(self.work, ignore_errors=True)
            self.work.mkdir(parents=True)
        else:
            directory = tempfile.TemporaryDirectory(prefix="hr-setup-", ignore_cleanup_errors=True)
            self.addCleanup(directory.cleanup)
            self.work = Path(directory.name)
        self.profile = self.work / "profile"
        self.dest = self.profile / "HarveyRobotLoop"
        self.desktop = self.profile / "Desktop"
        self.env = clean_env(self.profile)

    def transcript(self, name, text):
        (self.work / name).write_text(text, encoding="utf-8")

    def test_the_setup_zip_installs_and_the_watch_launcher_serves_the_page(self):
        folder, _ = unzip_setup(self.work)
        for batch in folder.rglob("*.cmd"):
            body = batch.read_bytes()
            self.assertEqual(body.count(b"\n"), body.count(b"\r\n"), "%s has LF line endings" % batch.name)

        commit = head_commit()
        with StandinCamera([frame.read_bytes() for frame in sorted(FRAMES.glob("*.jpg"))], fps=10) as camera:
            setup = subprocess.run(
                ["cmd", "/c", str(folder / "Install-HarveyRobot.cmd"), "--launchers", str(self.desktop),
                 "--camera-url", camera.url, "--runs-remote", str(self.work / "runs.git")],
                env=self.env, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace",
                timeout=3600)
            self.transcript("setup-transcript.txt", setup.stdout + setup.stderr)
            self.assertEqual(setup.returncode, 0, setup.stdout[-3000:] + setup.stderr[-3000:])
            self.assertIn("Python 3.12.10 is ready", setup.stdout)
            self.assertIn("Git is not installed", setup.stdout)

            profile = json.loads((self.dest / "src" / "robot" / "profile.json").read_text(encoding="utf-8"))
            self.assertEqual((profile["camera_url"], profile["code_version"]), (camera.url, commit))
            self.assertTrue((self.dest / "src" / "robot" / "yolo26n.pt").is_file())
            installed = [p for p in self.dest.rglob("*") if p.is_file()
                         and p.relative_to(self.dest).parts[0] not in ("python", ".venv-detector")]
            for path in installed:
                self.assertFalse(path.name == "secrets.h" or path.name.endswith((".env", ".bin")), path)

            state, page = self.watch_through_the_desktop_launcher()
        self.assertEqual((state["mode"], state["camera"]), ("watch", True))
        self.assertFalse(state["move"]["sent"])
        self.assertIsNotNone(state["move"]["policy_ms"])
        self.assertIn("HarveyRobot loop", page)
        self.assertEqual(set(camera.requests), {"/video"})

        logs = sorted((self.dest / "src" / "robot" / "logs").glob("watch-*.jsonl"))
        self.assertEqual(len(logs), 1)
        lines = [json.loads(line) for line in logs[0].read_text(encoding="utf-8").splitlines()]
        session = next(line for line in lines if line["event"] == "session")
        self.assertEqual((session["test_id"], session["versions"]["code"]), ("setup-e2e", commit))
        results = {line["result"] for line in lines if line["event"] == "command"}
        self.assertTrue(results)
        self.assertNotIn("sent", results)

    def watch_through_the_desktop_launcher(self):
        """Starts HarveyRobot-watch.cmd from the Desktop folder as a double-click would, waits for a
        decided frame on the page, reads the page, then quits the run. Returns (state, page HTML)."""
        launcher = subprocess.Popen(["cmd", "/c", str(self.desktop / "HarveyRobot-watch.cmd")], env=self.env,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = []
        reader = threading.Thread(target=lambda: output.extend(launcher.stdout), daemon=True)
        reader.start()
        try:
            launcher.stdin.write(b"setup-e2e\r\n")
            launcher.stdin.flush()
            state, deadline = None, time.monotonic() + 180
            while time.monotonic() < deadline:
                try:
                    state = read_json(PAGE + "/state.json")
                except OSError:
                    state = None
                if state and state["camera"] and state["move"]:
                    break
                time.sleep(0.5)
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
        return state, page


if __name__ == "__main__":
    unittest.main()
