"""Intent (the task's goal): a policy that turns toward the largest cup, bottle or sports ball
(0.5 confidence or more) and drives up to it. A move needs 3 agreeing frames, a jump of over
0.25 or a tie stops, a bottom edge at 0.75 holds until the next arm, and observed carries every
box. Detector plus decision stay under 300 ms a frame. The rule runs on typed boxes; the
YOLO26n tests replay real camera frames (tests/robot/frames/README.md) through run.py."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from standins import PHOTOS, REPO

from src.robot import goto_item, run
from src.robot.camera import Frame, load_recording
from src.robot.goto_item import Box, GoToItem

FRAMES = REPO / "tests" / "robot" / "frames" / "items"
NO_FILE = REPO / "no-settings-here"
try:
    import ultralytics  # noqa: F401
    HAVE_YOLO = True
except ImportError:
    HAVE_YOLO = False


def box(label="cup", confidence=0.8, center_x=0.5, bottom=0.5, width=0.2, height=0.3):
    return Box(label, confidence, center_x - width / 2, bottom - height, center_x + width / 2, bottom)


class Rig:
    """The policy with a detector slot that returns the boxes set for the next frame."""

    def __init__(self):
        self.boxes = []
        self.policy = GoToItem(detector=lambda picture: self.boxes, rotate=0,
                               settings=goto_item.load_settings(NO_FILE))
        self.seq = 0

    def see(self, *boxes):
        self.boxes, self.seq = list(boxes), self.seq + 1
        return self.policy(Frame(self.seq, self.seq / 10, PHOTOS[0], 0.0))

    def commands(self, *frames):
        return [self.see(*boxes).command for boxes in frames]


class Rule(unittest.TestCase):
    def test_a_target_that_vanishes_mid_move_stops_at_once(self):
        for gone in ((), (box("laptop"),), (box("cup", 0.49),)):
            rig = Rig()
            self.assertEqual(rig.commands(*[(box(center_x=0.2),)] * 3)[-1], "L")
            stopped = rig.see(*gone)
            self.assertEqual((stopped.command, stopped.reason), ("S", "no target"), gone)

    def test_a_move_is_sent_only_on_the_third_agreeing_frame(self):
        rig = Rig()
        self.assertEqual(rig.commands(*[(box(center_x=0.2),)] * 4), ["S", "S", "L", "L"])

    def test_the_target_more_than_0_08_from_the_middle_is_pivoted_toward(self):
        for center, expected in ((0.41, "L"), (0.59, "R"), (0.42, "F"), (0.58, "F")):
            rig = Rig()
            self.assertEqual(rig.commands(*[(box(center_x=center),)] * 3)[-1], expected, center)

    def test_a_centered_target_above_0_75_drives_and_at_0_75_holds_until_the_next_arm(self):
        rig = Rig()
        self.assertEqual(rig.commands(*[(box(bottom=0.7),)] * 3)[-1], "F")
        self.assertEqual(rig.commands(*[(box(bottom=0.75),)] * 3), ["S", "S", "S"])
        # Held: a target far from the middle and far from the stop line still gets nothing.
        self.assertEqual(rig.commands(*[(box(center_x=0.1, bottom=0.3),)] * 5), ["S"] * 5)
        rig.policy.reset()
        self.assertEqual(rig.commands(*[(box(center_x=0.1, bottom=0.3),)] * 3)[-1], "L")

    def test_one_frame_at_the_stop_line_stops_but_does_not_hold_the_run(self):
        rig = Rig()
        frames = [(box(bottom=0.76),)] + [(box(bottom=0.6),)] * 3
        self.assertEqual(rig.commands(*frames), ["S", "S", "S", "F"])

    def test_a_target_that_jumps_over_0_25_stops_and_restarts_the_count(self):
        rig = Rig()
        self.assertEqual(rig.commands(*[(box(center_x=0.2),)] * 3)[-1], "L")
        jump = rig.see(box(center_x=0.5))
        self.assertEqual((jump.command, jump.reason), ("S", "target jumped between frames"))
        self.assertEqual(rig.commands(*[(box(center_x=0.5),)] * 3), ["S", "S", "F"])

    def test_the_jump_limit_is_exactly_0_25_of_the_picture(self):
        for second_center, jumped in ((0.5, False), (0.51, True)):
            rig = Rig()
            rig.commands(*[(box(center_x=0.25),)] * 3)
            reason = rig.see(box(center_x=second_center)).reason
            self.assertEqual(reason == "target jumped between frames", jumped, second_center)

    def test_the_tie_limit_is_exactly_10_percent_of_the_largest_area(self):
        for narrower, tie in ((0.9, True), (0.89, False)):
            rig = Rig()
            pair = (Box("cup", 0.9, 0.0, 0.0, 1.0, 1.0), Box("bottle", 0.9, 0.0, 0.0, narrower, 1.0))
            self.assertEqual(rig.see(*pair).observed["tie"], tie, narrower)

    def test_two_targets_of_about_the_same_size_stop(self):
        rig = Rig()
        pair = (box("cup", center_x=0.3), box("bottle", center_x=0.7))
        self.assertEqual(rig.commands(*[pair] * 4), ["S"] * 4)

    def test_the_largest_wanted_box_is_the_target_and_unwanted_or_unsure_ones_are_not(self):
        rig = Rig()
        boxes = (box("laptop", 0.95, width=0.9, height=0.9), box("cup", 0.49, width=0.8, height=0.8),
                 box("cup", 0.9, width=0.1, height=0.1), box("sports ball", 0.5, width=0.3, height=0.3))
        observed = rig.see(*boxes).observed
        self.assertEqual(observed["target"]["label"], "sports ball")
        self.assertEqual(len(observed["boxes"]), 4)

    def test_the_same_picture_is_not_counted_twice(self):
        rig = Rig()
        rig.see(box(center_x=0.2))
        again = rig.policy(Frame(rig.seq, 0.2, PHOTOS[0], 0.0))
        self.assertEqual(again.observed["agree"], 1)

    def test_observed_carries_every_box_the_target_and_the_detector_time(self):
        rig = Rig()
        observed = rig.see(box("cup", 0.8, 0.5, 0.5), box("laptop", 0.9)).observed
        self.assertEqual([b["label"] for b in observed["boxes"]], ["cup", "laptop"])
        self.assertEqual(observed["target"]["label"], "cup")
        json.dumps(observed, allow_nan=False)
        self.assertIn("detector_ms", observed)


class Settings(unittest.TestCase):
    def test_defaults_name_the_three_classes_and_0_5(self):
        settings = goto_item.load_settings(NO_FILE)
        self.assertEqual((settings["classes"], settings["confidence"]), (["cup", "bottle", "sports ball"], 0.5))

    def test_the_example_file_is_valid(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "goto_item.json").write_bytes((REPO / "src" / "robot" / "goto_item.example.json").read_bytes())
            self.assertEqual(goto_item.load_settings(folder)["classes"], ["cup", "bottle", "sports ball"])

    def test_a_bad_file_is_refused_with_a_message(self):
        for text in ('{"classes": []}', '{"confidence": 0.1}', '{"confidence": true}', '{"clases": ["cup"]}', "[]"):
            with tempfile.TemporaryDirectory() as folder:
                (Path(folder) / "goto_item.json").write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError, msg=text):
                    goto_item.load_settings(folder)


class Turn(unittest.TestCase):
    def test_the_detector_gets_the_frame_turned_by_the_profiles_rotate(self):
        for rotate, size in ((0, (720, 1280)), (90, (1280, 720)), (180, (720, 1280)), (270, (1280, 720))):
            seen = []
            policy = GoToItem(detector=lambda picture: seen.append(picture.size) or [])
            policy.prepare(run.load_profile(None, False) | {"rotate": rotate}, NO_FILE)
            policy(Frame(1, 0.0, (FRAMES / "cup-centered.jpg").read_bytes(), 0.0))
            self.assertEqual(seen, [size], rotate)

    def test_a_quarter_turn_clockwise_moves_the_top_left_corner_to_the_top_right(self):
        from PIL import Image
        source = Image.new("RGB", (16, 32), "white")
        for x in range(8):
            for y in range(8):
                source.putpixel((x, y), (255, 0, 0))
        jpeg = io.BytesIO()
        source.save(jpeg, "JPEG", quality=100, subsampling=0)
        turned = goto_item.turn_upright(jpeg.getvalue(), 90)
        self.assertEqual(turned.size, (32, 16))
        red = turned.getpixel((28, 4))
        self.assertGreater(red[0] - red[1], 100)


@unittest.skipUnless(HAVE_YOLO, "needs requirements-detector.txt (ultralytics, CPU torch)")
class RealFrames(unittest.TestCase):
    """Real camera frames through run.py replay with YOLO26n on the processor. They are annotated
    copies from an earlier detector comparison (see tests/robot/frames/README.md)."""

    def replay(self, name, copies=4, rotate=0):
        policy = GoToItem()
        policy.prepare(run.load_profile(None, False) | {"rotate": rotate}, NO_FILE)
        stream = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            for i in range(copies):
                (Path(folder) / ("%02d.jpg" % i)).write_bytes((FRAMES / name).read_bytes())
            run.replay(load_recording(folder, 10), policy, stream, run.load_profile(None, False))
        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
        return [line for line in lines if line["event"] == "command"]

    def test_a_centered_mug_is_driven_toward_after_three_frames(self):
        commands = self.replay("cup-centered.jpg")
        self.assertEqual([c["command"] for c in commands], ["S", "S", "F", "F"])
        target = commands[-1]["observed"]["target"]
        self.assertEqual(target["label"], "cup")
        self.assertAlmostEqual(sum(target["box"][::2]) / 2, 0.45, delta=0.03)
        self.assertAlmostEqual(target["box"][3], 0.72, delta=0.03)
        self.assertEqual({c["result"] for c in commands}, {"not sent: no-motion replay"})

    def test_a_mug_left_of_the_middle_with_a_bottle_beside_it_pivots_left_and_logs_both(self):
        commands = self.replay("mug-and-spray-can.jpg")
        self.assertEqual([c["command"] for c in commands], ["S", "S", "L", "L"])
        observed = commands[-1]["observed"]
        self.assertEqual(observed["target"]["label"], "cup")
        self.assertEqual({"cup", "bottle"} - {b["label"] for b in observed["boxes"]}, set())

    def test_a_frame_with_only_a_laptop_has_no_target_but_logs_the_laptop(self):
        commands = self.replay("laptop-only.jpg")
        self.assertEqual({c["command"] for c in commands}, {"S"})
        self.assertIsNone(commands[-1]["observed"]["target"])
        self.assertEqual(commands[-1]["observed"]["boxes"][0]["label"], "laptop")

    def test_detector_plus_decision_stay_under_300_ms_a_frame_on_this_computer(self):
        # The budget is the 600 ms watchdog minus the 300 ms command allowance; a desktop measured about 40 ms.
        commands = self.replay("mug-and-spray-can.jpg", copies=10)
        self.assertLess(max(c["observed"]["total_ms"] for c in commands), 300)

    def test_main_replay_runs_the_policy_by_name_with_no_robot(self):
        with tempfile.TemporaryDirectory() as folder:
            frames = Path(folder) / "frames"
            frames.mkdir()
            for i in range(3):
                (frames / ("%d.jpg" % i)).write_bytes((FRAMES / "cup-centered.jpg").read_bytes())
            profile = Path(folder) / "profile.json"
            profile.write_text('{"rotate": 0}', encoding="utf-8")
            log = Path(folder) / "log.jsonl"
            with contextlib.redirect_stdout(io.StringIO()):
                code = run.main(["replay", str(frames), "--policy", "src.robot.goto_item:policy",
                                 "--profile", str(profile), "--log", str(log)])
            lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(code, 0)
        self.assertEqual([line["command"] for line in lines if line["event"] == "command"], ["S", "S", "F"])


if __name__ == "__main__":
    unittest.main()
