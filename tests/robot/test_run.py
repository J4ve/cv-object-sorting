"""Intent (the task's goal): no-motion replay output, loss handling checked without motors,
and settings that keep the firmware's 600 ms watchdog as the backup. Later ask: after a
camera drop, live mode returns to disarmed and sends nothing until arm is typed. Later ask (the
robot's owner, after floor runs ended on short camera pauses): with resume_ms set, a pause shorter
than it holds the wheels and the run resumes by itself when fresh pictures return. Later ask (the
robot's owner: one file to double-click that runs the loop without asking anyone): --open, which
the launchers pass, opens the live view in the browser once the page serves it. Later asks (the
robot's owner, on the same launcher): a Watch button beside Start runs the loop on the camera with
nothing sent to the robot, while Start drives it; and the main dashboard is the one place to set
the addresses, with a Restart beside Save that makes the saved ones take effect."""
import io
import json
import re
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from standins import PHOTOS, REPO, CameraStandIn, RobotStandIn

from src.robot import run
from src.robot.camera import load_recording
from src.robot.controller import Decision


def forward(frame):
    return Decision("F", "test drive")


def folder_of(times, directory):
    rows = ["file,t_s"]
    for i, t in enumerate(times):
        (Path(directory) / ("%d.jpg" % i)).write_bytes(PHOTOS[i % len(PHOTOS)])
        rows.append("%d.jpg,%s" % (i, t))
    (Path(directory) / "frames.csv").write_text("\n".join(rows), encoding="utf-8")
    return load_recording(directory, 10)


class Replay(unittest.TestCase):
    def test_a_gap_in_the_recording_stops_the_run_for_good_and_no_network_is_touched(self):
        with tempfile.TemporaryDirectory() as directory:
            # 0.0 to 0.3 s of video, a 1.2 s hole, then video again.
            recording = folder_of([0.0, 0.1, 0.2, 0.3, 1.5, 1.6, 1.7], directory)
            stream = io.StringIO()
            refuse = AssertionError("replay opened a connection")
            with mock.patch.object(socket.socket, "connect", side_effect=refuse), \
                    mock.patch.object(socket, "getaddrinfo", side_effect=refuse):
                controller, sent = run.replay(recording, forward, stream, run.load_profile(None, False))
        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
        moving = [line["t_s"] for line in lines if line.get("command") == "F"]
        fault = [line for line in lines if line["event"] == "fault"]
        # The last frame before the hole is at 0.3, so it is over 500 ms old from 0.9 on.
        self.assertEqual((moving[0], moving[-1]), (0.0, 0.8))
        self.assertEqual([(line["t_s"], line["reason"]) for line in fault], [(0.9, "video stale")])
        # Without resume_ms the video's return at 1.5 s clears the fault to disarmed, as live does.
        self.assertEqual([(line["t_s"], line["state"]) for line in lines if line["event"] == "fault_cleared"],
                         [(1.5, "disarmed")])
        self.assertEqual(sent[-1], ("S", 0))
        self.assertEqual(controller.state, "disarmed")
        self.assertEqual({line["result"] for line in lines if line["event"] == "command"},
                         {"not sent: no-motion replay"})

    def test_a_gap_shorter_than_resume_ms_stops_the_run_then_resumes_it(self):
        with tempfile.TemporaryDirectory() as directory:
            recording = folder_of([0.0, 0.1, 0.2, 0.3, 1.5, 1.6, 1.7], directory)
            stream = io.StringIO()
            controller, sent = run.replay(recording, forward, stream,
                                          dict(run.load_profile(None, False), resume_ms=1000))
        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
        moving = [line["t_s"] for line in lines if line.get("command") == "F"]
        resumed = [line for line in lines if line["event"] == "resume"]
        # The fault at 0.9 s stops the run; the frame at 1.5 s is 0.6 s later, inside the second.
        self.assertEqual([(line["t_s"], line["paused_s"]) for line in resumed], [(1.5, 0.6)])
        self.assertEqual((moving[-1], [t for t in moving if 0.8 < t < 1.5]), (1.7, []))
        self.assertEqual([line["event"] for line in lines if line["event"] in ("arm", "fault_cleared")], ["arm"])

    def test_every_frame_is_replayed_when_the_last_falls_between_ticks(self):
        with tempfile.TemporaryDirectory() as directory:
            recording = folder_of([0.0, 0.25], directory)
            stream = io.StringIO()
            run.replay(recording, forward, stream, run.load_profile(None, False))
        ids = [json.loads(line).get("frame_id") for line in stream.getvalue().splitlines()]
        self.assertEqual(max(i for i in ids if i), 2)

    def test_frames_without_times_play_at_the_given_rate(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, photo in (("b.jpg", PHOTOS[1]), ("a.jpg", PHOTOS[0])):
                (Path(directory) / name).write_bytes(photo)
            self.assertEqual(load_recording(directory, 4), [(0.0, PHOTOS[0]), (0.25, PHOTOS[1])])


def wait_for(condition):
    end = time.monotonic() + 5
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.01)


