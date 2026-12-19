"""Intent (the task's goal): the planned scenario, "pick one item, approach it, beep when close,
then go to the container", with the captain's later ask that at the container it beeps until the
item is out of the scooper. The mission steps up to the item, beeps until the scooper shows it
loaded, then steps to the container sign and beeps until the scooper shows it unloaded.
Later ask (Dec 18): once the item is scooped, the box around it in the scooper looks different
from the other boxes, so the page shows what the robot carries. Bug from the floor (camera-only
check watch-20261219-floor5-part1b): a hand held still at the scooper's end for a second was
taken for the item, so the box and the start toward the sign came too early. Later ask: when the
item is taken back out of the scooper before any sign, its box clears. Later ask: the page boxes
every object the camera's model detects in the scene, not only the target. Later ask: with the
item in the scooper, on the way to the sign, the robot steers around objects in its path.
Later ask: while the scooper is loaded, the robot never switches to another object as its target.
Bugs from floor test 6's camera-only check (watch-20261219-floor6-part1c) and a later report: the
scooper boxed as a sink was taken for the item, and a profile's speed cap of 150 below the 160
forward step faulted the first forward step mid-run. Later ask: when an object hides the sign or
stands in front of it, the robot goes around that object (turn away, 2 steps, turn back) and looks
again, instead of circling or driving into it.
Later ask (Dec 19): a run that starts with the item already in the scooper skips the search for an
item and goes to the sign, where objects in the path count as obstacles. Test 1's two floor runs
started that way, and the search took a storage bin, then a bottle, for the item. In both, the
camera's first picture was nearly black (mean gray 15 and 16), and its scooper read as empty.
Pictures are real sample photos (see test_scooper_beep); the item detector is a stand-in that
reports the boxes a test sets, since no committed photo holds a cup."""
import io
import unittest

from PIL import Image, ImageEnhance

from test_goto_sign import picture_with_sign
from standins import PHOTOS
from test_scooper_beep import BOX, Scene, with_patch

from src.robot.camera import Frame
from src.robot.goto_item import Box
from src.robot.goto_sign import ArucoSigns
from src.robot.mission import GoToItemSteps, Mission, check_settings


class Rig:
    def __init__(self, **settings):
        self.now = 100.0
        self.items = []
        clock = lambda: self.now  # noqa: E731
        item = GoToItemSteps(detector=lambda picture: list(self.items), rotate=0, clock=clock)
        self.mission = Mission(item=item, settings=check_settings(dict({"marker_id": 20}, **settings)), clock=clock)
        self.mission._legs[1]._detector = ArucoSigns()
        self.mission._legs[1]._rotate = 0
        self.mission.use_clock(clock)
        self.seq = 0

    def look(self, jpeg, seconds=0.1):
        self.now += seconds
        self.seq += 1
        return self.mission(Frame(self.seq, self.now, jpeg, 0.0))

    def hold(self, jpeg, seconds):
        return [self.look(jpeg) for _ in range(round(seconds / 0.1))]


def cup(center_x, bottom, height=0.2, width=0.15):
    return Box("cup", 0.8, center_x - width / 2, bottom - height, center_x + width / 2, bottom)


def darkened(jpeg, factor):
    """The picture at `factor` of its brightness, as a camera still waking up sends it."""
    with Image.open(io.BytesIO(jpeg)) as picture:
        dark = ImageEnhance.Brightness(picture.convert("RGB")).enhance(factor)
    out = io.BytesIO()
    dark.save(out, "JPEG", quality=90)
    return out.getvalue()


def held(decision):
    """The decision's box for the item in the scooper, or None."""
    boxes = (decision.observed or {}).get("boxes", [])
    return next((box for box in boxes if box.get("kind") == "held"), None)


