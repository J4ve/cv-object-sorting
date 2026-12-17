"""Intent (the task's goal for the Figure-8 policy): estimate the line's near and far offset
and heading, keep the branch the robot arrived on at a crossing, slow or stop when the
choice is ambiguous, stop when the line is lost, stop at the configured finish, and drive
through the shared controller from what each camera frame shows, never from a timed path.

The frames are views cut from photos of real line tracks: see frames/README.md. They are
not the robot's camera or the course track.
"""
import io
import json
import math
import tempfile
import time
import unittest
from pathlib import Path

import cv2
import numpy as np
from standins import REPO, CameraStandIn, RobotStandIn

from src.robot import overlay, run
from src.robot.camera import Frame, LatestFrame, load_recording
from src.robot.controller import Controller
from src.robot.drive import NoMotionDrive
from src.robot.events import EventLog
from src.robot.figure8 import DEFAULTS, Figure8Policy, load_settings

PHOTOS = Path(__file__).resolve().parent / "frames"
LOOP = cv2.imread(str(PHOTOS / "loop-track.jpg"))
PEN = cv2.resize(cv2.imread(str(PHOTOS / "pen-track.jpg")), None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)

# The loop track is a broad dark line; the pen track a pale thin one.
LOOP_SETTINGS = dict(DEFAULTS, line="black", finish_crossings=0)
PEN_SETTINGS = dict(DEFAULTS, line="black", contrast=14, finish_crossings=0)


def view(photo, x, y, heading, size=(640, 360)):
    """The JPEG a camera would give standing at (x, y) of the photo and looking along heading."""
    width, height = size
    angle = math.radians(heading)
    center = (x + math.sin(angle) * height * 0.4, y - math.cos(angle) * height * 0.4)
    matrix = cv2.getRotationMatrix2D(center, heading, 1.0)
    matrix[0, 2] += width / 2 - center[0]
    matrix[1, 2] += height / 2 - center[1]
    picture = cv2.warpAffine(photo, matrix, size, borderMode=cv2.BORDER_REPLICATE)
    return cv2.imencode(".jpg", cv2.resize(picture, (640, 360), interpolation=cv2.INTER_CUBIC))[1].tobytes()


def pen_view(x, y, heading):
    return view(PEN, x, y, heading, (320, 180))


def along(poses, count):
    """count poses spaced evenly along a list of (x, y, heading)."""
    steps = np.linspace(0, len(poses) - 1, count)
    return [tuple(float(np.interp(t, range(len(poses)), [p[k] for p in poses])) for k in range(3)) for t in steps]


def decide(policy, jpegs):
    return [policy(Frame(seq, seq / 10, jpeg, seq / 10)) for seq, jpeg in enumerate(jpegs, 1)]


def held(jpeg, times=3):
    """What a standing robot sees: the same scene, as many frames as it takes to acquire."""
    return [jpeg] * times


class Steering(unittest.TestCase):
    def last(self, x, y, heading):
        return decide(Figure8Policy(LOOP_SETTINGS), held(view(LOOP, x, y, heading)))[-1]

    def test_a_straight_stretch_drives_forward_with_the_line_near_the_middle(self):
        decision = self.last(35, 700, 0)
        self.assertEqual(decision.command, "F")
        self.assertLess(abs(decision.observed["near"]), 0.1)
        self.assertLess(abs(decision.observed["heading_deg"]), 10)

    def test_a_curve_to_the_right_turns_right_and_one_to_the_left_turns_left(self):
        right, left = self.last(50, 400, 15), self.last(450, 870, 90)
        self.assertEqual((right.command, left.command), ("R", "L"))
        # The robot stands on the line, so what differs is where the line goes.
        self.assertGreater(right.observed["far"], 0.3)
        self.assertLess(left.observed["far"], -0.3)
        self.assertGreater(right.observed["heading_deg"], 0)
        self.assertLess(left.observed["heading_deg"], 0)