def post(url, body=b""):
    request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as reply:
        return json.loads(reply.read())


def get_json(url):
    with urllib.request.urlopen(url, timeout=5) as reply:
        return json.loads(reply.read())


def serves(url):
    try:
        get_json(url)
        return True
    except OSError:
        return False


class Live(unittest.TestCase):
    def setUp(self):
        self.camera, self.robot = CameraStandIn(), RobotStandIn()
        self.addCleanup(self.camera.close)
        self.addCleanup(self.robot.close)
        self.stream = io.StringIO()

    def run_live(self, policy, commands, **settings):
        profile = dict(run.load_profile(None, False), camera_url=self.camera.url,
                       robot_address="127.0.0.1", robot_port=self.robot.port,
                       **dict(dashboard_port=0, **settings))
        self.out = io.StringIO()
        run.live(profile, policy, self.stream, commands, self.out)
        return [json.loads(line) for line in self.stream.getvalue().splitlines()]

    def page(self):
        wait_for(lambda: "Page: " in self.out.getvalue())
        return re.search(r"Page: (http://127\.0\.0\.1:\d+/)", self.out.getvalue()).group(1)

    def commands_logged(self):
        return sum(json.loads(line)["event"] == "command" for line in self.stream.getvalue().splitlines())

    def test_watch_on_the_page_sends_the_robot_nothing_and_start_then_drives_it(self):
        seen = {}

        def commands():
            wait_for(lambda: '"camera_up"' in self.stream.getvalue())
            page = self.page()
            seen["watch"] = post(page + "watch")["started"]
            wait_for(lambda: self.commands_logged() >= 5)
            seen["mode"] = get_json(page + "state.json")["mode"]
            # GET /health only reads the robot's status line, once at the start of the run.
            seen["while_watching"] = [path for path in self.robot.paths() if path != "/health"]
            post(page + "stop")
            seen["start"] = post(page + "start")["started"]
            wait_for(lambda: "/cmd?d=F&s=150" in self.robot.paths())
            yield "quit"

        lines = self.run_live(forward, commands())
        self.assertEqual((seen["watch"], seen["mode"], seen["while_watching"], seen["start"]),
                         (True, "watch", [], True))
        self.assertEqual([line["watch"] for line in lines if line["event"] == "arm"], [True, False])

    def test_a_dropped_stream_faults_at_once_and_cannot_be_armed(self):
        def commands():
            wait_for(lambda: '"camera_up"' in self.stream.getvalue())
            yield "arm"
            wait_for(lambda: "/cmd?d=F&s=150" in self.robot.paths())
            self.camera.mode = "down"
            wait_for(lambda: '"fault"' in self.stream.getvalue())
            yield "stop"
            yield "arm"

        lines = self.run_live(forward, commands(), stale_ms=1000)
        self.assertEqual([line["reason"] for line in lines if line["event"] in ("fault", "arm_refused")],
                         ["camera lost", "no video yet"])

    def test_after_a_silent_drop_live_ends_disarmed_and_sends_nothing_until_arm(self):
        # The measured drops: the phone's Wi-Fi went silent for 2 s or more, then came back.
        seen = {}

        def commands():
            wait_for(lambda: '"camera_up"' in self.stream.getvalue())
            yield "arm"
            wait_for(lambda: "/cmd?d=F&s=150" in self.robot.paths())
            self.camera.mode = "pause"
            wait_for(lambda: '"camera_lost"' in self.stream.getvalue())
            seen["at_drop"] = len(self.robot.requests)
            self.camera.mode = "play"
            wait_for(lambda: '"fault_cleared"' in self.stream.getvalue())
            time.sleep(0.5)
            # GET /health only reads the robot's status line; any other request would act.
            seen["while_disarmed"] = [path for path in self.robot.paths()[seen["at_drop"]:] if path != "/health"]
            yield "arm"
            wait_for(lambda: "/cmd?d=F&s=150" in self.robot.paths()[seen["at_drop"]:])

        lines = self.run_live(forward, commands())
        events = [line for line in lines if line["event"] != "command"]
        self.assertEqual([line["reason"] for line in events if line["event"] == "fault"], ["video stale"])
        cleared = [line for line in events if line["event"] == "fault_cleared"]
        self.assertEqual([(line["state"], line["reason"]) for line in cleared],
                         [("disarmed", "video back after video stale")])
        self.assertEqual(seen["while_disarmed"], [])
        arms = [line["n"] for line in events if line["event"] == "arm"]
        self.assertEqual(len(arms), 2)
        self.assertGreater(arms[1], cleared[0]["n"])

    def test_with_resume_ms_a_silent_drop_resumes_the_run_with_no_second_arm(self):
        seen = {}

        def commands():
            wait_for(lambda: '"camera_up"' in self.stream.getvalue())
            yield "arm"
            wait_for(lambda: "/cmd?d=F&s=150" in self.robot.paths())
            self.camera.mode = "pause"
            wait_for(lambda: '"fault"' in self.stream.getvalue())
            seen["at_drop"] = len(self.robot.requests)
            self.camera.mode = "play"
            wait_for(lambda: '"resume"' in self.stream.getvalue())
            wait_for(lambda: "/cmd?d=F&s=150" in self.robot.paths()[seen["at_drop"]:])
            yield "stop"

        lines = self.run_live(forward, commands(), resume_ms=10000)
        events = [line["event"] for line in lines if line["event"] not in ("command", "robot_status")]
        self.assertEqual(events.count("arm"), 1)
        self.assertEqual(events.count("fault_cleared"), 0)
        self.assertLess(events.index("fault"), events.index("resume"))
        after = [path for path in self.robot.paths()[seen["at_drop"]:] if path != "/health"]
        self.assertEqual(after[0], "/cmd?d=S&s=0")  # the resume asks the robot to answer a stop first

    def test_a_robot_that_restarts_mid_run_is_logged_as_restarted(self):
        # Test 5 of the demo test plan: a silent robot that restarted (a brown-out resets the ESP32)
        # must read apart from one that only lost the network. Its /health lines, at two uptimes.
        self.robot.health = "mode=client ip=10.131.59.242 joined=yes rssi=-46 uptime=4896s"

        def commands():
            wait_for(lambda: '"camera_up"' in self.stream.getvalue())
            yield "arm"
            wait_for(lambda: "/cmd?d=F&s=150" in self.robot.paths())
            self.robot.health = "mode=client ip=10.131.59.242 joined=yes rssi=-51 uptime=3s"
            self.robot.mode = "hang"
            wait_for(lambda: '"reply_missed"' in self.stream.getvalue())
            self.robot.mode = "ok"
            wait_for(lambda: '"why": "reply_back"' in self.stream.getvalue())

        lines = self.run_live(forward, commands())
        status = [line for line in lines if line["event"] == "robot_status"]
        self.assertEqual([(line["why"], line["uptime_s"]) for line in status],
                         [("start", 4896), ("reply_back", 3), ("end", 3)])
        self.assertIs(status[1]["restarted"], True)

    def test_the_policys_own_time_does_not_add_to_the_gap_between_commands(self):
        def slow(frame):
            time.sleep(0.2)
            return Decision("F", "slow vision")

        def commands():
            wait_for(lambda: '"camera_up"' in self.stream.getvalue())
            yield "arm"
            time.sleep(2.0)

        self.run_live(slow, commands(), tick_ms=250)
        times = [t for t, path in self.robot.requests if path == "/cmd?d=F&s=150"]
        # Paced start to start the gap is the 0.25 s tick; waiting after each step it was 0.45 s.
        self.assertLess(statistics.median(b - a for a, b in zip(times, times[1:])), 0.35)


