"""Intent (the task's goal): the live and watch page shows what the loop sees and decides,
watch moves nothing, the page's Stop reaches the robot, the shown frame is turned
clockwise, and drawing never delays a control step. Later ask: after a camera drop the
watch page shows live video and decisions again, with no fault left behind. Later ask: the item
the robot carries in its scooper has a box of a look of its own, and so does an object it steers
around. Later ask: the live view shows more of what the loop decides (recent decisions and loop
events, the policy's other readings); a main dashboard at an address easy to remember links to every
other page; and each page has a tab icon of its own, easy to tell apart. Later ask: a Start button
beside Stop re-arms the loop from the page."""
import http.client
import io
import json
import queue
import re
import tempfile
import threading
import time
import unittest
import urllib.parse
import xml.etree.ElementTree as ElementTree
from html.parser import HTMLParser
from pathlib import Path

from PIL import Image
from standins import CameraStandIn, RobotStandIn

from src.robot import run
from src.robot.camera import LatestFrame
from src.robot.controller import Controller, Decision
from src.robot.dashboard import NAMED_HOST, Dashboard, clean_boxes, clean_readings
from src.robot.drive import NoMotionDrive, NoReply
from src.robot.events import EventLog
from src.robot.phones import PhoneSwap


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

    def __init__(self, rotate=90, turner=None, phones=None):
        self.camera, self.drive = LatestFrame(), NoMotionDrive()
        self.log = EventLog(io.StringIO(), time.monotonic, "laptop_monotonic", lambda line: self.page.on_event(line))
        self.controller = Controller(self.camera, self.drive, forward, self.log, time.monotonic, 150, 0.5, 1.0)
        extra = {"turner": turner} if turner else {}
        if phones:
            extra["phones"] = phones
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

    def test_the_loop_names_its_main_dashboard_and_serves_it_there(self):
        self.start(run.watch)
        here, name = "127.0.0.1:%d" % self.port, "%s:%d" % (NAMED_HOST, self.port)
        self.assertIn("Main dashboard: http://%s/" % name, self.out.getvalue())
        at = lambda path, host: ask(self.port, "GET", path, {"Host": host})
        self.assertEqual(title(at("/", name)[1]), "Main dashboard: HarveyRobot")
        self.assertEqual(title(at("/hub", here)[1]), "Main dashboard: HarveyRobot")
        # The address the live view always had keeps it, and the name reaches it at /live.
        self.assertEqual(title(at("/", here)[1]), "Live view: HarveyRobot loop")
        self.assertEqual(title(at("/live", name)[1]), "Live view: HarveyRobot loop")
        # Only that exact name is this computer: one that merely starts with it is refused.
        self.assertEqual(at("/", "%s.evil.example:%d" % (NAMED_HOST, self.port))[0], 403)
        self.assertEqual(ask(self.port, "POST", "/stop", {"Host": name, "Origin": "http://" + name})[0], 200)
        self.assertEqual(ask(self.port, "POST", "/stop", {"Host": name, "Origin": "http://evil.example"})[0], 403)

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

    def test_start_on_the_page_arms_the_loop_and_waits_for_a_stop_before_another(self):
        self.start(run.live, robot_address="127.0.0.1", robot_port=self.robot.port)
        wait_for(lambda: self.state()["camera"])
        self.assertEqual(ask(self.port, "POST", "/start", {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.state()["state"], "disarmed")
        status, body = ask(self.port, "POST", "/start")
        self.assertEqual((status, json.loads(body)), (200, {"started": True, "why": "armed"}))
        wait_for(lambda: "/cmd?d=F&s=150" in self.robot.paths())
        self.assertEqual(json.loads(ask(self.port, "POST", "/start")[1]),
                         {"started": False, "why": "armed: stop first"})
        self.assertEqual(json.loads(ask(self.port, "POST", "/stop")[1]), {"stopped": True})
        self.assertEqual(self.state()["state"], "disarmed")


# Eight lines in a row of a watch run on the floor (log lines 4333 to 4340), as the loop logged them;
# boxes are left out where the page reads none: it reads `observed` of the newest move only.
FLOOR_RUN = [
    {"event": "command", "t_s": 22343.593, "command": "F", "speed": 160,
     "reason": "sign 20 centered, width 0.14: F step of 0.30 s [container]", "frame_id": 16954, "frame_age_ms": 15,
     "policy_ms": 15, "result": "not sent: no-motion replay", "latency_ms": 0},
    {"event": "command", "t_s": 22343.89, "command": "S", "speed": 0,
     "reason": "settling: waiting for a picture taken after the stop [container]", "frame_id": 16957,
     "frame_age_ms": 234, "policy_ms": 203, "result": "not sent: no-motion replay", "latency_ms": 0},
    {"event": "command", "t_s": 22343.906, "command": "S", "speed": 0,
     "reason": "settling: waiting for a picture taken after the stop [container]", "frame_id": 16963,
     "frame_age_ms": 47, "policy_ms": 16, "result": "not sent: no-motion replay", "latency_ms": 0},
    {"event": "fault", "t_s": 22345.078, "reason": "video stale", "result": "ok"},
    {"event": "fault_cleared", "t_s": 22345.078, "reason": "video back after video stale"},
    {"event": "arm", "t_s": 22345.078},
    {"event": "command", "t_s": 22345.703, "command": "F", "speed": 160,
     "reason": "sign 20 centered, width 0.14: F step of 0.30 s [container]", "frame_id": 16998,
     "frame_age_ms": 625, "policy_ms": 625, "result": "not sent: no-motion replay", "latency_ms": 0},
    {"event": "command", "t_s": 22345.718, "command": "F", "speed": 160,
     "reason": "sign 20 centered, width 0.14: F step of 0.30 s [container]",
     "observed": {"boxes": [{"label": "sign 20", "confidence": 1.0, "box": [0.4708, 0.0703, 0.6083, 0.1891]},
                            {"label": "bottle", "confidence": 0.85, "box": [0.1757, 0.0951, 0.3227, 0.3758]},
                            {"label": "arduino in scooper", "confidence": 1.0, "kind": "held",
                             "box": [0.2214, 0.845, 0.6444, 0.995]}],
                  "target": {"label": "sign 20", "confidence": 1.0, "box": [0.4708, 0.0703, 0.6083, 0.1891]},
                  "offset": 0.0395, "width": 0.1375},
     "frame_id": 17016, "frame_age_ms": 31, "policy_ms": 15, "result": "not sent: no-motion replay", "latency_ms": 0},
]


class MoreInfo(unittest.TestCase):
    def test_recent_decisions_and_loop_events_are_listed_newest_first_with_how_long_each_lasted(self):
        rig = Rig()
        self.addCleanup(rig.close)
        shift = time.monotonic() - FLOOR_RUN[-1]["t_s"]  # the run's clock moved onto the page's
        for line in FLOOR_RUN:
            rig.page.on_event(dict(line, t_s=line["t_s"] + shift))
        state = lambda: json.loads(ask(rig.page.port, "GET", "/state.json")[1])
        wait_for(lambda: state()["move"] is not None and state()["move"]["frame_id"] == 17016)
        recent = state()["recent"]
        shown = [(entry["kind"], entry.get("command") or entry.get("event"), entry.get("count"), entry["reason"])
                 for entry in recent]
        self.assertEqual(shown, [
            ("move", "F", 2, "sign 20 centered, width 0.14: F step of 0.30 s [container]"),
            ("event", "arm", None, None),
            ("event", "fault_cleared", None, "video back after video stale"),
            ("event", "fault", None, "video stale"),
            ("move", "S", 2, "settling: waiting for a picture taken after the stop [container]"),
            ("move", "F", 1, "sign 20 centered, width 0.14: F step of 0.30 s [container]")])
        moves = [entry for entry in recent if entry["kind"] == "move"]
        # A decision lasts until the next line: the stop from 22343.89 to the fault at 22345.078, the
        # first forward step until the stop at 22343.89, and the newest until it was last made.
        for entry, lasted in zip(moves, (22345.718 - 22345.703, 22345.078 - 22343.89, 22343.89 - 22343.593)):
            self.assertAlmostEqual(entry["lasted_s"], lasted, delta=0.011)
        self.assertEqual([entry["sent"] for entry in moves], [False, False, False])
        self.assertAlmostEqual(recent[-1]["ago_s"] - recent[0]["ago_s"], 22345.703 - 22343.593, delta=0.011)
        self.assertEqual(state()["readings"], [["target", "sign 20 1"], ["offset", "0.0395"], ["width", "0.1375"]])

    def test_each_reading_a_policy_logs_beside_its_boxes_is_shown_as_short_text(self):
        # `observed` of three go-to-item decisions of the same watch run (log lines 14, 15 and 706),
        # boxes left out.
        arrived = {"boxes": [], "target": {"label": "arduino", "confidence": 0.562,
                                           "box": [0.0006, 0.7972, 0.9953, 0.9994]},
                   "offset": -0.002, "bottom": 0.9994, "beep": True}
        learning = {"scooper": {"item": "learning", "seen": 1}, "beep": True, "boxes": []}
        looking = {"boxes": [], "target": None, "offset": None}
        self.assertEqual(clean_readings(arrived), [["target", "arduino 0.562"], ["offset", "-0.002"],
                                                   ["bottom", "0.9994"], ["beep", "yes"]])
        self.assertEqual(clean_readings(learning), [["scooper", "item learning, seen 1"], ["beep", "yes"]])
        self.assertEqual(clean_readings(looking), [["target", "none"], ["offset", "none"]])
        self.assertEqual(clean_readings(None), [])

    def test_loop_events_the_page_does_not_list_are_left_out(self):
        rig = Rig()
        self.addCleanup(rig.close)
        now = time.monotonic()
        for line in ({"event": "session", "t_s": now, "mode": "watch"}, {"event": "beep", "t_s": now},
                     {"event": "camera_lost", "t_s": now, "reason": "camera lost"}):
            rig.page.on_event(line)
        state = lambda: json.loads(ask(rig.page.port, "GET", "/state.json")[1])
        wait_for(lambda: state()["recent"])
        self.assertEqual([entry["event"] for entry in state()["recent"]], ["camera_lost"])


class Links(HTMLParser):
    """The href of every link of one page, and its tab icon."""

    def __init__(self, page):
        super().__init__()
        self.hrefs, self.icon = [], None
        self.feed(page)

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if tag == "a" and attributes.get("href"):
            self.hrefs.append(attributes["href"])
        if tag == "link" and attributes.get("rel") == "icon":
            self.icon = attributes["href"]


def title(page):
    return re.search(rb"<title>(.*?)</title>", page).group(1).decode("utf-8")


class Pages(unittest.TestCase):
    def setUp(self):
        self.rig = Rig(phones=PhoneSwap(run.load_profile(None, False), None))
        self.addCleanup(self.rig.close)
        self.port = self.rig.page.port

    def page(self, path):
        status, body = ask(self.port, "GET", path)
        self.assertEqual(status, 200, path)
        return body

    def test_the_main_dashboard_keeps_every_link_of_the_earlier_links_page(self):
        links = Links(self.page("/hub").decode("utf-8")).hrefs
        # The earlier links page (port 8769) linked the three tools below and the two PDFs it served;
        # its live camera and cup dashboard links are this loop's live view and newest frame today.
        for href in ("http://127.0.0.1:8767/", "http://127.0.0.1:8766/", "http://127.0.0.1:8768/",
                     "http://127.0.0.1:8769/signs.pdf", "http://127.0.0.1:8769/tools.pdf",
                     "/live", "/frame.jpg", "/phones", "http://192.168.4.1/wifi"):
            self.assertIn(href, links)
        self.assertEqual(title(self.page("/live")), "Live view: HarveyRobot loop")
        self.assertIn("Swap a phone", title(self.page("/phones")))

    def test_each_page_has_a_tab_icon_of_its_own_shape_and_color(self):
        drawn = {}
        for path in ("/live", "/hub", "/phones"):
            icon = Links(self.page(path).decode("utf-8")).icon
            self.assertTrue(icon.startswith("data:image/svg+xml,"), path)
            svg = ElementTree.fromstring(urllib.parse.unquote(icon.split(",", 1)[1]))
            # Each icon sits on the same dark tile; what is drawn on it tells the tabs apart.
            drawing = [part for part in list(svg.iter())[1:] if part.get("fill") != "#0e1116"]
            colors = {part.get(name) for part in drawing for name in ("fill", "stroke")} - {None, "none"}
            shapes = sorted(part.tag.rsplit("}", 1)[-1] for part in drawing if part.tag.endswith(("circle", "rect")))
            drawn[path] = (colors, shapes)
        paths = list(drawn)
        for i, one in enumerate(paths):
            for other in paths[i + 1:]:
                self.assertFalse(drawn[one][0] & drawn[other][0], (one, other, drawn))
                self.assertNotEqual(drawn[one][1], drawn[other][1], (one, other))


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
