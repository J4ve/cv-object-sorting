"""Intent: the goal of the robot test tool change. A test run sends only stop or read requests,
times frame age with a screen flash, and reports measures with no verdict until limits exist.

Runs the real script in Windows PowerShell against loopback stand-ins. It opens no serial port
and contacts no device. The test runs open the flash window for about a minute in total.

    python -m unittest discover -s tests/tool
"""
import ctypes
import csv
import io
import json
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests" / "robot"))

from standins import RobotStandIn, _Server  # noqa: E402

TOOL = REPO / "tools" / "harveyrobot-test" / "HarveyRobotTest-v2.ps1"
STOP_LINE = "GET /cmd?d=S&s=0 HTTP/1.1"
POWERSHELL = shutil.which("powershell")


def jpeg(level):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (level, level, level)).save(out, "JPEG")
    return out.getvalue()


def flash_window():
    """Whether the tool's flash window is white now, and its rectangle; None when it is not open."""
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    user32.FindWindowW.restype = wintypes.HWND
    user32.GetDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    window = user32.FindWindowW(None, "HarveyRobot flash")
    if not window:
        return None
    rect = wintypes.RECT()
    user32.GetWindowRect(wintypes.HWND(window), ctypes.byref(rect))
    screen = wintypes.HDC(user32.GetDC(None))
    memory = wintypes.HDC(gdi32.CreateCompatibleDC(screen))
    bitmap = wintypes.HBITMAP(gdi32.CreateCompatibleBitmap(screen, rect.right - rect.left, rect.bottom - rect.top))
    gdi32.SelectObject(memory, bitmap)
    user32.PrintWindow(wintypes.HWND(window), memory, 0)
    pixel = gdi32.GetPixel(memory, 20, 20)
    gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(memory)
    user32.ReleaseDC(None, screen)
    return (pixel & 0xFF) > 128, (rect.left, rect.top, rect.right, rect.bottom)


class _FlashCameraHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        camera = self.server.owner
        dark, bright = jpeg(30), jpeg(220)
        # A camera that sees no screen still has sensor noise: a few grey levels, frame to frame.
        noise = [jpeg(level) for level in range(28, 33)]
        seen = []
        try:
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            while not camera.closed:
                state = flash_window()
                if state:
                    camera.window = state[1]
                now = time.monotonic()
                seen.append((now, bool(state and state[0] and not camera.blind)))
                while len(seen) > 1 and seen[1][0] <= now - camera.delay:
                    seen.pop(0)
                frame = random.choice(noise) if camera.blind else bright if seen[0][1] else dark
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")
                self.wfile.flush()
                time.sleep(0.03)
        except OSError:
            pass  # the tool closes the stream when its window ends

    def log_message(self, *args):
        pass


class FlashCamera(_Server):
    """A camera that sees only the flash window, and shows it `delay` seconds late."""

    def __init__(self, delay, blind=False):
        self.delay, self.blind, self.closed, self.window = delay, blind, False, None
        super().__init__(_FlashCameraHandler)

    def close(self):
        self.closed = True
        super().close()


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(rows)


@unittest.skipUnless(sys.platform == "win32" and POWERSHELL, "the tool needs Windows PowerShell")
class ToolCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.results = self.dir / "results"
        self.thresholds = self.dir / "thresholds.json"

    def setup_file(self, camera_url, address, test_check="", **robot):
        path = self.dir / "setup.json"
        path.write_text(json.dumps({
            "parts": {"camera": "cam", "laptop": "pc", "robot_board": "esp"},
            "network": {"label": "bench", "kind": "loopback"},
            "camera_url": camera_url,
            "robot": dict({"address_source": "typed", "address": address, "test_check": test_check}, **robot),
        }), encoding="utf-8")
        return path

    def arguments(self, setup, *extra):
        return ["-NoUsb", "-SetupPath", str(setup), "-ResultsRoot", str(self.results),
                "-PartsPath", str(self.dir / "parts.csv"), "-ThresholdsPath", str(self.thresholds), *extra]

    def tool(self, arguments, keys="", before=None):
        if before:
            quoted = " ".join(a if a.startswith("-") else "'%s'" % a for a in arguments)
            command = ["-Command", before + "; & '%s' %s" % (TOOL, quoted)]
        else:
            command = ["-File", str(TOOL), *arguments]
        done = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", *command],
                              input=keys, capture_output=True, text=True, timeout=120)
        return done.stdout + done.stderr

    def run_test_mode(self, setup, robot_seconds=2, video_seconds=4, before=None):
        arguments = self.arguments(setup, "-RobotOnlySeconds", str(robot_seconds), "-VideoSeconds", str(video_seconds))
        # Enter keeps the setup, T starts a test run, then the two yes or no questions.
        return self.tool(arguments, "\nT\nY\nY\n", before)

    def only_run(self):
        runs = list(self.results.glob("run-*"))
        self.assertEqual(len(runs), 1, runs)
        return runs[0]