class OpenPage(unittest.TestCase):
    def test_watch_with_open_sends_the_browser_to_the_live_view_once_it_serves(self):
        camera = CameraStandIn()
        self.addCleanup(camera.close)
        with socket.socket() as spare:
            spare.bind(("127.0.0.1", 0))
            port = spare.getsockname()[1]
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        profile = Path(directory.name) / "profile.json"
        profile.write_text(json.dumps({"camera_url": camera.url, "dashboard_port": port}), encoding="utf-8")
        visits = []

        def browser(url):
            # What a browser sent to the address at that moment would get.
            try:
                with urllib.request.urlopen(url, timeout=5) as page:
                    visits.append((url, page.status, b'id="start"' in page.read()))
            except OSError as error:
                visits.append((url, type(error).__name__, False))
            return True

        def console():
            wait_for(lambda: visits)
            yield "quit"

        with mock.patch.object(run.webbrowser, "open", side_effect=browser), \
                mock.patch.object(run.sys, "stdin", console()), mock.patch.object(run.sys, "stdout", io.StringIO()):
            code = run.main(["watch", "--profile", str(profile), "--log", str(Path(directory.name) / "w.jsonl"),
                             "--no-record", "--open"])
        self.assertEqual(code, 0)
        self.assertEqual(visits, [("http://127.0.0.1:%d/" % port, 200, True)])


