"""Intent (the captain's ask): the phone that hosts the hotspot, and with it the camera phone, can be
replaced easily from the dashboard, which has the option and the instructions. Constraints of the
same ask: the page sends no motor command, never handles a Wi-Fi password, and saves only the
camera and robot addresses, which the loop uses from its next start. Later ask: the main dashboard
keeps the device form of the earlier links page (camera address and port, robot address and port,
and the picture's clockwise rotation), saved together for the next start and never sent to the robot."""
import base64
import http.client
import io
import json
import queue
import re
import tempfile
import threading
import time
import unittest
from html.parser import HTMLParser
from pathlib import Path

from standins import PHOTOS, CameraStandIn, RobotStandIn

from src.robot import run
from src.robot.camera import LatestFrame
from src.robot.controller import Controller, hold_still
from src.robot.dashboard import HUB_PAGE, Dashboard
from src.robot.drive import NoMotionDrive
from src.robot.events import EventLog
from src.robot.phones import PhoneSwap, camera_url, networks_to_search, read_status, save_settings

# Real /health replies: the first read from HarveyRobot on the group's phone hotspot, the second
# the hotspot-mode example of firmware/HarveyRobot/README.md.
JOINED = "mode=client ip=10.131.59.242 joined=yes rssi=-46 uptime=4896s"
OWN_HOTSPOT = "mode=ap ip=192.168.4.1 joined=no stations=1 uptime=17s"