class Mission_(unittest.TestCase):
    def test_steps_to_the_item_then_beeps_until_it_is_loaded(self):
        rig, scene = Rig(), Scene()
        rig.items = [cup(0.2, 0.5)]
        first = rig.look(scene.empty, 0)
        self.assertEqual((first.command, first.reason.endswith("[item]")), ("L", True))
        rig.items = [cup(0.5, 0.5)]
        moves = [d.command for d in rig.hold(scene.empty, 1.0)]
        self.assertIn("F", moves[moves.index("S"):], moves)  # after the stop and settle
        rig.items = [cup(0.5, 0.8)]
        rest = rig.hold(scene.empty, 2.5)
        self.assertTrue(any(d.reason.startswith("arrived: cup bottom 0.80") for d in rest))
        self.assertTrue(all(d.observed["beep"] for d in rest[-10:]))
        self.assertTrue(rest[-1].reason.endswith("until an item is in the scooper [item]"), rest[-1].reason)

    def test_once_loaded_it_goes_to_the_container_sign_and_ends_when_the_item_is_taken_out(self):
        rig = Rig()
        at_item, at_container = Scene(marker_id=22), Scene()  # sign 20 is the container
        rig.items = [cup(0.5, 0.8)]
        rig.look(at_item.empty, 0)
        rig.hold(at_item.empty, 1.0)                   # learns the empty scooper
        loaded = rig.hold(at_item.loaded, 3.5)         # the item goes in and the hand is away
        self.assertTrue(any(d.reason == "arrived: an item is in the scooper [item]" for d in loaded))
        self.assertTrue(loaded[-1].reason.startswith("sign 20 not in view"), loaded[-1].reason)
        self.assertTrue(loaded[-1].reason.endswith("[container]"), loaded[-1].reason)
        self.assertFalse(loaded[-1].observed.get("beep"))
        toward = rig.look(picture_with_sign(0.52, 0.15))
        self.assertEqual((toward.command, toward.reason.endswith("[container]")), ("F", True))
        at_sign = rig.hold(at_container.loaded, 2.5)   # the sign 0.40 wide, the item still in
        self.assertTrue(any(d.reason.startswith("arrived: sign 20 width 0.40") for d in at_sign))
        self.assertTrue(all(d.observed["beep"] for d in at_sign[-10:]))
        unloaded = rig.hold(at_container.empty, 1.6)
        self.assertEqual(unloaded[-1].reason.split(":")[0], "done")
        self.assertFalse(unloaded[-1].observed["beep"])

    def test_from_loading_until_unloading_the_item_in_the_scooper_has_a_box_of_its_own(self):
        rig = Rig()
        at_item, at_container = Scene(marker_id=22), Scene()  # sign 20 is the container
        rig.items = [cup(0.5, 0.8)]
        rig.look(at_item.empty, 0)
        waiting = rig.hold(at_item.empty, 1.0)
        self.assertEqual([held(d) for d in waiting], [None] * len(waiting))
        loaded = rig.hold(at_item.loaded, 3.5)
        first = next(d for d in loaded if held(d))
        self.assertEqual(first.reason, "arrived: an item is in the scooper [item]")
        box = held(first)
        self.assertEqual(box["label"], "cup in scooper")
        # Scene pastes the item over the middle half of the scooper's width, 0.01 in from its top
        # and bottom; the box may spread or shrink by a few of the scooper's blurred pixels.
        left, top, right, bottom = BOX
        expected = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        for got, want in zip(box["box"], expected):
            self.assertAlmostEqual(got, want, delta=0.03)
        toward = rig.look(picture_with_sign(0.52, 0.15))
        self.assertIn("sign 20", [b["label"] for b in toward.observed["boxes"]])
        self.assertEqual(held(toward), box)
        at_sign = rig.hold(at_container.loaded, 2.5)
        self.assertEqual([held(d) for d in at_sign], [box] * len(at_sign))
        unloaded = rig.hold(at_container.empty, 1.6)
        self.assertEqual(unloaded[-1].reason.split(":")[0], "done")
        self.assertIsNone(held(unloaded[-1]))

    def test_a_hand_still_at_the_scooper_for_2_s_is_not_the_item_and_the_box_is_where_the_item_lands(self):
        rig = Rig()
        at_item = Scene(marker_id=22)
        left, top, right, bottom = BOX
        hand = with_patch(at_item.empty, PHOTOS[2], right - 0.15, top - 0.08, right, bottom)
        rig.items = [cup(0.5, 0.8)]
        rig.look(at_item.empty, 0)
        rig.hold(at_item.empty, 1.0)
        reaching = rig.hold(hand, 2.0)
        self.assertEqual([held(d) for d in reaching], [None] * len(reaching))
        self.assertTrue(reaching[-1].reason.endswith("until an item is in the scooper [item]"), reaching[-1].reason)
        loaded = rig.hold(at_item.loaded, 3.5)
        first = next(i for i, d in enumerate(loaded) if held(d))
        self.assertGreaterEqual(first, 29, "loaded after %.1f s of the item in" % ((first + 1) * 0.1))
        # Scene pastes the item over the middle half of the scooper's width.
        self.assertAlmostEqual(held(loaded[first])["box"][0], left + (right - left) * 0.25, delta=0.03)
        self.assertAlmostEqual(held(loaded[first])["box"][2], left + (right - left) * 0.75, delta=0.03)

    def test_an_item_taken_out_on_the_way_clears_its_box_and_the_mission_goes_back_to_the_item(self):
        rig = Rig()
        at_item = Scene(marker_id=22)
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        far = picture_with_sign(0.52, 0.15)            # sign 20, the container, far ahead
        carried = with_patch(far, PHOTOS[1], *middle)  # the same view with the item still in
        rig.items = [cup(0.5, 0.8)]
        rig.look(at_item.empty, 0)
        rig.hold(at_item.empty, 1.0)
        rig.hold(at_item.loaded, 3.5)
        on_the_way = rig.hold(carried, 2.0)
        self.assertTrue(all(held(d) for d in on_the_way))
        self.assertTrue(all(d.reason.endswith("[container]") for d in on_the_way))
        self.assertIn("F", [d.command for d in on_the_way])
        rig.items = []
        emptied = rig.hold(far, 1.5)
        cleared = next(i for i, d in enumerate(emptied) if held(d) is None)
        self.assertGreaterEqual(cleared, 9, "cleared after %.1f s of an empty scooper" % ((cleared + 1) * 0.1))
        self.assertEqual(emptied[cleared].reason, "the scooper is empty again: looking for the item [item]")
        self.assertEqual([held(d) for d in emptied[cleared:]], [None] * len(emptied[cleared:]))
        self.assertTrue(emptied[-1].reason.endswith("[item]"), emptied[-1].reason)

    def test_while_the_robot_stands_still_every_decision_boxes_all_the_detector_sees(self):
        rig = Rig()
        at_item = Scene(marker_id=22)
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        carried = with_patch(picture_with_sign(0.5, 0.15), PHOTOS[1], *middle)  # sign 20 ahead, centered
        rig.items = [cup(0.5, 0.8), Box("chair", 0.6, 0.05, 0.4, 0.25, 0.7)]
        rig.look(at_item.empty, 0)
        waiting = rig.hold(at_item.empty, 1.0)        # arrived at the cup, beeping until it is loaded
        rig.hold(at_item.loaded, 3.5)
        on_the_way = rig.hold(carried, 2.0)           # forward steps toward the sign, with stops between
        stopped = [d for d in waiting + on_the_way if d.command == "S"]
        self.assertGreater(len(stopped), 10)
        for decision in stopped:
            shown = {b["label"]: b["confidence"] for b in decision.observed["boxes"]}
            self.assertEqual((shown.get("cup"), shown.get("chair")), (0.8, 0.6), decision.reason)

    def test_the_detector_never_runs_on_a_tick_that_starts_runs_or_ends_a_move_toward_the_sign(self):
        # Test 1's third floor run (live-20261219-062651-472081): the detector ran on the tick that
        # stops a step, and five 0.1 s turn steps ran at least 125 ms.
        rig = Rig()
        at_item = Scene(marker_id=22)
        calls = []
        rig.mission._legs[0]._detector = lambda picture: calls.append(rig.now) or list(rig.items)
        rig.items = [cup(0.5, 0.8)]
        rig.look(at_item.empty, 0)
        rig.hold(at_item.empty, 1.0)
        rig.hold(at_item.loaded, 3.5)
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        carried = with_patch(picture_with_sign(0.2, 0.15), PHOTOS[1], *middle)  # sign 20 far to the left
        moving = stops = 0
        previous = None
        for _ in range(30):                           # turn steps and stops
            before = len(calls)
            decision = rig.look(carried)
            self.assertTrue(decision.reason.endswith("[container]"), decision.reason)
            if decision.command != "S" or previous not in (None, "S"):
                moving += decision.command != "S"
                stops += decision.command == "S"
                self.assertEqual(len(calls), before, "%s after %s" % (decision.reason, previous))
            previous = decision.command
        self.assertGreater(moving, 3)
        self.assertGreater(stops, 3)
        self.assertGreater(len(calls), 3)

    def loaded_rig(self):
        rig = Rig(avoid=True)
        at_item = Scene(marker_id=22)
        rig.items = [cup(0.5, 0.8)]
        rig.look(at_item.empty, 0)
        rig.hold(at_item.empty, 1.0)
        rig.hold(at_item.loaded, 3.5)
        return rig

    def test_an_object_in_the_path_to_the_sign_is_steered_around_then_the_robot_looks_for_the_sign(self):
        rig = self.loaded_rig()
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        ahead = with_patch(picture_with_sign(0.5, 0.15), PHOTOS[1], *middle)      # sign 20 straight ahead
        turned = with_patch(picture_with_sign(0.5, 0.15, 22), PHOTOS[1], *middle)  # sign 20 out of view
        rig.items = [Box("bottle", 0.7, 0.35, 0.55, 0.45, 0.75)]  # standing on the floor, left of the middle
        first = rig.look(ahead)
        self.assertEqual(first.command, "R")
        self.assertEqual(first.reason, "bottle in the way at 0.40 of the width: turning right: R step of 0.10 s [container]")
        self.assertIn({"label": "bottle in the way", "confidence": 0.7, "box": [0.35, 0.55, 0.45, 0.75],
                       "kind": "obstacle"}, first.observed["boxes"])
        rig.items = [Box("bottle", 0.7, 0.05, 0.55, 0.15, 0.75)]  # after the turn, off to the left
        reasons = []
        for decision in rig.hold(turned, 6.0):
            if decision.command != "S" or not decision.reason.startswith("settling"):
                if not reasons or reasons[-1] != (decision.command, decision.reason):
                    reasons.append((decision.command, decision.reason))
        self.assertEqual(reasons[:6], [
            ("F", "path clear: going past the obstacle (1 of 2): F step of 0.30 s [container]"),
            ("F", "path clear: going past the obstacle (2 of 2): F step of 0.30 s [container]"),
            ("S", "past the obstacle: looking for sign 20 [container]"),
            ("S", "sign 20 not in view (1 of 3 pictures): looking again [container]"),
            ("S", "sign 20 not in view (2 of 3 pictures): looking again [container]"),
            ("L", "sign 20 not in view: scanning: L step of 0.10 s [container]")])

    def test_an_object_in_the_way_is_boxed_once_in_red_and_not_also_in_green(self):
        # The captain's ask in floor test 6: the green bottle label covered the red one's.
        rig = self.loaded_rig()
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        ahead = with_patch(picture_with_sign(0.5, 0.15), PHOTOS[1], *middle)
        # The detector's box when the page first showed the bottle in the way (watch-20261219-floor6-part1c).
        rig.items = [Box("bottle", 0.896, 0.1545, 0.1058, 0.3731, 0.5773)]
        decision = rig.look(ahead)
        self.assertEqual(decision.reason,
                         "bottle in the way at 0.26 of the width: turning right: R step of 0.10 s [container]")
        on_the_bottle = [box for box in decision.observed["boxes"] if box["box"] == [0.1545, 0.1058, 0.3731, 0.5773]]
        self.assertEqual(on_the_bottle, [{"label": "bottle in the way", "confidence": 0.896,
                                          "box": [0.1545, 0.1058, 0.3731, 0.5773], "kind": "obstacle"}])

    def test_objects_at_the_wall_or_beside_the_path_do_not_stop_a_step_to_the_sign(self):
        rig = self.loaded_rig()
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        ahead = with_patch(picture_with_sign(0.5, 0.15), PHOTOS[1], *middle)
        rig.items = [Box("chair", 0.8, 0.58, 0.20, 0.68, 0.45),   # at the wall, above the floor line
                     Box("bottle", 0.7, 0.75, 0.55, 0.90, 0.80)]  # on the floor, right of the path
        decision = rig.look(ahead)
        self.assertEqual((decision.command, decision.reason),
                         ("F", "sign 20 centered, width 0.15: F step of 0.30 s [container]"))

    def test_a_sign_that_vanishes_behind_a_bottle_sends_the_robot_around_the_bottle(self):
        rig = self.loaded_rig()
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        seen = with_patch(picture_with_sign(0.5, 0.10), PHOTOS[1], *middle)        # sign 20 at y 0.33 to 0.40
        hidden = with_patch(picture_with_sign(0.5, 0.10, 22), PHOTOS[1], *middle)  # sign 20 not in view
        rig.items = []  # the item is in the scooper; nothing else ahead yet
        first = rig.look(seen)
        self.assertEqual(first.reason, "sign 20 centered, width 0.10: F step of 0.30 s [container]")
        # A bottle as wide as the one in floor test 6's camera-only check, far ahead (above the floor
        # line), standing where the sign was.
        rig.items = [Box("bottle", 0.86, 0.44, 0.19, 0.55, 0.47)]
        reasons = []
        for decision in rig.hold(hidden, 8.0):
            if not decision.reason.startswith("settling"):
                if not reasons or reasons[-1] != (decision.command, decision.reason):
                    reasons.append((decision.command, decision.reason))
        self.assertEqual(reasons[:8], [
            ("F", "sign 20 centered, width 0.10: F step of 0.30 s [container]"),
            ("S", "sign 20 not in view (1 of 3 pictures): looking again [container]"),
            ("S", "sign 20 not in view (2 of 3 pictures): looking again [container]"),
            ("R", "sign 20 hidden behind bottle: going around it (1 of 3), turning right: R step of 0.10 s [container]"),
            ("F", "path clear: going past the obstacle (1 of 2): F step of 0.30 s [container]"),
            ("F", "path clear: going past the obstacle (2 of 2): F step of 0.30 s [container]"),
            ("S", "past the obstacle: looking for sign 20 [container]"),
            ("S", "sign 20 not in view (1 of 3 pictures): looking again [container]")])
        # Still in the middle after turning back: the sign is still behind it, so around again.
        self.assertIn(("R", "sign 20 hidden behind bottle: going around it (2 of 3), turning right: "
                            "R step of 0.10 s [container]"), reasons)

    def test_a_bottle_standing_in_front_of_the_sign_is_in_the_way(self):
        rig = self.loaded_rig()
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        ahead = with_patch(picture_with_sign(0.5, 0.15), PHOTOS[1], *middle)  # sign 20 at y 0.33 to 0.44
        rig.items = [Box("bottle", 0.86, 0.445, 0.34, 0.555, 0.62)]  # overlaps the sign, nearer than it
        decision = rig.look(ahead)
        self.assertEqual(decision.reason,
                         "bottle in the way at 0.50 of the width: turning left: L step of 0.10 s [container]")

    def test_a_box_around_a_whole_sign_reaching_the_floor_is_its_paper_and_not_in_the_way(self):
        # Ask (Dec 19): a detector box on a sign's paper never counts as in the way. In a camera-only check
        # (watch-20261219-121704-795506) the detector boxed the paper around sign 22 as a refrigerator.
        rig = self.loaded_rig()
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        ahead = with_patch(picture_with_sign(0.5, 0.15), PHOTOS[1], *middle)  # sign 20 at y 0.33 to 0.44
        rig.items = [Box("refrigerator", 0.6, 0.30, 0.10, 0.70, 0.60)]
        decision = rig.look(ahead)
        self.assertEqual((decision.command, decision.reason),
                         ("F", "sign 20 centered, width 0.15: F step of 0.30 s [container]"))

    def test_the_scooper_boxed_as_a_sink_is_not_in_the_way(self):
        rig = self.loaded_rig()
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        ahead = with_patch(picture_with_sign(0.5, 0.15), PHOTOS[1], *middle)
        # The detector's box for the scooper in a live run (live-20261218-091919): 43% of it inside
        # the scooper box, because the box spans the whole width.
        rig.items = [Box("sink", 0.34, 0.0, 0.763, 0.997, 0.999)]
        decision = rig.look(ahead)
        self.assertEqual((decision.command, decision.reason),
                         ("F", "sign 20 centered, width 0.15: F step of 0.30 s [container]"))

    def test_the_scooper_boxed_as_a_sink_is_not_the_item_and_the_arduino_ahead_is(self):
        rig, scene = Rig(classes=["any"], name="arduino", confidence=0.25, arrive_bottom=0.7), Scene(marker_id=22)
        # Both boxes as the detector gave them in camera-only checks: the scooper in floor test 6's
        # (watch-20261219-floor6-part1c), where the robot took it for the item and "arrived" at
        # bottom 1.00, and the Arduino 10 cm ahead in floor test 5's (watch-20261219-floor5-part1e).
        rig.items = [Box("sink", 0.562, 0.0006, 0.7972, 0.9953, 0.9994),
                     Box("suitcase", 0.38, 0.328, 0.61, 0.615, 0.758)]
        first = rig.look(scene.empty, 0)
        self.assertEqual(first.reason, "arrived: arduino bottom 0.76 [item]")

    def test_a_forward_step_above_the_profiles_speed_cap_stops_the_start_not_the_run(self):
        mission = Rig().mission
        mission.use_settings({"marker_id": 20})  # forward steps at 160, the speed the floor tests used
        with self.assertRaisesRegex(ValueError, "forward_speed 160 is above the profile's speed 150"):
            mission.prepare({"rotate": 0, "speed": 150}, ".")
        mission.prepare({"rotate": 0, "speed": 160}, ".")

    def test_a_start_with_the_item_already_in_the_scooper_goes_to_the_sign_and_steers_around_objects(self):
        rig = Rig(classes=["any"], name="arduino", confidence=0.25, arrive_bottom=0.7, avoid=True)
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        # Sign 20 a little left of the middle, a metal part's photo in the scooper.
        start = with_patch(picture_with_sign(0.43, 0.15), PHOTOS[2], *middle)
        # The detector's box for the bottle in test 1's setup, from a camera-only watch just before its
        # runs (watch-20261219-test2-items): any class counts, so the item search would have taken it.
        rig.items = [Box("bottle", 0.855, 0.0797, 0.1899, 0.3511, 0.6655)]
        first = rig.look(start, 0)
        self.assertEqual((first.command, first.reason), (
            "R", "bottle in the way at 0.22 of the width: turning right: R step of 0.10 s; "
                 "the scooper held an item at the start [container]"))
        self.assertIn({"label": "bottle in the way", "confidence": 0.855, "box": [0.0797, 0.1899, 0.3511, 0.6655],
                       "kind": "obstacle"}, first.observed["boxes"])
        self.assertEqual(held(first), {"label": "arduino in scooper", "confidence": 1.0, "kind": "held",
                                       "box": list(BOX)})
        later = rig.hold(start, 2.0)
        self.assertEqual([d.reason for d in later if not d.reason.endswith("[container]")], [])
        self.assertEqual([held(d) for d in later], [held(first)] * len(later))

    def test_a_dark_first_picture_neither_starts_the_search_nor_decides_the_scooper(self):
        rig = Rig(classes=["any"], name="arduino", confidence=0.25, arrive_bottom=0.7, avoid=True)
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        start = with_patch(picture_with_sign(0.43, 0.15), PHOTOS[2], *middle)
        # Test 1's first pictures had a mean gray of 15 and 16 against about 130 for the next ones, and
        # in its second run the detector boxed an object at 0.26 even so (live-20261219-054401-288136;
        # the log keeps only the page's name for it).
        rig.items = [Box("object", 0.259, 0.1052, 0.1518, 0.3405, 0.5407)]
        first = rig.look(darkened(start, 0.12), 0)
        self.assertEqual((first.command, first.reason, held(first)),
                         ("S", "picture too dark to see the scooper: waiting [item]", None))
        rig.items = [Box("bottle", 0.855, 0.0797, 0.1899, 0.3511, 0.6655)]
        second = rig.look(start)
        self.assertTrue(second.reason.endswith("the scooper held an item at the start [container]"), second.reason)
        self.assertEqual(held(second)["label"], "arduino in scooper")

    def test_after_a_start_with_the_item_in_the_scooper_taking_it_out_on_the_way_clears_its_box(self):
        rig = Rig()
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        far = picture_with_sign(0.52, 0.15)            # sign 20, the container, far ahead
        carried = with_patch(far, PHOTOS[2], *middle)  # the same view with a metal part in the scooper
        on_the_way = rig.hold(carried, 2.0)
        self.assertTrue(all(held(d) for d in on_the_way))
        self.assertIn("F", [d.command for d in on_the_way])
        emptied = rig.hold(far, 1.5)
        cleared = next((i for i, d in enumerate(emptied) if held(d) is None), None)
        self.assertIsNotNone(cleared, "the box stayed through 1.5 s of an empty scooper")
        self.assertGreaterEqual(cleared, 9, "cleared after %.1f s of an empty scooper" % ((cleared + 1) * 0.1))
        self.assertEqual(emptied[cleared].reason, "the scooper is empty again: looking for the item [item]")
        self.assertEqual([held(d) for d in emptied[cleared:]], [None] * len(emptied[cleared:]))
        self.assertTrue(emptied[-1].reason.endswith("[item]"), emptied[-1].reason)

    def test_an_arm_while_the_item_is_carried_keeps_it_and_no_other_object_becomes_the_target(self):
        rig, scene = Rig(), Scene(marker_id=22)  # sign 20 is the container, not in view
        rig.items = [cup(0.5, 0.8)]
        rig.look(scene.empty, 0)
        rig.hold(scene.empty, 1.0)
        box = held(rig.hold(scene.loaded, 3.5)[-1])
        rig.mission.reset()
        rig.items = [cup(0.5, 0.5)]  # another cup on the floor straight ahead
        again = rig.hold(scene.loaded, 1.0)
        self.assertEqual([(d.command, d.reason) for d in again[-3:]],
                         [("S", "sign 20 not in view [container]")] * 3)
        self.assertEqual([held(d) for d in again], [box] * len(again))

    def test_an_arm_after_the_item_is_taken_out_at_the_sign_starts_again_from_the_item(self):
        rig = Rig()
        at_item, at_container = Scene(marker_id=22), Scene()
        rig.items = [cup(0.5, 0.8)]
        rig.look(at_item.empty, 0)
        rig.hold(at_item.empty, 1.0)
        rig.hold(at_item.loaded, 3.5)
        rig.look(picture_with_sign(0.52, 0.15))
        rig.hold(at_container.loaded, 2.5)
        self.assertEqual(rig.hold(at_container.empty, 1.6)[-1].reason.split(":")[0], "done")
        rig.mission.reset()
        rig.items = [cup(0.5, 0.5)]
        again = rig.look(at_item.empty)
        self.assertEqual((again.command, again.reason.endswith("[item]")), ("F", True))
        self.assertIsNone(held(again))

    def test_while_carrying_the_page_names_other_objects_by_their_class_not_as_the_item(self):
        rig, scene = Rig(classes=["any"], name="arduino", confidence=0.25), Scene(marker_id=22)
        # The box the detector gave the Arduino on the floor in the camera-only check
        # (watch-20261219-floor5-part1e): a suitcase.
        rig.items = [Box("suitcase", 0.38, 0.328, 0.61, 0.615, 0.758)]
        rig.look(scene.empty, 0)
        rig.hold(scene.empty, 1.0)
        rig.hold(scene.loaded, 3.5)
        carrying = rig.hold(scene.loaded, 1.0)[-1]  # the detector still sees a suitcase ahead
        self.assertTrue(carrying.reason.endswith("[container]"), carrying.reason)
        objects = sorted(b["label"] for b in carrying.observed["boxes"] if not b["label"].startswith("sign"))
        self.assertEqual(objects, ["arduino in scooper", "suitcase"])


if __name__ == "__main__":
    unittest.main()
