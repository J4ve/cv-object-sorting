"""Intent (the task's goal): the live and watch page shows what the loop sees and decides,
watch moves nothing, the page's Stop reaches the robot, the shown frame is turned
clockwise, and drawing never delays a control step. Later ask: after a camera drop the
watch page shows live video and decisions again, with no fault left behind. Later ask: the item
the robot carries in its scooper has a box of a look of its own, and so does an object it steers
around."""
import http.client
import io
import json
import queue
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path

from PIL import Image
from standins import CameraStandIn, RobotStandIn

from src.robot import run
from src.robot.camera import LatestFrame
from src.robot.controller import Controller, Decision
from src.robot.dashboard import Dashboard, clean_boxes
from src.robot.drive import NoMotionDrive, NoReply
from src.robot.events import EventLog


def marked_jpeg():
    """40 wide, 20 tall, white, with a red square in the top-left corner."""
    picture = Image.new("RGB", (40, 20), "white")
    picture.paste((255, 0, 0), (0, 0, 10, 10))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=95)
    return out.getvalue()


def forward(frame):
    return Decision("F", "test drive", observed={"boxes": [
        {"label": "cup", "confidence": 0.77, "box": [0.2, 0.3, 0.6, 0.8]}]})


def wait_for(condition):
    end = time.monotonic() + 5
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.01)


