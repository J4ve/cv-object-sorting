"""Intent (the task's goal): watch and live save a camera picture with its YOLO box and chosen move
about every second during a run, next to the run log, so each move can be judged afterwards.
Saving must not slow the decision loop, the files stay small and capped per run, and watch
still sends the robot nothing. A later ask: each picture matches its log line exactly, so the
go-to-item thresholds can be tuned from the pictures."""
import contextlib
import io
import json
import re
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageChops, ImageStat
from standins import REPO, CameraStandIn, RobotStandIn

from src.robot import goto_item, run
from src.robot.camera import LatestFrame
from src.robot.controller import Controller, Decision
from src.robot.drive import NoMotionDrive
from src.robot.events import EventLog
from src.robot.goto_item import Box, GoToItem
from src.robot.pictures import PictureSaver

FRAMES = REPO / "tests" / "robot" / "frames" / "items"
SEEN = (FRAMES / "frame-3.jpg").read_bytes()   # 1280 x 720, a laptop on a cutting mat
NEWER = (FRAMES / "frame-1.jpg").read_bytes()  # the same camera at another moment: a spray can in a dark room
# 1280 x 720 turned clockwise is 720 x 1280; its longest side scaled to 640 is 360 x 640.
SHOWN = (360, 640)
CUP = {"label": "cup", "confidence": 0.77, "box": [0.25, 0.25, 0.75, 0.5]}
BOOK = {"label": "book", "confidence": 0.31, "box": [0.05, 0.6, 0.2, 0.9]}


def wait_for(condition, seconds=5):
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.01)


def toward_cup(frame):
    return Decision("F", "target centered (3 frames)", observed={"boxes": [CUP, BOOK], "target": CUP})


class Rig:
    """A real controller, mailbox and saver with a clock the test moves, and no network at all."""

    def __init__(self, folder, policy=toward_cup, **saver):
        self.now = 0.0
        self.camera, self.stream = LatestFrame(), io.StringIO()
        self.log = EventLog(self.stream, lambda: self.now, "laptop_monotonic")
        self.saver = PictureSaver(folder, 90, **saver)
        self.saver.start()
        # freeze_s is 60: the test repeats a frame over several seconds of its own clock.
        self.controller = Controller(self.camera, NoMotionDrive(), policy, self.log, lambda: self.now,
                                     150, 0.5, 60.0, self.saver.on_command)
        self.camera.put(SEEN, self.now)
        self.controller.arm()

    def step(self, jpeg=SEEN):
        """One control step on a new frame; waits until a picture it chose is on disk."""
        self.camera.put(jpeg, self.now)
        self.controller.step()
        wait_for(lambda: self.saver.saved + self.saver.replaced == self.saver.taken)

    def commands(self):
        lines = [json.loads(line) for line in self.stream.getvalue().splitlines()]
        return [line for line in lines if line["event"] == "command"]


def photo_part(path):
    """The camera picture in a saved file: the strip of text sits above it."""
    with Image.open(path) as saved:
        saved = saved.convert("RGB")
    width, height = SHOWN
    return saved.crop((0, saved.height - height, width, saved.height))


def difference(picture, jpeg):
    """Mean difference, 0 to 255, between `picture` and the camera frame `jpeg` turned and scaled like it."""
    with Image.open(io.BytesIO(jpeg)) as frame:
        expected = frame.convert("RGB").transpose(Image.Transpose.ROTATE_270).resize(SHOWN)
    return sum(ImageStat.Stat(ImageChops.difference(picture, expected)).mean) / 3