class Crossing(unittest.TestCase):
    UP = [(285, 840, 15), (295, 780, 20), (315, 710, 28), (335, 650, 35), (355, 610, 40), (385, 560, 45),
          (415, 525, 55)]
    DOWN = [(265, 420, 165), (280, 480, 155), (300, 540, 145), (330, 600, 140), (360, 650, 135),
            (380, 680, 130)]

    def test_the_arriving_branch_is_kept_and_the_crossing_counts_once_toward_the_finish(self):
        for name, poses in (("up", self.UP), ("down", self.DOWN)):
            # The same path sampled more and less finely, so frames fall all through the crossing.
            for count in (30, 45, 90):
                with self.subTest(name, frames=count):
                    policy = Figure8Policy(dict(PEN_SETTINGS, finish_crossings=1))
                    decisions = decide(policy, [pen_view(*pose) for pose in along(poses, count)])
                    # Once moving it never stops before the finish: a stopped robot sees the same
                    # frame for good. Nor does it turn: the other branch leaves at about 60 degrees.
                    moving = [d.command for d in decisions].index("F")
                    finish = [d.reason.startswith("finished") for d in decisions].index(True)
                    self.assertEqual({d.command for d in decisions[:moving]}, {"S"})
                    halted = [d.reason for d in decisions[moving:finish] if d.command != "F"]
                    self.assertEqual(halted, [])
                    crossing = [d for d in decisions if d.command == "F" and "crossing" in d.reason]
                    self.assertTrue(crossing)
                    self.assertEqual({d.speed for d in crossing}, {PEN_SETTINGS["slow_speed"]})
                    self.assertEqual(policy.crossings, 1)
                    self.assertEqual((decisions[-1].command, decisions[-1].reason),
                                     ("S", "finished: 1 crossings passed"))


    def test_a_crossing_lost_for_a_moment_under_the_robot_is_not_counted_again(self):
        # Sampled this finely, detection drops out for a few frames while the crossing is near.
        for name, poses in (("up", self.UP), ("down", self.DOWN)):
            for count in (60, 200):
                with self.subTest(name, frames=count):
                    policy = Figure8Policy(PEN_SETTINGS)
                    decide(policy, [pen_view(*pose) for pose in along(poses, count)])
                    self.assertEqual(policy.crossings, 1)


    def test_a_second_pass_counts_again_wherever_the_rows_are_set(self):
        # Rows moved for a part of the robot in view, or for a short look ahead.
        for near, far in ((0.9, 0.4), (0.55, 0.2), (0.9, 0.6)):
            with self.subTest(near_row=near, far_row=far):
                policy = Figure8Policy(dict(PEN_SETTINGS, near_row=near, far_row=far))
                jpegs = [pen_view(*pose) for pose in along(self.UP, 90)]
                counts = []
                for lap in range(2):
                    policy._expected = None     # round the loop, the line is met afresh
                    for i, jpeg in enumerate(jpegs):
                        policy(Frame(lap * len(jpegs) + i + 1, 0.0, jpeg, 0.0))
                    counts.append(policy.crossings)
                self.assertEqual(counts, [1, 2])


class Ambiguity(unittest.TestCase):
    def test_a_fork_slows_the_robot_far_off_and_stops_it_close_up(self):
        # Toward a T: no branch continues the way the robot came.
        jpegs = [pen_view(525, y, 0) for y in range(1300, 1100, -15)]
        decisions = decide(Figure8Policy(PEN_SETTINGS), jpegs)
        kinds = [("fork" in d.reason, "ambiguous" in d.reason, d.command) for d in decisions]
        slowed = kinds.index((True, False, "F"))
        stopped = kinds.index((False, True, "S"))
        self.assertLess(slowed, stopped)
        self.assertEqual(decisions[slowed].speed, PEN_SETTINGS["slow_speed"])
        self.assertEqual({d.command for d in decisions[stopped:]}, {"S"})
        self.assertEqual({d.command for d in decisions} - {"F", "S"}, set())


    def test_moving_the_rows_moves_what_counts_as_a_close_fork(self):
        # Rows raised to keep a part of the robot out of view: the same T, now close.
        policy = Figure8Policy(dict(PEN_SETTINGS, near_row=0.55, far_row=0.2))
        decision = decide(policy, held(pen_view(535, 1120, 0)))[-1]
        self.assertEqual((decision.command, decision.reason),
                         ("S", "ambiguous: two branches are equally likely"))

    def test_moving_the_rows_moves_what_counts_as_a_short_view(self):
        # A short look ahead: a line seen up to far_row is not a short view of it.
        policy = Figure8Policy(dict(PEN_SETTINGS, far_row=0.6))
        decisions = decide(policy, [pen_view(525, y, 0) for y in range(1300, 1240, -15)])
        self.assertEqual([(d.command, d.speed) for d in decisions[2:]], [("F", None)] * 2)


class LineLoss(unittest.TestCase):
    def test_bare_paper_stops_and_the_line_must_be_seen_again_several_times_to_move(self):
        line = view(LOOP, 35, 700, 0)
        bare = view(LOOP, 1100, 870, 0, (320, 180))
        policy = Figure8Policy(LOOP_SETTINGS)
        decisions = decide(policy, held(line, 4) + [bare] + held(line, 3))
        self.assertEqual([d.command for d in decisions], ["S", "S", "F", "F", "S", "S", "S", "F"])
        self.assertEqual(decisions[4].reason, "line not found near its last position")
        self.assertEqual(decisions[5].reason, "acquiring the line")

    def test_one_picture_counts_once_however_often_the_loop_asks(self):
        policy = Figure8Policy(LOOP_SETTINGS)
        frame = Frame(1, 0.0, view(LOOP, 35, 700, 0), 0.0)
        self.assertEqual({policy(frame).command for _ in range(5)}, {"S"})