class StopCommands(ToolCase):
    def test_a_run_sends_only_stops_times_flashes_and_gives_no_verdict(self):
        robot, camera = RobotStandIn(), FlashCamera(delay=0.3)
        self.addCleanup(robot.close)
        self.addCleanup(camera.close)
        robot.stall_request = 40  # the ready check is 1, then 20 alone, so this one is with video
        # Both the old field and the new one hold a drive command; neither may reach the robot.
        setup = self.setup_file("http://127.0.0.1:%d/video" % camera.port, "127.0.0.1:%d" % robot.port,
                                test_check="/cmd?d=F&s=150", check_path="/cmd?d=F&s=150")
        output = self.run_test_mode(setup, robot_seconds=2, video_seconds=30)
        run = self.only_run()

        self.assertEqual(set(robot.lines), {STOP_LINE}, output)
        self.assertEqual({value.lower() for value in robot.connection_headers}, {"close"})
        times = [t for t, _ in robot.requests]
        steps = [b - a for a, b in zip(times[1:], times[2:])]
        self.assertAlmostEqual(statistics.median(steps), 0.1, delta=0.02)
        stalled = robot.stall_request - 1
        self.assertGreaterEqual(times[stalled + 1] - times[stalled], 1.5)  # ticks skipped, not overlapped
        self.assertGreaterEqual(times[stalled + 3] - times[stalled + 1], 0.15)  # and not sent in a burst after

        saved = json.loads((run / "run.json").read_text(encoding="utf-8-sig"))
        measures = saved["measures"]
        self.assertEqual(measures["lost"], 1)
        self.assertEqual(measures["sent"], measures["answered"] + 1)
        self.assertEqual(measures["gaps_over_600_ms"], 1)
        self.assertTrue(1500 <= measures["longest_gap_ms"] <= 1900, measures)
        self.assertEqual(saved["robot_only"]["lost"], 0)
        self.assertGreaterEqual(saved["skipped_ticks"], 14)

        flashes = [float(row["seconds"]) for row in read_csv(run / "flashes.csv")]
        spacing = [b - a for a, b in zip(flashes, flashes[1:])]
        self.assertTrue(all(0.78 <= s <= 1.3 for s in spacing), spacing)
        self.assertLessEqual(flashes[-1], 28.0)
        self.assertEqual(measures["flashes_sent"], len(flashes))
        self.assertGreaterEqual(measures["flashes_seen"], len(flashes) - 1)
        self.assertTrue(300 <= measures["frame_age_p50_ms"] <= 450, measures)
        left, top, right, bottom = camera.window
        user32 = ctypes.windll.user32
        self.assertEqual((left, top), (0, 0))
        self.assertGreaterEqual(right * 2, user32.GetSystemMetrics(0))
        self.assertGreaterEqual(bottom, user32.GetSystemMetrics(1))

        summary = (run / "summary.txt").read_text(encoding="utf-8-sig")
        self.assertIn("HarveyRobot test run: measured, no verdict", summary)
        self.assertIn("stops alone in 2 s: 20 sent", summary)
        self.assertNotIn("PASS", output)
        self.assertNotIn("FAIL", output)
        self.assertNotIn("WAVE", output)
        self.assertFalse(self.thresholds.exists())

    def test_the_two_read_checks_stay_choosable(self):
        for path in ("/", "/health"):
            with self.subTest(path=path):
                robot, camera = RobotStandIn(), FlashCamera(delay=0.1, blind=True)
                self.addCleanup(robot.close)
                self.addCleanup(camera.close)
                setup = self.setup_file("http://127.0.0.1:%d/video" % camera.port,
                                        "127.0.0.1:%d" % robot.port, test_check=path)
                output = self.run_test_mode(setup)
                self.assertEqual(set(robot.lines), {"GET %s HTTP/1.1" % path}, output)

    def test_a_camera_that_never_sees_the_screen_has_no_frame_age(self):
        robot, camera = RobotStandIn(), FlashCamera(delay=0.1, blind=True)
        self.addCleanup(robot.close)
        self.addCleanup(camera.close)
        setup = self.setup_file("http://127.0.0.1:%d/video" % camera.port, "127.0.0.1:%d" % robot.port)
        output = self.run_test_mode(setup, video_seconds=8)
        measures = json.loads((self.only_run() / "run.json").read_text(encoding="utf-8-sig"))["measures"]
        self.assertGreater(measures["flashes_sent"], 0, output)
        self.assertEqual(measures["flashes_seen"], 0)
        self.assertIsNone(measures["frame_age_p95_ms"])

    def test_no_address_or_redirect_can_put_another_request_on_the_robot(self):
        robot, camera = RobotStandIn(), FlashCamera(delay=0.1, blind=True)
        self.addCleanup(robot.close)
        self.addCleanup(camera.close)
        address = "127.0.0.1:%d" % robot.port
        video = "http://127.0.0.1:%d/video" % camera.port
        for name, camera_url, robot_address in (
                ("path inside the robot address", video, address + "/cmd?d=F&s=150#"),
                ("camera address on the robot", "http://localhost:%d/video" % robot.port, address),
                ("camera address naming the command", "http://127.0.0.1:%d/cm%%64?d=F&s=150" % camera.port, address)):
            with self.subTest(name):
                output = self.run_test_mode(self.setup_file(camera_url, robot_address))
                self.assertEqual(robot.lines, [], output)
        with self.subTest("redirect from the robot"):
            robot.mode = "redirect"
            output = self.run_test_mode(self.setup_file(video, address))
            self.assertEqual(set(robot.lines), {STOP_LINE}, output)