class Pictures(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name) / "watch-run-pictures"

    def test_the_picture_is_the_frame_the_move_was_decided_from(self):
        # A newer frame arrives while the policy decides, as it does when the detector takes longer
        # than the camera's frame interval; the picture must still show what the policy saw.
        def slow_cup(frame):
            rig.camera.put(NEWER, rig.now)
            return toward_cup(frame)

        rig = Rig(self.folder, policy=slow_cup)
        self.addCleanup(rig.saver.stop)
        rig.step()
        rig.saver.stop()
        command = rig.commands()[0]
        self.assertEqual(rig.camera.latest().jpeg, NEWER)
        picture = photo_part(self.folder / ("%06d-F.jpg" % command["n"]))
        self.assertLess(difference(picture, SEEN), 12)
        self.assertGreater(difference(picture, NEWER), 25)

    def test_the_boxes_sit_where_the_policy_put_them_on_the_upright_picture(self):
        rig = Rig(self.folder)
        rig.step()
        rig.saver.stop()
        picture = photo_part(next(self.folder.iterdir()))
        # The cup is the target: its outline is yellow, 4 pixels wide, at 0.25 of 360 across
        # (x 90) from 0.25 to 0.5 of 640 down (y 160 to 320).
        for y in (200, 240, 280):
            red, green, blue = picture.getpixel((91, y))
            self.assertTrue(red > 180 and green > 160 and blue < 110, (y, (red, green, blue)))
        # The book is only seen: green, 2 pixels wide, its left edge at 0.05 of 360 (x 18).
        red, green, blue = picture.getpixel((18, 500))
        self.assertTrue(green > 160 and red < 140 and blue < 180, (red, green, blue))

    def test_the_carried_item_is_orange_and_an_object_in_the_way_red_as_on_the_page(self):
        # The captain's ask: test pictures for documentation show the orange and red boxes the page shows.
        # Both boxes as floor test 6 logged them (watch-20261219-floor6-part1c).
        carried = {"label": "arduino in scooper", "confidence": 1.0, "kind": "held", "box": [0.2214, 0.845, 0.6444, 0.995]}
        blocking = {"label": "bottle in the way", "confidence": 0.896, "kind": "obstacle",
                    "box": [0.1545, 0.1058, 0.3731, 0.5773]}
        rig = Rig(self.folder, policy=lambda frame: Decision(
            "R", "bottle in the way at 0.26 of the width: turning right", observed={"boxes": [blocking, carried]}))
        rig.step()
        rig.saver.stop()
        picture = photo_part(next(self.folder.iterdir()))
        # Left edges, 3 pixels wide: the carried item's at 0.2214 of 360 (x 80) from 0.845 to 0.995 of 640
        # down (y 541 to 637); the bottle's at 0.1545 (x 56) from 0.106 to 0.577 (y 68 to 369).
        for y in (570, 600):
            red, green, blue = picture.getpixel((81, y))
            self.assertTrue(red > 180 and 100 < green < 200 and blue < 110, ("orange", y, (red, green, blue)))
        for y in (200, 300):
            red, green, blue = picture.getpixel((57, y))
            self.assertTrue(red > 170 and green < 120 and blue < 120, ("red", y, (red, green, blue)))

    def test_an_older_log_with_an_obstacle_and_its_green_twin_shows_the_red_label(self):
        # The captain's ask in floor test 6: the green label covered the red one. Logs from before the
        # fix hold both boxes, as floor test 6 logged them (watch-20261219-floor6-part1c).
        blocking = {"label": "bottle in the way", "confidence": 0.896, "kind": "obstacle",
                    "box": [0.1545, 0.1058, 0.3731, 0.5773]}
        twin = {"label": "bottle", "confidence": 0.896, "box": [0.1545, 0.1058, 0.3731, 0.5773]}
        rig = Rig(self.folder, policy=lambda frame: Decision(
            "R", "bottle in the way at 0.26 of the width: turning right", observed={"boxes": [blocking, twin]}))
        rig.step()
        rig.saver.stop()
        picture = photo_part(next(self.folder.iterdir()))
        # The label sits on the box's top edge (0.1058 of 640, y 68) at its left edge (0.1545 of 360, x 56):
        # its fill, left of the text, at x 57 and y 59.
        red, green, blue = picture.getpixel((57, 59))
        self.assertTrue(red > 170 and green < 120 and blue < 120, (red, green, blue))

    def test_about_one_picture_a_second_named_by_its_log_line(self):
        rig = Rig(self.folder)
        for tick in range(31):  # 3.0 s of control steps, 0.1 s apart
            rig.now = tick / 10
            rig.step()
        rig.saver.stop()
        chosen = [line for line in rig.commands() if line["t_s"] in (0.0, 1.0, 2.0, 3.0)]
        self.assertEqual(len(chosen), 4)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["%06d-F.jpg" % line["n"] for line in chosen])

    def test_a_change_of_move_is_pictured_too_at_most_5_a_second(self):
        # Later ask: also save a picture each time the chosen move changes, at most 5 a second, inside
        # the same cap, so a quick L to R flip between two once-a-second pictures is not missed.
        # One move a tick, 0.1 s apart: R at 0.4 s is 0.2 s after the last picture, L at 0.5 s only 0.1 s.
        moves = iter("SSLLRL" + "L" * 9 + "RLRLRL")
        rig = Rig(self.folder, policy=lambda frame: Decision(next(moves), "scripted", observed={}))
        for tick in range(21):
            rig.now = tick / 10
            rig.step()
        rig.saver.stop()
        pictured = [(line["t_s"], line["command"]) for line in rig.commands()
                    if (self.folder / ("%06d-%s.jpg" % (line["n"], line["command"]))).exists()]
        self.assertEqual(pictured, [(0.0, "S"), (0.2, "L"), (0.4, "R"), (1.4, "L"), (1.6, "L"), (1.8, "L"), (2.0, "L")])
        self.assertEqual(len(list(self.folder.iterdir())), 7)
        # 1.4 s is the once-a-second picture; 0.0 s is the first.
        self.assertEqual((rig.saver.summary()["saved"], rig.saver.summary()["changes"]), (7, 5))

    def test_a_run_keeps_at_most_its_cap_and_says_so(self):
        # Six once-a-second pictures, then six changes of move half a second apart: one cap holds both kinds.
        moves = iter("FFFFFF" + "LR" * 3)
        rig = Rig(self.folder, policy=lambda frame: Decision(next(moves), "scripted", observed={}), limit=3)
        for t in (0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5, 8.0):
            rig.now = t
            rig.step()
        rig.saver.stop()
        self.assertEqual(len(list(self.folder.iterdir())), 3)
        summary = rig.saver.summary()
        self.assertEqual((summary["saved"], summary["full"], summary["error"]), (3, True, None))

    def test_the_files_stay_small(self):
        rig = Rig(self.folder)
        for tick, name in enumerate(("frame-2.jpg", "frame-3.jpg", "frame-4.jpg", "frame-5.jpg")):
            rig.now = tick * 1.0
            rig.step((FRAMES / name).read_bytes())
        rig.saver.stop()
        sizes = [p.stat().st_size for p in self.folder.iterdir()]
        self.assertEqual(len(sizes), 4)
        # 60 kB a picture keeps a full run of 600 under 36 MB.
        self.assertLess(max(sizes), 60_000)

    def test_a_slow_save_does_not_delay_a_control_step(self):
        started = threading.Event()

        def slow(jpeg, line, rotate):
            started.set()
            time.sleep(1.0)
            return b""

        camera, stream = LatestFrame(), io.StringIO()
        saver = PictureSaver(self.folder, 90, interval_s=0, drawer=slow)
        saver.start()
        self.addCleanup(saver.stop)
        log = EventLog(stream, time.monotonic, "laptop_monotonic")
        controller = Controller(camera, NoMotionDrive(), toward_cup, log, time.monotonic, 150, 0.5, 1.0,
                                saver.on_command)
        camera.put(SEEN, time.monotonic())
        controller.arm()
        controller.step()
        self.assertTrue(started.wait(2))  # the saver's thread is now inside the slow save
        longest = 0.0
        for index in range(20):
            # Two real frames in turn, as a working camera's pictures differ: one repeated frame is a freeze.
            camera.put((NEWER, SEEN)[index % 2], time.monotonic())
            began = time.monotonic()
            controller.step()
            longest = max(longest, time.monotonic() - began)
            time.sleep(0.02)
        self.assertEqual(controller.state, "armed")
        self.assertLess(longest, 0.05)
        # Nothing queued behind the slow save: each newer picture replaced the one waiting.
        self.assertGreaterEqual(saver.replaced, 18)