class Restart(unittest.TestCase):
    def test_restart_on_the_main_dashboard_runs_the_loop_again_with_the_camera_saved_there(self):
        old, new = CameraStandIn(), CameraStandIn()
        self.addCleanup(old.close)
        self.addCleanup(new.close)
        with socket.socket() as spare:
            spare.bind(("127.0.0.1", 0))
            port = spare.getsockname()[1]
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        profile = folder / "profile.json"
        profile.write_text(json.dumps({"camera_url": old.url, "dashboard_port": port}), encoding="utf-8")
        page = "http://127.0.0.1:%d/" % port
        seen = {}

        def console():
            wait_for(lambda: old.viewers == 1 and serves(page + "state.json"))
            seen["saved"] = post(page + "phones/save-devices", json.dumps({
                "camera": "127.0.0.1", "camera_port": str(new.port), "robot": "10.131.59.242",
                "robot_port": "80", "rotate": "90"}).encode("utf-8"))["ok"]
            seen["restart"] = post(page + "restart")
            wait_for(lambda: new.viewers == 1 and serves(page + "phones/state.json"))
            seen["running"] = get_json(page + "phones/state.json")["running"]["camera_url"]
            yield "quit"

        with mock.patch.object(run.sys, "stdin", console()), mock.patch.object(run.sys, "stdout", io.StringIO()):
            code = run.main(["watch", "--profile", str(profile), "--log", str(folder / "w.jsonl"), "--no-record"])
        first = [json.loads(line) for line in (folder / "w.jsonl").read_text(encoding="utf-8").splitlines()]
        second = [json.loads(line) for line in (folder / "w-2.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual((code, seen["saved"], seen["restart"], seen["running"], old.viewers),
                         (0, True, {"restarting": True}, new.url, 0))
        self.assertIn("restart", [line["event"] for line in first])
        self.assertEqual(second[0]["event"], "session")
        self.assertNotIn("restart", [line["event"] for line in second])


class Imports(unittest.TestCase):
    def test_the_robot_modules_import_from_the_repository_root(self):
        done = subprocess.run([sys.executable, "-B", "-c", "import src.robot.run"], cwd=REPO,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)


class Profile(unittest.TestCase):
    def load(self, **values):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            path.write_text(json.dumps(values), encoding="utf-8")
            return run.load_profile(path, True)

    def test_refuses_out_of_range_settings_or_a_missing_address(self):
        good = {"camera_url": "http://127.0.0.1:4747/video", "robot_address": "127.0.0.1"}
        self.assertEqual(self.load(**good)["speed"], 150)
        example = json.loads((run.HERE / "profile.example.json").read_text(encoding="utf-8"))
        self.assertEqual(self.load(**good)["command_timeout_ms"], 200)
        # A long wait for a reply is allowed: a late reply never faults, and the watchdog is the backup.
        self.load(**dict(good, tick_ms=300, command_timeout_ms=500))
        for bad in (dict(good, speed=256),
                    dict(good, stale_ms="500"), {"robot_address": "127.0.0.1"}, example):
            with self.assertRaises(ValueError, msg=bad):
                self.load(**bad)


if __name__ == "__main__":
    unittest.main()