def ask(port, method, path, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


class Rig:
    """A dashboard over a real controller and mailbox, with no network except its own page."""

    def __init__(self, rotate=90, turner=None):
        self.camera, self.drive = LatestFrame(), NoMotionDrive()
        self.log = EventLog(io.StringIO(), time.monotonic, "laptop_monotonic", lambda line: self.page.on_event(line))
        self.controller = Controller(self.camera, self.drive, forward, self.log, time.monotonic, 150, 0.5, 1.0)
        extra = {"turner": turner} if turner else {}
        self.page = Dashboard(self.camera, self.controller, time.monotonic, rotate, 0, "watch", **extra)
        self.page.start()

    def close(self):
        self.page.stop()


def is_red(picture, xy):
    red, green, blue = picture.getpixel(xy)
    return red > 200 and green < 80 and blue < 80


class Picture(unittest.TestCase):
    def shown(self, rotate):
        rig = Rig(rotate)
        self.addCleanup(rig.close)
        rig.camera.put(marked_jpeg(), time.monotonic())
        wait_for(lambda: ask(rig.page.port, "GET", "/frame.jpg")[0] == 200)
        return Image.open(io.BytesIO(ask(rig.page.port, "GET", "/frame.jpg")[1])).convert("RGB")

    def test_the_frame_is_turned_clockwise(self):
        picture = self.shown(90)
        self.assertEqual(picture.size, (20, 40))
        # A clockwise quarter turn takes the top-left corner to the top-right.
        self.assertTrue(is_red(picture, (17, 3)))
        self.assertFalse(is_red(picture, (2, 3)))

    def test_rotate_zero_keeps_the_picture_and_a_half_turn_swaps_corners(self):
        flat, half = self.shown(0), self.shown(180)
        self.assertEqual((flat.size, is_red(flat, (2, 2))), ((40, 20), True))
        self.assertEqual((half.size, is_red(half, (37, 17))), ((40, 20), True))

    def test_the_default_profile_turns_ninety_degrees_clockwise(self):
        self.assertEqual(run.load_profile(None, False)["rotate"], 90)

    def test_a_rotate_that_is_not_a_quarter_turn_is_refused(self):
        for bad in (45, "90", 360, None, True):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "profile.json"
                path.write_text(json.dumps({"rotate": bad}), encoding="utf-8")
                with self.assertRaises(ValueError, msg=bad):
                    run.load_profile(path, False)


class Boxes(unittest.TestCase):
    def test_a_carried_item_keeps_its_held_kind_and_no_other_kind_reaches_the_page(self):
        boxes = clean_boxes({"boxes": [
            {"label": "sign 20", "confidence": 1.0, "box": [0.4, 0.2, 0.6, 0.4]},
            {"label": "cup in scooper", "confidence": 1.0, "box": [0.27, 0.86, 0.6, 0.98], "kind": "held"},
            {"label": "bottle in the way", "confidence": 0.7, "box": [0.35, 0.55, 0.45, 0.75], "kind": "obstacle"},
            {"label": "cup", "confidence": 0.8, "box": [0.4, 0.5, 0.55, 0.7], "kind": "<b>loud</b>"}]})
        self.assertEqual([(b["label"], b.get("kind")) for b in boxes],
                         [("sign 20", None), ("cup in scooper", "held"), ("bottle in the way", "obstacle"),
                          ("cup", None)])


class Drawing(unittest.TestCase):
    def test_a_slow_render_does_not_delay_a_control_step(self):
        def slow(jpeg, rotate):
            time.sleep(0.5)
            return jpeg

        rig = Rig(turner=slow)
        self.addCleanup(rig.close)
        rig.camera.put(marked_jpeg(), time.monotonic())
        rig.controller.arm()
        time.sleep(0.15)  # the render thread is now inside the slow turn
        longest = 0.0
        for _ in range(20):
            rig.camera.put(marked_jpeg(), time.monotonic())
            began = time.monotonic()
            rig.controller.step()
            longest = max(longest, time.monotonic() - began)
            time.sleep(0.02)
        self.assertLess(longest, 0.05)
        self.assertEqual(len([1 for command, _ in rig.drive.sent if command == "F"]), 20)

    def test_a_page_request_answers_while_a_render_is_slow(self):
        started = threading.Event()

        def slow(jpeg, rotate):
            started.set()
            time.sleep(0.6)
            return jpeg

        rig = Rig(turner=slow)
        self.addCleanup(rig.close)
        rig.camera.put(marked_jpeg(), time.monotonic())
        self.assertTrue(started.wait(2))
        began = time.monotonic()
        self.assertEqual(ask(rig.page.port, "GET", "/state.json")[0], 200)
        self.assertLess(time.monotonic() - began, 0.3)

    def test_it_redraws_at_most_ten_times_a_second(self):
        rig = Rig(rotate=0)
        self.addCleanup(rig.close)
        draw, times = rig.page._draw, []
        rig.page._draw = lambda: (times.append(time.monotonic()), draw())
        time.sleep(1.0)
        # Ten a second means draws at least 0.1 s apart (0.09 allows for timer rounding).
        self.assertGreaterEqual(len(times), 5)
        self.assertGreaterEqual(min(b - a for a, b in zip(times, times[1:])), 0.09)


class Loop(unittest.TestCase):
    def setUp(self):
        self.camera, self.robot = CameraStandIn(), RobotStandIn()
        self.addCleanup(self.camera.close)
        self.addCleanup(self.robot.close)
        self.stream, self.out = io.StringIO(), io.StringIO()
        self.commands = queue.Queue()
        self.profile = dict(run.load_profile(None, False), camera_url=self.camera.url, dashboard_port=0)

    def start(self, function, **settings):
        feed = iter(self.commands.get, None)
        thread = threading.Thread(target=function, args=(dict(self.profile, **settings), forward, self.stream,
                                                         feed, self.out), daemon=True)
        thread.start()
        self.addCleanup(self.finish, thread)
        wait_for(lambda: "Page: " in self.out.getvalue())
        self.port = int(re.search(r"127\.0\.0\.1:(\d+)", self.out.getvalue()).group(1))

    def finish(self, thread):
        self.commands.put("quit")
        thread.join(10)

    def lines(self):
        return [json.loads(line) for line in self.stream.getvalue().splitlines()]

    def state(self):
        return json.loads(ask(self.port, "GET", "/state.json")[1])

    def test_watch_sends_nothing_to_a_robot_that_is_there_even_on_stop(self):
        # The profile names the stand-in robot, as a real profile does: only watch itself keeps it out.
        self.start(run.watch, robot_address="127.0.0.1", robot_port=self.robot.port)
        wait_for(lambda: self.state()["move"] is not None)
        state = self.state()
        self.assertEqual((state["mode"], state["state"]), ("watch", "armed"))
        move = state["move"]
        self.assertEqual((move["command"], move["sent"], move["reply_ms"]), ("F", False, None))
        self.assertEqual(ask(self.port, "POST", "/stop")[0], 200)
        self.commands.put("arm")
        time.sleep(0.5)
        self.assertEqual((self.robot.requests, self.robot.lines), ([], []))

    def test_watch_starts_with_no_robot_address(self):
        self.start(run.watch)
        wait_for(lambda: self.state()["move"] is not None)
        self.assertEqual(self.state()["state"], "armed")

    def test_after_a_silent_camera_drop_the_watch_page_decides_again(self):
        # The measured drops (the phone's Wi-Fi silent for 2 s or more) left this page on
        # "Fault: video stale" with no new move for the rest of the session.
        self.start(run.watch)
        wait_for(lambda: self.state()["move"] is not None)
        self.camera.mode = "pause"
        wait_for(lambda: self.state()["fault_reason"] == "video stale")
        wait_for(lambda: not self.state()["camera"])
        before = self.state()["move"]["frame_id"]
        self.camera.mode = "play"
        wait_for(lambda: self.state()["state"] == "armed" and self.state()["move"]["frame_id"] > before)
        state = self.state()
        self.assertEqual((state["fault_reason"], state["camera"]), (None, True))
        # A typed stop is the operator's: a drop and return afterwards must not undo it.
        self.commands.put("stop")
        wait_for(lambda: self.state()["state"] == "disarmed")
        self.camera.mode = "pause"
        wait_for(lambda: not self.state()["camera"])
        self.camera.mode = "play"
        wait_for(lambda: self.state()["camera"])
        time.sleep(0.5)
        self.assertEqual(self.state()["state"], "disarmed")

    def test_a_second_page_on_a_port_in_use_is_refused(self):
        rig = Rig()
        self.addCleanup(rig.close)
        with self.assertRaises(OSError):
            Dashboard(LatestFrame(), rig.controller, time.monotonic, 0, rig.page.port, "live")

    def test_a_picture_that_cannot_be_turned_does_not_freeze_the_state(self):
        def broken(jpeg, rotate):
            raise ValueError("undecodable")

        rig = Rig(turner=broken)
        self.addCleanup(rig.close)
        rig.camera.put(marked_jpeg(), time.monotonic())
        rig.controller.arm()
        rig.controller.stop()
        wait_for(lambda: json.loads(ask(rig.page.port, "GET", "/state.json")[1])["render_error"])
        state = json.loads(ask(rig.page.port, "GET", "/state.json")[1])
        self.assertEqual((state["render_error"], state["state"], state["camera"]), ("ValueError", "disarmed", True))

    def test_the_page_shows_what_the_loop_sees_and_decides(self):
        self.start(run.live, robot_address="127.0.0.1", robot_port=self.robot.port)
        wait_for(lambda: self.state()["camera"])
        self.commands.put("arm")
        wait_for(lambda: self.state()["move"] is not None and self.state()["fps"] > 0)
        state = self.state()
        self.assertEqual((state["mode"], state["state"], state["rotate"]), ("live", "armed", 90))
        self.assertEqual(state["boxes"], [{"label": "cup", "confidence": 0.77, "box": [0.2, 0.3, 0.6, 0.8]}])
        move = state["move"]
        self.assertEqual((move["command"], move["speed"], move["reason"], move["sent"]),
                         ("F", 150, "test drive", True))
        for value in (move["frame_age_ms"], move["policy_ms"], move["reply_ms"], state["frame_age_ms"]):
            self.assertIsInstance(value, int)
        logged = [line for line in self.lines() if line["event"] == "command"]
        self.assertIsInstance(logged[0]["policy_ms"], int)
        self.camera.mode = "down"
        wait_for(lambda: self.state()["state"] == "fault")
        self.assertEqual(self.state()["fault_reason"], "camera lost")

    def test_stop_on_the_page_reaches_the_robot_and_nothing_else_does(self):
        self.start(run.live, robot_address="127.0.0.1", robot_port=self.robot.port)
        wait_for(lambda: self.state()["camera"])
        self.commands.put("arm")
        # The page redraws up to 0.1 s after the robot's first move, so wait for it to show armed.
        wait_for(lambda: "/cmd?d=F&s=150" in self.robot.paths() and self.state()["state"] == "armed")
        # A page elsewhere, or a name other than this computer's, must not stop or reach it.
        count = len(self.robot.requests)
        self.assertEqual(ask(self.port, "POST", "/stop", {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(ask(self.port, "POST", "/stop", {"Host": "evil.example"})[0], 403)
        self.assertEqual(self.state()["state"], "armed")
        self.assertEqual(ask(self.port, "POST", "/arm")[0], 404)
        self.assertEqual(ask(self.port, "GET", "/arm")[0], 404)
        status, body = ask(self.port, "POST", "/stop")
        self.assertEqual((status, json.loads(body)), (200, {"stopped": True}))
        self.assertEqual(self.state()["state"], "disarmed")
        self.assertIn("/cmd?d=S&s=0", self.robot.paths()[count:])
        time.sleep(0.4)
        self.assertEqual(self.state()["state"], "disarmed")
        # GET /health only reads the status line for the run's uptime; any other request would act.
        self.assertTrue(all(path.startswith("/cmd?") or path == "/health" for path in self.robot.paths()),
                        self.robot.paths())


class RobotLink(unittest.TestCase):
    def test_the_page_counts_late_replies_in_a_row_while_the_loop_stays_armed(self):
        rig = Rig()
        self.addCleanup(rig.close)
        rig.camera.put(marked_jpeg(), time.monotonic())
        self.assertEqual(rig.controller.arm(), (True, "armed"))
        late = [True]

        def send(command, speed):
            if late[0] and command != "S":
                raise NoReply("no reply from the robot (TimeoutError)")

        rig.drive.send = send
        for _ in range(3):
            rig.camera.put(marked_jpeg(), time.monotonic())
            rig.controller.step()
        state = lambda: json.loads(ask(rig.page.port, "GET", "/state.json")[1])
        wait_for(lambda: state()["reply_misses"] == 3)
        self.assertEqual((state()["state"], state()["fault_reason"]), ("armed", None))
        late[0] = False
        rig.camera.put(marked_jpeg(), time.monotonic())
        rig.controller.step()
        wait_for(lambda: state()["reply_misses"] == 0)


if __name__ == "__main__":
    unittest.main()