class Runs(unittest.TestCase):
    def setUp(self):
        self.camera, self.robot = CameraStandIn(), RobotStandIn()
        self.addCleanup(self.camera.close)
        self.addCleanup(self.robot.close)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def test_watch_saves_pictures_beside_its_log_and_sends_the_robot_nothing(self):
        profile = self.folder / "profile.json"
        # The profile names the stand-in robot, as a real profile does: only watch itself keeps it out.
        profile.write_text(json.dumps({"camera_url": self.camera.url, "robot_address": "127.0.0.1",
                                       "robot_port": self.robot.port, "dashboard_port": 0}), encoding="utf-8")
        log = self.folder / "watch-run.jsonl"
        pictures = self.folder / "watch-run-pictures"

        def typed():
            wait_for(lambda: pictures.exists() and len(list(pictures.iterdir())) >= 2)
            yield "quit"

        with mock.patch.object(sys, "stdin", typed()), contextlib.redirect_stdout(io.StringIO()) as out:
            code = run.main(["watch", "--profile", str(profile), "--log", str(log)])
        self.assertEqual(code, 0)
        lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        commands = {line["n"]: line for line in lines if line["event"] == "command"}
        names = sorted(p.name for p in pictures.iterdir())
        self.assertGreaterEqual(len(names), 2)
        for name in names:
            n, command = re.fullmatch(r"(\d{6})-([FBLRS])\.jpg", name).groups()
            self.assertEqual(commands[int(n)]["command"], command)
        summary = [line for line in lines if line["event"] == "pictures"]
        self.assertEqual([(line["saved"], line["folder"]) for line in summary], [(len(names), str(pictures))])
        self.assertIn("Pictures: ", out.getvalue())
        self.assertEqual((self.robot.requests, self.robot.lines), ([], []))

    def test_each_go_to_item_picture_matches_a_log_line_holding_the_numbers_to_tune_on(self):
        # Later ask: every saved picture can be matched to its exact log line (frame time, box,
        # confidence, offset from center, bottom edge, chosen move), so the thresholds can be tuned from them.
        pictures = self.folder / "watch-run-pictures"
        stream = io.StringIO()
        profile = dict(run.load_profile(None, False), camera_url=self.camera.url, dashboard_port=0)
        cup = Box("cup", 0.77, 0.28, 0.32, 0.48, 0.62)  # its center 0.38 across, its bottom edge 0.62 down
        policy = GoToItem(detector=lambda picture: [cup], settings=goto_item.load_settings(self.folder),
                          rotate=profile["rotate"])

        def typed():
            wait_for(lambda: pictures.exists() and len(list(pictures.iterdir())) >= 2)
            yield "quit"

        run.watch(profile, policy, stream, typed(), io.StringIO(), pictures)
        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
        commands = {line["n"]: line for line in lines if line["event"] == "command"}
        names = sorted(p.name for p in pictures.iterdir())
        self.assertGreaterEqual(len(names), 2)
        for name in names:
            n, move = re.fullmatch(r"(\d{6})-([FBLRS])\.jpg", name).groups()
            line = commands[int(n)]
            seen = line["observed"]
            self.assertEqual(line["command"], move, name)
            self.assertIsInstance(line["frame_t_s"], float)
            self.assertEqual(seen["boxes"], [{"label": "cup", "confidence": 0.77, "box": [0.28, 0.32, 0.48, 0.62]}])
            self.assertEqual((seen["offset"], seen["bottom"]), (-0.12, 0.62))

    def test_live_saves_pictures_only_once_armed(self):
        pictures = self.folder / "live-run-pictures"
        stream = io.StringIO()
        profile = dict(run.load_profile(None, False), camera_url=self.camera.url, robot_address="127.0.0.1",
                       robot_port=self.robot.port, dashboard_port=0)

        def typed():
            wait_for(lambda: '"camera_up"' in stream.getvalue())
            time.sleep(1.2)  # disarmed: no command, so no picture
            self.assertFalse(pictures.exists())
            yield "arm"
            wait_for(lambda: pictures.exists() and len(list(pictures.iterdir())) >= 2)

        run.live(profile, toward_cup, stream, typed(), io.StringIO(), pictures)
        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
        arm = [line["n"] for line in lines if line["event"] == "arm"]
        sent = {line["n"] for line in lines if line["event"] == "command" and line["result"] == "sent"}
        numbers = [int(p.name[:6]) for p in pictures.iterdir()]
        self.assertGreaterEqual(len(numbers), 2)
        self.assertTrue(all(n > arm[0] and n in sent for n in numbers), (arm, numbers))


if __name__ == "__main__":
    unittest.main()