def saved_run(root, name, network="bench", reply_ms=20, lost=(), full=True):
    """A 120 s run folder in the tool's format: stops every 100 ms, 10 frames a second."""
    run = root / name
    run.mkdir(parents=True)
    (run / "run.json").write_text(json.dumps({
        "run": name, "full_length": full, "parts": {"network": network},
        "check": "/cmd?d=S&s=0", "check_interval_ms": 100,
        "robot_only_seconds": 30, "video_seconds": 120}), encoding="utf-8")
    write_csv(run / "robot-replies.csv", ["phase", "seconds_into_phase", "status", "reply_ms", "ok"],
              [["video-and-robot", "%.3f" % (i / 10), "200", reply_ms, "False" if i in lost else "True"]
               for i in range(1200)])
    write_csv(run / "video-frames.csv", ["seconds", "gap_since_previous", "bytes", "socket_read", "brightness"],
              [["%.3f" % (i / 10), "0.100", 1000, i, 30] for i in range(1, 1200)])
    return run


LIMITS = {"reply_p95_ms": 50, "lost": 0, "longest_gap_ms": 600, "frames_per_second": 10, "frame_age_p95_ms": 400}


def add_flashes(run, delay, hidden=()):
    """Flashes at uneven spacing, each on screen from `delay` seconds later for 0.2 s."""
    starts, at = [], 2.0
    for i in range(100):
        starts.append(round(at, 3))
        at += (0.8, 1.15, 0.95, 1.2, 0.85, 1.05, 0.9)[i % 7]
    rows = read_csv(run / "video-frames.csv")
    for row in rows:
        t = float(row["seconds"])
        lit = any(s + delay <= t < s + delay + 0.2 for i, s in enumerate(starts) if i not in hidden)
        row["brightness"] = 200 if lit else 30
    write_csv(run / "video-frames.csv", list(rows[0]), [list(row.values()) for row in rows])
    write_csv(run / "flashes.csv", ["seconds", "age_ms"], [[s, ""] for s in starts])