def ask(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def press(port, action, address=""):
    status, body = ask(port, "POST", "/phones/" + action, {"address": address})
    assert status == 200, (status, body)
    return json.loads(body)


class DeviceForm(HTMLParser):
    """The names of the fields of the main dashboard's device form, in page order."""

    def __init__(self, page):
        super().__init__()
        self.names, self._inside = [], False
        self.feed(page)

    def handle_starttag(self, tag, attributes):
        attributes = dict(attributes)
        if tag == "form":
            self._inside = attributes.get("id") == "devices"
        elif self._inside and tag in ("input", "select") and attributes.get("name"):
            self.names.append(attributes["name"])

    def handle_endtag(self, tag):
        if tag == "form":
            self._inside = False


class Page(unittest.TestCase):
    """A dashboard over a real controller with the Swap a phone page on a scratch copy of the profile."""

    def setUp(self):
        self.camera, self.robot = CameraStandIn(), RobotStandIn()
        self.addCleanup(self.camera.close)
        self.addCleanup(self.robot.close)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "profile.json"
        # The profile the laptop's loop was installed with, its addresses as they were before a swap.
        self.before = dict(run.load_profile(None, False), camera_url="http://10.131.59.191:4747/video",
                           robot_address="10.131.59.242", robot_port=self.robot.port, firmware="9d6999d")
        self.path.write_text(json.dumps(self.before, indent=2) + "\n", encoding="utf-8")
        mailbox = LatestFrame()
        controller = Controller(mailbox, NoMotionDrive(), hold_still, EventLog(io.StringIO(), time.monotonic,
                                "laptop_monotonic"), time.monotonic, 150, 0.5, 1.0)
        self.page = Dashboard(mailbox, controller, time.monotonic, 0, 0, "watch",
                              phones=PhoneSwap(self.before, self.path, search=lambda: ["127.0.0.1"]))
        self.page.start()
        self.addCleanup(self.page.stop)
        self.port = self.page.port

    def saved(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_a_typed_droidcam_address_shows_that_camera_s_picture(self):
        answer = press(self.port, "test-camera", "127.0.0.1:%d" % self.camera.port)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["url"], self.camera.url)
        # rotate is 0 here, so the page gets the camera's first picture byte for byte.
        self.assertEqual(base64.b64decode(answer["picture"]), PHOTOS[0])

    def test_a_camera_already_showing_to_a_viewer_is_reported_busy(self):
        viewer = http.client.HTTPConnection("127.0.0.1", self.camera.port, timeout=5)
        self.addCleanup(viewer.close)
        viewer.request("GET", "/video")
        response = viewer.getresponse()
        self.addCleanup(response.close)
        response.read1(1024)
        answer = press(self.port, "test-camera", "127.0.0.1:%d" % self.camera.port)
        self.assertEqual((answer["ok"], answer.get("busy")), (False, True))
        self.assertEqual(self.camera.busy_answers, 1)

    def test_a_camera_address_naming_the_motor_route_is_refused_unsent(self):
        for typed in ("127.0.0.1:%d/cmd?d=F&s=150" % self.robot.port, "192.168.4.1"):
            for action in ("test-camera", "save-camera"):
                self.assertFalse(press(self.port, action, typed)["ok"], (action, typed))
        self.assertEqual(self.robot.lines, [])
        self.assertEqual(self.saved(), self.before)

    def test_save_writes_the_new_camera_and_robot_addresses_for_the_next_start(self):
        camera = press(self.port, "save-camera", "10.131.59.57")
        robot = press(self.port, "save-robot", "10.131.59.130")
        self.assertTrue(camera["ok"] and robot["ok"], (camera, robot))
        expected = dict(self.before, camera_url="http://10.131.59.57:4747/video", robot_address="10.131.59.130")
        self.assertEqual(self.saved(), expected)
        loaded = run.load_profile(self.path, True)
        self.assertEqual((loaded["camera_url"], loaded["robot_address"]),
                         ("http://10.131.59.57:4747/video", "10.131.59.130"))
        state = json.loads(ask(self.port, "GET", "/phones/state.json")[1])
        self.assertEqual(state["running"], {"camera_url": "http://10.131.59.191:4747/video",
                                            "robot_address": "10.131.59.242", "robot_port": self.robot.port,
                                            "rotate": 90})
        self.assertEqual(state["saved"], {"camera_url": "http://10.131.59.57:4747/video",
                                          "robot_address": "10.131.59.130", "robot_port": self.robot.port,
                                          "rotate": 90})

    def test_find_robot_finds_the_joined_robot_by_its_status_only(self):
        self.robot.health = JOINED
        answer = press(self.port, "find-robot")
        self.assertTrue(answer["ok"], answer)
        self.assertEqual([robot["address"] for robot in answer["found"]], ["127.0.0.1"])
        self.robot.health = None  # any other device: answers 200 "OK" to /health
        self.assertFalse(press(self.port, "find-robot")["ok"])
        self.assertEqual(self.robot.paths(), ["/health", "/health"])

    def test_test_robot_tells_a_joined_robot_from_one_still_on_its_own_hotspot(self):
        self.robot.health = JOINED
        joined = press(self.port, "test-robot", "127.0.0.1")
        self.robot.health = OWN_HOTSPOT
        own = press(self.port, "test-robot", "127.0.0.1")
        self.assertEqual((joined["ok"], joined["status"]["rssi"]), (True, -46))
        self.assertEqual((own["ok"], own["status"]["mode"]), (False, "ap"))
        self.assertEqual(self.robot.paths(), ["/health", "/health"])

    def test_only_the_device_settings_can_be_saved_and_only_from_this_computer(self):
        refused = [ask(self.port, "POST", "/phones/save-speed", {"address": "255"})[0],
                   ask(self.port, "POST", "/phones/save-camera", {"address": "10.131.59.57"},
                       {"Origin": "http://evil.example"})[0],
                   ask(self.port, "POST", "/phones/save-robot", {"address": "10.131.59.130"},
                       {"Host": "evil.example"})[0]]
        self.assertEqual(refused, [404, 403, 403])
        with self.assertRaises(ValueError):
            self.page.phones.save("speed", "255")
        with self.assertRaises(ValueError):
            save_settings(self.path, {"camera_url": "http://10.131.59.57:4747/video", "dashboard_port": 80})
        self.assertEqual(self.saved(), self.before)


    def form(self, **typed):
        """What the main dashboard's device form sends, under the field names its page gives them."""
        names = DeviceForm(HUB_PAGE).names
        values = dict({"camera": "10.131.59.57", "camera_port": "4747", "robot": "10.131.59.130",
                       "robot_port": "80", "rotate": "90"}, **typed)
        self.assertEqual(set(names), set(values))
        status, body = ask(self.port, "POST", "/phones/save-devices", {name: values[name] for name in names})
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def test_the_device_form_saves_camera_robot_port_and_rotation_together_for_the_next_start(self):
        answer = self.form(camera_port="4848", robot_port="8080", rotate="180")
        self.assertTrue(answer["ok"], answer)
        expected = dict(self.before, camera_url="http://10.131.59.57:4848/video", robot_address="10.131.59.130",
                        robot_port=8080, rotate=180)
        self.assertEqual(self.saved(), expected)
        loaded = run.load_profile(self.path, True)
        self.assertEqual((loaded["camera_url"], loaded["robot_address"], loaded["robot_port"], loaded["rotate"]),
                         ("http://10.131.59.57:4848/video", "10.131.59.130", 8080, 180))
        state = json.loads(ask(self.port, "GET", "/phones/state.json")[1])
        self.assertEqual(state["running"], {"camera_url": "http://10.131.59.191:4747/video",
                                            "robot_address": "10.131.59.242", "robot_port": self.robot.port,
                                            "rotate": 90})
        self.assertEqual(state["saved"], {"camera_url": "http://10.131.59.57:4848/video",
                                          "robot_address": "10.131.59.130", "robot_port": 8080, "rotate": 180})
        self.assertEqual(self.robot.lines, [])

    def test_a_device_form_with_one_wrong_field_saves_nothing(self):
        for wrong in ({"camera": "192.168.4.1"}, {"camera": ""}, {"robot": ""}, {"robot_port": "0"},
                      {"robot_port": "65536"}, {"robot_port": "http"}, {"rotate": "45"}, {"rotate": "-90"}):
            answer = self.form(**wrong)
            self.assertFalse(answer["ok"], wrong)
            self.assertEqual(self.saved(), self.before, wrong)
        status = ask(self.port, "POST", "/phones/save-devices", {"camera": "10.131.59.57"},
                     {"Origin": "http://evil.example"})[0]
        self.assertEqual(status, 403)
        self.assertEqual((self.saved(), self.robot.lines), (self.before, []))

class TypedAddresses(unittest.TestCase):
    def test_what_droidcam_shows_becomes_its_stream_address(self):
        typed = {"10.131.59.191": "http://10.131.59.191:4747/video",
                 " 10.131.59.191:4848 ": "http://10.131.59.191:4848/video",
                 "http://192.168.1.25:4747/video": "http://192.168.1.25:4747/video"}
        self.assertEqual({text: camera_url(text) for text in typed}, typed)
        for bad in ("", "http://user:pw@10.131.59.191/video", "https://10.131.59.191", "10.131.59.191:port"):
            with self.assertRaises(ValueError, msg=bad):
                camera_url(bad)

    def test_the_robot_status_line_is_read(self):
        self.assertEqual(read_status(JOINED), {"mode": "client", "ip": "10.131.59.242", "joined": True,
                                               "rssi": -46, "stations": None, "uptime_s": 4896})
        self.assertEqual(read_status(OWN_HOTSPOT)["stations"], 1)
        self.assertIsNone(read_status("OK"))

    def test_find_searches_the_laptop_s_private_networks_only(self):
        # This laptop's addresses on a phone hotspot: Wi-Fi, a VPN, the WSL adapter, loopback, link-local.
        found = networks_to_search(["10.131.59.197", "100.82.103.77", "172.20.80.1", "127.0.0.1", "169.254.3.4"])
        self.assertEqual([str(network) for network in found], ["10.131.59.0/24", "172.20.80.0/24"])


class Loop(unittest.TestCase):
    def test_the_watch_loop_serves_the_swap_page_with_its_profile(self):
        camera = CameraStandIn()
        self.addCleanup(camera.close)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "profile.json"
            path.write_text(json.dumps({"camera_url": camera.url, "dashboard_port": 0}), encoding="utf-8")
            profile = run.load_profile(path, ("camera_url",))
            commands, out = queue.Queue(), io.StringIO()
            worker = threading.Thread(target=run.watch, args=(profile, hold_still, io.StringIO(),
                                      iter(commands.get, None), out), kwargs={"profile_path": str(path)}, daemon=True)
            worker.start()
            try:
                end = time.monotonic() + 5
                while "Page: " not in out.getvalue() and time.monotonic() < end:
                    time.sleep(0.01)
                port = int(re.search(r"127\.0\.0\.1:(\d+)", out.getvalue()).group(1))
                status, page = ask(port, "GET", "/phones")
                self.assertEqual(status, 200)
                self.assertIn(b"http://192.168.4.1/wifi", page)
                self.assertTrue(press(port, "save-robot", "harveyrobot.local")["ok"])
                state = json.loads(ask(port, "GET", "/phones/state.json")[1])
                self.assertEqual((state["running"]["camera_url"], state["saved"]["robot_address"]),
                                 (camera.url, "harveyrobot.local"))
            finally:
                commands.put("quit")
                worker.join(10)


if __name__ == "__main__":
    unittest.main()