class SharedController(unittest.TestCase):
    def test_arming_forgets_a_finished_run(self):
        policy = Figure8Policy(dict(LOOP_SETTINGS, finish_crossings=1, acquire_frames=1))
        policy.crossings = 1
        camera, drive, now = LatestFrame(), NoMotionDrive(), [0.0]
        log = EventLog(io.StringIO(), lambda: now[0], "recording")
        controller = Controller(camera, drive, policy, log, lambda: now[0], 150, 0.5, 1.0)
        camera.put(view(LOOP, 35, 700, 0), now[0])
        controller.arm()
        controller.step()
        self.assertEqual(drive.sent[-1], ("F", 150))

    def test_in_the_live_loop_the_robot_is_sent_what_the_camera_shows(self):
        line, bare = view(LOOP, 35, 700, 0), view(LOOP, 1100, 870, 0, (320, 180))
        # Two encodings of each scene, so the standing picture is not read as a frozen one.
        again = lambda jpeg: cv2.imencode(".jpg", cv2.imdecode(np.frombuffer(jpeg, np.uint8), 1),
                                          [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()
        camera, robot = CameraStandIn([line, again(line)]), RobotStandIn()
        self.addCleanup(camera.close)
        self.addCleanup(robot.close)
        stream = io.StringIO()

        def wait_for(condition):
            end = time.monotonic() + 10
            while not condition():
                self.assertLess(time.monotonic(), end, "timed out")
                time.sleep(0.01)

        def commands():
            wait_for(lambda: '"camera_up"' in stream.getvalue())
            yield "arm"
            wait_for(lambda: "/cmd?d=F&s=150" in robot.paths())
            camera.photos = [bare, again(bare)]
            wait_for(lambda: "line not found" in stream.getvalue())
            sent = len(robot.paths())
            wait_for(lambda: len(robot.paths()) > sent + 3)
            self.assertEqual(set(robot.paths()[sent:]), {"/cmd?d=S&s=0"})

        profile = dict(run.load_profile(None, False), camera_url=camera.url, robot_address="127.0.0.1",
                       robot_port=robot.port, dashboard_port=0)
        run.live(profile, Figure8Policy(LOOP_SETTINGS), stream, commands(), io.StringIO())
        self.assertNotIn('"fault"', stream.getvalue())


class Recorded(unittest.TestCase):
    def test_every_replayed_command_gets_an_overlay_on_its_own_frame(self):
        with tempfile.TemporaryDirectory() as directory:
            frames, out, log = Path(directory, "frames"), Path(directory, "out"), Path(directory, "log.jsonl")
            frames.mkdir()
            for i, pose in enumerate([(35, 700, 0)] * 3 + [(50, 400, 15)] * 3):
                (frames / ("%d.jpg" % i)).write_bytes(view(LOOP, *pose))
            with open(log, "w", encoding="utf-8") as stream:
                run.replay(load_recording(frames, 10), Figure8Policy(LOOP_SETTINGS), stream,
                           run.load_profile(None, False))
            overlay.main([str(log), str(frames), str(out)])
            lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
            commands = [line for line in lines if line["event"] == "command"]
            self.assertEqual([line["command"] for line in commands], ["S", "S", "F", "R", "R", "R"])
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["%05d.jpg" % i for i in range(1, 7)])
            # The traced line is drawn green over the dark track, at the logged near point.
            x, y = commands[-1]["observed"]["path"][0]
            drawn = cv2.imread(str(out / "00006.jpg"))[y * overlay.SCALE, x * overlay.SCALE]
            self.assertGreater(int(drawn[1]), 150)
            self.assertLess(int(drawn[2]), 100)
            # Below the text banner, each overlay is its own frame, not the other pose.
            def difference(picture, frame):
                saved = cv2.imread(str(out / ("%05d.jpg" % picture)))
                raw = cv2.imread(str(frames / ("%d.jpg" % frame)))
                raw = cv2.resize(raw, (saved.shape[1], saved.shape[0]))
                return cv2.absdiff(saved, raw)[80:].mean()
            self.assertLess(difference(1, 0), difference(1, 5))
            self.assertLess(difference(6, 5), difference(6, 0))


class Settings(unittest.TestCase):
    def test_the_example_file_is_the_defaults(self):
        self.assertEqual(load_settings(REPO / "src" / "robot" / "figure8.example.json"), DEFAULTS)

    def test_a_mistyped_setting_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "figure8.json")
            for bad in ({"colour": "white"}, {"line": "red"}, {"contrast": "40"}, {"rotate": 45},
                        {"far_row": 0.9, "near_row": 0.8}, {"far_row": 0.65}, {"turn_off": 0.5}):
                path.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaises(ValueError, msg=bad):
                    load_settings(path)


if __name__ == "__main__":
    unittest.main()