class SavedRuns(ToolCase):
    def self_check(self, run):
        return self.tool(self.arguments(self.dir / "no-setup.json", "-SelfCheck", "-Runs", str(run)))

    def test_frame_age_pairs_each_flash_with_its_own_crossing(self):
        # A delay longer than the flash spacing, then flashes the camera missed.
        for name, delay, hidden, seen in (("late", 1.3, (), 100), ("missed", 0.2, (10, 11, 40), 97)):
            with self.subTest(name):
                run = saved_run(self.results, "run-" + name)
                add_flashes(run, delay, hidden)
                output = self.self_check(run)
                self.assertIn("%d of 100 flashes seen" % seen, output)
                # Frames are 0.1 s apart, so an age is the delay or up to one frame more.
                p50 = int(output.split("frame age p50 ")[1].split(" ms")[0])
                self.assertTrue(delay * 1000 <= p50 <= delay * 1000 + 100, output)

    def test_a_verdict_needs_a_full_run_and_every_limit_for_its_network(self):
        run = saved_run(self.results, "run-a", lost=(5,))
        add_flashes(run, 0.2)
        cases = (
            ("no file", None, "Verdict: measured, no verdict", None),
            ("another network", {"venue": LIMITS}, "Verdict: measured, no verdict", None),
            ("one outside", {"bench": LIMITS}, "Verdict: FAIL",
             "Limit lost: 1 against at most 0: outside"),
            ("all within", {"bench": dict(LIMITS, lost=1)}, "Verdict: PASS",
             "Limit frames_per_second: 10 against at least 10: within"),
            ("a limit missing", {"bench": {"lost": 1}}, "Verdict: measured, no verdict",
             "no limit for reply_p95_ms, longest_gap_ms, frames_per_second, frame_age_p95_ms"),
        )
        for name, limits, verdict, line in cases:
            with self.subTest(name):
                if limits:
                    self.thresholds.write_text(json.dumps(limits), encoding="utf-8")
                output = self.self_check(run)
                self.assertIn(verdict, output)
                if line:
                    self.assertIn(line, output)
        with self.subTest("shortened run"):
            self.thresholds.write_text(json.dumps({"bench": dict(LIMITS, lost=1)}), encoding="utf-8")
            short = saved_run(self.results, "run-b", full=False)
            self.assertIn("Verdict: measured, no verdict", self.self_check(short))

    def test_setups_view_gives_median_and_worst_of_full_runs_by_network(self):
        saved_run(self.results, "run-1", reply_ms=20)
        saved_run(self.results, "run-2", reply_ms=30, lost=(5, 6))
        saved_run(self.results, "run-3", reply_ms=90, lost=(5,))
        saved_run(self.results, "run-4", network="venue", reply_ms=40)
        saved_run(self.results, "run-5", reply_ms=999, full=False)
        setup = self.setup_file("http://127.0.0.1:1/video", "127.0.0.1")
        output = self.tool(self.arguments(setup), "\nM\n2\n")
        self.assertIn("1 runs left out", output)
        bench, venue = output.split("Network bench, stops (GET /cmd?d=S&s=0): 3 full runs")[1].split("Network venue")
        row = {line.split()[0]: line.split()[1:] for line in bench.splitlines() if line.strip()}
        self.assertEqual(row["reply_p95_ms"], ["30", "90", "3"])
        self.assertEqual(row["lost"], ["1", "2", "3"])
        self.assertIn("1 full runs", venue)


class LaptopHotspot(ToolCase):
    # What Windows reports while the laptop hosts its mobile hotspot and has joined no network.
    HOSTING = (
        "function global:Get-NetIPAddress { [pscustomobject]@{ IPAddress = '192.168.137.1'; InterfaceIndex = 9 } }; "
        "function global:Get-NetAdapter { param([switch]$Physical) if ($Physical) { [pscustomobject]@{ "
        "PhysicalMediaType = 'Native 802.11'; Status = 'Disconnected'; InterfaceDescription = 'Test Wi-Fi card'; "
        "Name = 'Wi-Fi'; ifIndex = 3 } } else { [pscustomobject]@{ "
        "InterfaceDescription = 'Microsoft Wi-Fi Direct Virtual Adapter #2' } } }; "
        "function global:Get-NetConnectionProfile { throw 'none' }")

    def test_a_run_completes_and_records_the_hosted_hotspot(self):
        robot, camera = RobotStandIn(), FlashCamera(delay=0.1, blind=True)
        self.addCleanup(robot.close)
        self.addCleanup(camera.close)
        setup = self.setup_file("http://127.0.0.1:%d/video" % camera.port, "127.0.0.1:%d" % robot.port)
        output = self.run_test_mode(setup, before=self.HOSTING)
        facts = json.loads((self.only_run() / "run.json").read_text(encoding="utf-8-sig"))["laptop_facts"]
        self.assertEqual(facts["hotspot"], "on", output)
        self.assertEqual(facts["wifi_adapter"], "Test Wi-Fi card")
        self.assertEqual(facts["connectivity"], "none")
        self.assertIn(facts["hotspot_band"], ("2.4 GHz", "5 GHz", "unknown"))


if __name__ == "__main__":
    unittest.main()
