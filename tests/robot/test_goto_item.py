"""Intent (the task's goal): a policy that turns toward the largest cup, bottle or sports ball
(0.5 confidence or more) and drives up to it. A move needs 3 agreeing frames, a jump of over
0.25 or a tie stops, a bottom edge at 0.75 holds until the next arm, and observed carries every
box. The cup-check tuning (CVOS-108, arrival hold answered A): the hold ends once the cup has
been clearly away for 1 s, a move survives up to 2 frames with no target, and a turn starts past
0.08 off center but stops only inside 0.05. Detector plus decision stay under 300 ms a frame. The rule runs on typed boxes; the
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

    def __init__(self, tick=None, **settings):
        self.boxes = []
        self.policy = GoToItem(detector=lambda picture: self.boxes, rotate=0,
                               settings=goto_item.check_settings(settings))
        self.seq = 0
        self.tick = tick

    def see(self, *boxes):
        self.boxes, self.seq = list(boxes), self.seq + 1
        # With a tick the first frame is at 0 s, like the search plan's timings; without, 0.1 s a frame.
        t = (self.seq - 1) * self.tick if self.tick else self.seq / 10
        return self.policy(Frame(self.seq, t, PHOTOS[0], 0.0))

    def commands(self, *frames):
        return [self.see(*boxes).command for boxes in frames]


class Rule(unittest.TestCase):
    def test_a_move_in_progress_survives_two_missed_frames_and_stops_on_the_third(self):
        for gone in ((), (box("laptop"),), (box("cup", 0.49),)):
            rig = Rig()
            self.assertEqual(rig.commands(*[(box(center_x=0.2),)] * 3)[-1], "L")
            self.assertEqual([rig.see(*gone).command, rig.see(*gone).command], ["L", "L"], gone)
            stopped = rig.see(*gone)
            self.assertEqual((stopped.command, stopped.reason), ("S", "no target"), gone)

    def test_the_move_goes_on_at_once_when_the_target_comes_back_after_a_miss(self):
        rig = Rig()
        left = (box(center_x=0.2),)
        self.assertEqual(rig.commands(*[left] * 3, (), left), ["S", "S", "L", "L", "L"])

    def test_a_missed_frame_before_the_move_is_sent_restarts_the_count(self):
        rig = Rig()
        left = (box(center_x=0.2),)
        self.assertEqual(rig.commands(left, left, (), left, left, left), ["S", "S", "S", "S", "S", "L"])

    def test_every_sighting_renews_the_miss_allowance(self):
        rig = Rig()
        left = (box(center_x=0.2),)
        frames = [left] * 3 + [(), ()] + [left] + [(), ()]
        self.assertEqual(rig.commands(*frames), ["S", "S", "L", "L", "L", "L", "L", "L"])

    def test_a_tie_is_not_a_missed_frame_and_stops_a_move_in_progress(self):
        rig = Rig()
        self.assertEqual(rig.commands(*[(box(center_x=0.2),)] * 3)[-1], "L")
        pair = (box("cup", center_x=0.3), box("bottle", center_x=0.7))
        self.assertEqual(rig.see(*pair).command, "S")

    def test_the_jump_guard_still_applies_across_a_missed_frame(self):
        rig = Rig()
        self.assertEqual(rig.commands(*[(box(center_x=0.2),)] * 3)[-1], "L")
        rig.see()
        self.assertEqual(rig.see(box(center_x=0.8)).reason, "target jumped between frames")

    def test_a_move_is_sent_only_on_the_third_agreeing_frame(self):
        rig = Rig()
        self.assertEqual(rig.commands(*[(box(center_x=0.2),)] * 4), ["S", "S", "L", "L"])

    def test_the_target_more_than_0_08_from_the_middle_is_pivoted_toward(self):
        for center, expected in ((0.41, "L"), (0.59, "R"), (0.42, "F"), (0.58, "F")):
            rig = Rig()
            self.assertEqual(rig.commands(*[(box(center_x=center),)] * 3)[-1], expected, center)

    def test_a_turn_in_progress_goes_on_until_the_target_is_within_0_05_of_the_middle(self):
        rig = Rig()
        frames = [(box(center_x=0.3),)] * 3 + [(box(center_x=0.44),), (box(center_x=0.449),)]
        self.assertEqual(rig.commands(*frames), ["S", "S", "L", "L", "L"])
        self.assertEqual(rig.commands(*[(box(center_x=0.46),)] * 3), ["S", "S", "F"])

    def test_a_target_between_0_05_and_0_08_off_center_does_not_start_a_turn(self):
        for center in (0.44, 0.56, 0.421, 0.579):
            rig = Rig()
            self.assertEqual(rig.commands(*[(box(center_x=center),)] * 3)[-1], "F", center)

    def test_the_turn_limits_are_exactly_0_08_to_start_and_0_05_to_stop(self):
        starts = Rig()
        self.assertEqual(starts.commands(*[(box(center_x=0.42),)] * 3)[-1], "F")
        self.assertEqual(starts.commands(*[(box(center_x=0.419),)] * 3)[-1], "L")
        stops = Rig()
        stops.commands(*[(box(center_x=0.3),)] * 3)
        self.assertEqual(stops.commands(*[(box(center_x=0.449),)] * 3), ["L", "L", "L"])
        self.assertEqual(stops.commands(*[(box(center_x=0.45),)] * 3), ["S", "S", "F"])

    def test_center_noise_around_the_old_0_08_line_does_not_flip_the_move(self):
        # Steps of 0.01 to 0.025 (the cup check's frame-to-frame noise had a p90 of 0.026) around 0.42.
        centers = [0.40, 0.425, 0.405, 0.43, 0.41, 0.435, 0.40, 0.42]
        commands = Rig().commands(*[(box(center_x=c),) for c in centers])
        self.assertEqual(commands, ["S", "S", "L", "L", "L", "L", "L", "L"])

    def test_a_centered_target_above_0_75_drives_and_at_0_75_holds_until_the_next_arm(self):
        rig = Rig()
        self.assertEqual(rig.commands(*[(box(bottom=0.7),)] * 3)[-1], "F")
        self.assertEqual(rig.commands(*[(box(bottom=0.75),)] * 3), ["S", "S", "S"])
        # Held: a target far from the middle and far from the stop line still gets nothing.
        self.assertEqual(rig.commands(*[(box(center_x=0.1, bottom=0.3),)] * 5), ["S"] * 5)
        rig.policy.reset()
        self.assertEqual(rig.commands(*[(box(center_x=0.1, bottom=0.3),)] * 3)[-1], "L")

    def arrived(self):
        rig = Rig()
        self.assertEqual(rig.commands(*[(box(bottom=0.8),)] * 3), ["S", "S", "S"])
        return rig

    def test_the_arrival_hold_ends_once_the_cup_is_clearly_away_for_1_s(self):
        # Frames are 0.1 s apart: the 11th away frame is the first one a full second after the first.
        rig = self.arrived()
        far = (box(bottom=0.5),)
        self.assertEqual(rig.commands(*[far] * 10), ["S"] * 10)
        self.assertEqual(rig.commands(*[far] * 3), ["S", "S", "F"])

    def test_a_cup_missing_for_1_s_releases_the_hold_and_it_drives_when_the_cup_returns(self):
        rig = self.arrived()
        self.assertEqual(rig.commands(*[()] * 11), ["S"] * 11)
        self.assertEqual(rig.commands(*[(box(bottom=0.5),)] * 3), ["S", "S", "F"])

    def test_the_hold_stays_while_the_cup_is_near_or_away_for_under_1_s(self):
        rig = self.arrived()
        near, far = (box(bottom=0.7),), (box(bottom=0.5),)
        self.assertEqual(rig.commands(*[near] * 30), ["S"] * 30)
        # Away for 0.9 s, then back near: the clock starts over, so a second 0.9 s does not release it.
        self.assertEqual(rig.commands(*[far] * 10, near, *[far] * 10), ["S"] * 21)

    def test_a_second_arrival_holds_again_and_is_released_by_its_own_1_s(self):
        rig = self.arrived()
        rig.commands(*[()] * 11)
        self.assertEqual(rig.commands(*[(box(bottom=0.8),)] * 3), ["S", "S", "S"])
        self.assertEqual(rig.commands(*[(box(bottom=0.8),)] * 5), ["S"] * 5)
        self.assertEqual(rig.commands(*[()] * 10), ["S"] * 10)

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

    def test_observed_carries_the_targets_offset_from_center_and_bottom_edge(self):
        # Later ask (saved pictures): each move's log line holds the numbers its thresholds are tuned on.
        rig = Rig()
        observed = rig.see(box("cup", 0.8, center_x=0.38, bottom=0.62)).observed
        self.assertEqual((observed["offset"], observed["bottom"]), (-0.12, 0.62))
        observed = rig.see(box("laptop", 0.9)).observed
        self.assertEqual((observed["target"], observed["offset"], observed["bottom"]), (None, None, None))


class Search(unittest.TestCase):
    """Source: the CVOS-139 plan card and its answers (a turn, pause, look search). Frames come on the
    laptop's 109 ms grid, the first at 0 s. Every expected list is worked out from the settings
    (pause 0.3 s, 3 look frames, turn 0.2 s), not read from the rule."""

    TICK = 0.109
    STEP = ["L", "L", "S", "S", "S", "S", "S"]   # one step: 2 turn frames, then pause and look (0.763 s)

    def rig(self, **settings):
        return Rig(tick=self.TICK, **({"search": "L"} | settings))

    def test_with_nothing_in_view_it_turns_twice_a_step_12_times_then_holds_from_9_701_s(self):
        rig = self.rig()
        decisions = [rig.see() for _ in range(99)]
        # First L at frame 5 (0.545 s), a step every 7 frames (0.763 s), the last look at frame 89 (9.701 s).
        self.assertEqual([d.command for d in decisions], ["S"] * 5 + self.STEP * 12 + ["S"] * 10)
        self.assertEqual(decisions[88].reason, "searching: look 2 of 3")
        self.assertEqual(decisions[89].reason, "searched 12 steps: nothing found; holding until the next arm")
        self.assertTrue(all(d.speed is None for d in decisions))

    def test_search_off_keeps_stopping_with_no_target(self):
        for rig in (Rig(tick=self.TICK), Rig(tick=self.TICK, search="off")):
            decisions = [rig.see() for _ in range(30)]
            self.assertEqual({d.command for d in decisions}, {"S"})
            self.assertEqual({d.reason for d in decisions}, {"no target"})
            self.assertEqual(decisions[-1].observed["search"], {"phase": None, "step": 0, "turn": None})

    def test_the_turn_direction_is_the_side_of_the_last_target_else_the_setting(self):
        right = self.rig(search="R")
        self.assertEqual(right.commands(*[()] * 8), ["S"] * 5 + ["R", "R", "S"])
        # One left-of-middle sighting, then nothing: L although the setting says R. The search starts on
        # the first empty frame (frame 1), so the first turn is at frame 6.
        rig = self.rig(search="R")
        self.assertEqual(rig.commands((box(center_x=0.2),), *[()] * 8), ["S"] * 6 + ["L", "L", "S"])
        # A target right of the middle turns it R even when the setting says L.
        rig = self.rig(search="L")
        self.assertEqual(rig.commands((box(center_x=0.8),), *[()] * 8), ["S"] * 6 + ["R", "R", "S"])

    def test_a_tied_pair_sets_no_side(self):
        rig = self.rig(search="R")
        pair = (box("cup", center_x=0.2), box("bottle", center_x=0.25))
        self.assertEqual(rig.commands(pair, *[()] * 8), ["S"] * 6 + ["R", "R", "S"])

    def test_the_pause_and_the_turn_last_as_long_as_the_settings_say(self):
        rig = self.rig(search="R", search_pause_s=1.0, search_turn_s=0.5)
        # Pause 1.0 s: first look at frame 10 (1.09 s), the third at frame 12; the turn runs 5 frames (0.5 s).
        self.assertEqual(rig.commands(*[()] * 19), ["S"] * 12 + ["R"] * 5 + ["S"] * 2)

    def test_observed_names_the_phase_the_step_and_the_turn(self):
        rig = self.rig()
        seen = [rig.see().observed["search"] for _ in range(8)]
        self.assertEqual(seen[0], {"phase": "pause", "step": 0, "turn": None})
        self.assertEqual(seen[3], {"phase": "look", "step": 0, "turn": None})
        self.assertEqual(seen[5], {"phase": "turn", "step": 1, "turn": "L"})
        self.assertEqual(seen[7], {"phase": "pause", "step": 1, "turn": None})

    def test_a_target_ends_a_turn_at_once_and_the_rule_decides_after_3_agreeing_frames(self):
        rig = self.rig()
        commands = rig.commands(*[()] * 6, *[(box(center_x=0.3),)] * 3)
        self.assertEqual(commands, ["S"] * 5 + ["L", "S", "S", "L"])

    def test_a_target_during_the_pause_restarts_the_search_from_its_pause(self):
        rig = self.rig()
        rig.commands(*[()] * 3)
        self.assertEqual(rig.see(box(center_x=0.2)).observed["search"]["phase"], None)
        # The next empty frame begins a new pause: 5 more S, the turn at the sixth.
        self.assertEqual(rig.commands(*[()] * 7), ["S"] * 5 + ["L", "L"])

    def test_a_move_toward_a_target_resets_the_step_count_but_a_one_frame_sighting_does_not(self):
        rig = self.rig(search_steps=1)
        self.assertEqual(rig.commands(*[()] * 13), ["S"] * 5 + ["L", "L"] + ["S"] * 6)
        # One frame in view, then nothing: still out of steps, so a pause and 3 looks and no turn.
        self.assertEqual(rig.commands((box(center_x=0.2),), *[()] * 8), ["S"] * 9)
        # Three agreeing frames send L, two missed frames ride through, and the steps start over.
        self.assertEqual(rig.commands(*[(box(center_x=0.2),)] * 3, *[()] * 10),
                         ["S", "S", "L"] + ["L", "L"] + ["S"] * 5 + ["L", "L"] + ["S"])

    def test_it_never_runs_in_a_tie_a_jump_stop_the_ride_through_or_the_arrival_hold(self):
        pair = (box("cup", center_x=0.3), box("bottle", center_x=0.7))
        rig = self.rig()
        for _ in range(12):
            self.assertEqual(rig.see(*pair).observed["search"]["phase"], None)
        rig = self.rig()
        rig.commands(*[(box(center_x=0.2),)] * 3)
        jump = rig.see(box(center_x=0.5))
        self.assertEqual((jump.reason, jump.observed["search"]["phase"]), ("target jumped between frames", None))
        rig = self.rig()
        rig.commands(*[(box(center_x=0.2),)] * 3)
        ride = [rig.see(), rig.see()]
        self.assertEqual([(d.command, d.observed["search"]["phase"]) for d in ride], [("L", None)] * 2)
        self.assertEqual(rig.see().observed["search"]["phase"], "pause")
        rig = self.rig()
        rig.commands(*[(box(bottom=0.8),)] * 3)
        held = [rig.see() for _ in range(8)]
        self.assertEqual({(d.command, d.observed["search"]["phase"]) for d in held}, {("S", None)})

    def test_a_frame_with_a_target_waiting_for_agreement_does_not_search(self):
        rig = self.rig()
        for decision in [rig.see(box(center_x=0.2)), rig.see(box(center_x=0.2))]:
            self.assertEqual((decision.command, decision.observed["search"]["phase"]), ("S", None))

    def test_a_new_arm_forgets_the_step_count_and_the_side(self):
        rig = self.rig(search_steps=1)
        rig.commands((box(center_x=0.8),), *[()] * 12)
        rig.policy.reset()
        self.assertEqual(rig.commands(*[()] * 8), ["S"] * 5 + ["L", "L", "S"])


class Settings(unittest.TestCase):
    def test_defaults_name_the_three_classes_and_0_5(self):
        settings = goto_item.load_settings(NO_FILE)
        self.assertEqual((settings["classes"], settings["confidence"]), (["cup", "bottle", "sports ball"], 0.5))

    def test_the_example_file_is_valid(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "goto_item.json").write_bytes((REPO / "src" / "robot" / "goto_item.example.json").read_bytes())
            self.assertEqual(goto_item.load_settings(folder)["classes"], ["cup", "bottle", "sports ball"])

    def test_the_search_settings_default_to_off_and_the_plans_numbers(self):
        settings = goto_item.load_settings(NO_FILE)
        self.assertEqual((settings["search"], settings["search_turn_s"], settings["search_pause_s"],
                          settings["search_steps"]), ("off", 0.2, 0.3, 12))
        example = json.loads((REPO / "src" / "robot" / "goto_item.example.json").read_text(encoding="utf-8"))
        self.assertEqual(goto_item.check_settings(example)["search"], "off")

    def test_the_search_settings_accept_their_limits_and_refuse_outside_them(self):
        for key, good, bad in (("search", ["L", "R", "off"], ["l", "LEFT", None, True]),
                               ("search_turn_s", [0.1, 0.5], [0.09, 0.51, "0.2", True]),
                               ("search_pause_s", [0.1, 1.0, 1], [0.09, 1.01, None]),
                               ("search_steps", [1, 24], [0, 25, 2.5, True, "12"])):
            for value in good:
                self.assertEqual(goto_item.check_settings({key: value})[key], value)
            for value in bad:
                with self.assertRaises(ValueError, msg=(key, value)):
                    goto_item.check_settings({key: value})

    def test_a_bad_file_is_refused_with_a_message(self):
        for text in ('{"classes": []}', '{"confidence": 0.1}', '{"confidence": true}', '{"clases": ["cup"]}', "[]"):
            with tempfile.TemporaryDirectory() as folder:
                (Path(folder) / "goto_item.json").write_text(text, encoding="utf-8")
                with self.assertRaises(ValueError, msg=text):
                    goto_item.load_settings(folder)


class Turn(unittest.TestCase):
    def test_the_detector_gets_the_frame_turned_by_the_profiles_rotate(self):
        from PIL import Image
        source = (FRAMES / "frame-1.jpg").read_bytes()
        width, height = Image.open(io.BytesIO(source)).size
        for rotate, size in ((0, (width, height)), (90, (height, width)), (180, (width, height)), (270, (height, width))):
            seen = []
            policy = GoToItem(detector=lambda picture: seen.append(picture.size) or [])
            policy.prepare(run.load_profile(None, False) | {"rotate": rotate}, NO_FILE)
            policy(Frame(1, 0.0, source, 0.0))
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
    """Raw phone-camera frames (frame-1 to frame-5, see tests/robot/frames/README.md) through run.py
    replay with YOLO26n on the processor. The frames hold no cup, bottle or ball, so the cup
    expectations are not asserted here."""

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

    def test_detector_plus_decision_stay_under_300_ms_a_frame_on_this_computer(self):
        # The budget is the 600 ms watchdog minus the 300 ms command allowance; a desktop measured about 40 ms.
        commands = self.replay("frame-3.jpg", copies=10)
        self.assertLess(max(c["observed"]["total_ms"] for c in commands), 300)

    def test_main_replay_runs_the_policy_by_name_with_no_robot(self):
        with tempfile.TemporaryDirectory() as folder:
            frames = Path(folder) / "frames"
            frames.mkdir()
            for i in range(3):
                (frames / ("%d.jpg" % i)).write_bytes((FRAMES / "frame-1.jpg").read_bytes())
            profile = Path(folder) / "profile.json"
            profile.write_text('{"rotate": 0}', encoding="utf-8")
            log = Path(folder) / "log.jsonl"
            with contextlib.redirect_stdout(io.StringIO()):
                code = run.main(["replay", str(frames), "--policy", "src.robot.goto_item:policy",
                                 "--profile", str(profile), "--log", str(log)])
            lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(code, 0)
        self.assertEqual(len([line for line in lines if line["event"] == "command"]), 3)


if __name__ == "__main__":
    unittest.main()
