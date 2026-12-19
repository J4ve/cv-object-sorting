"""Intent (the task's goal: approach a printed station sign, then stop at it): the go-to-sign
policy finds the sign's ArUco marker in a real picture, turns toward it and drives up to it in
short steps, judges only pictures taken after a step's stop (floor test, Dec 18: one 0.25 s
pivot turned about half the view, so a held turn overshoots), and holds once the sign is wide
enough. Pictures are a real sample photo with the printed signs' marker drawn onto it."""
import io
import unittest

import cv2
import numpy
from PIL import Image

from standins import PHOTOS

from src.robot.camera import Frame
from src.robot.goto_sign import GoToSign, check_settings

SETTINGS = check_settings({"marker_id": 20, "turn_speed": 105, "turn_s": 0.1, "forward_speed": 130,
                           "forward_s": 0.3, "settle_s": 0.5, "center": 0.10, "arrive_width": 0.36})


def picture_with_sign(center_x, width, marker_id=20):
    """A real photo, 480 x 640, with a marker `width` of the picture wide centered at `center_x`."""
    with Image.open(io.BytesIO(PHOTOS[0])) as photo:
        canvas = numpy.array(photo.convert("RGB").resize((480, 640)))
    side = int(width * 480)
    marker = cv2.aruco.generateImageMarker(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50),
                                           marker_id, side, borderBits=1)
    quiet = side // 6  # the white border a printed sign has around its marker
    sign = numpy.full((side + 2 * quiet, side + 2 * quiet), 255, numpy.uint8)
    sign[quiet:quiet + side, quiet:quiet + side] = marker
    left, top = int(center_x * 480) - side // 2 - quiet, 200
    canvas[top:top + sign.shape[0], left:left + sign.shape[1]] = sign[:, :, None]
    out = io.BytesIO()
    Image.fromarray(canvas).save(out, "JPEG", quality=90)
    return out.getvalue()


class Rig:
    def __init__(self):
        self.now = 100.0
        self.waits = []                       # what the policy waited out before stopping a move
        self.policy = GoToSign(settings=SETTINGS, rotate=0, clock=lambda: self.now, sleep=self.waits.append)
        self.policy.prepare({"rotate": 0, "tick_ms": 100, "speed": 160}, folder=".")
        self.policy._settings = SETTINGS
        self.seq = 0

    def look(self, jpeg, arrived_at=None):
        self.seq += 1
        return self.policy(Frame(self.seq, self.now if arrived_at is None else arrived_at, jpeg, 0.0))


class Start(unittest.TestCase):
    def test_a_step_speed_above_the_profiles_speed_cap_stops_the_start(self):
        # Reported bug: the installed profile capped speed at 150, so the first 160 forward step
        # faulted mid-run as an invalid decision.
        policy = GoToSign(rotate=0)
        policy.use_settings({"marker_id": 20})
        with self.assertRaisesRegex(ValueError, "forward_speed 160 is above the profile's speed 150"):
            policy.prepare({"rotate": 0, "tick_ms": 100, "speed": 150}, folder=".")


class Steps(unittest.TestCase):
    def test_a_sign_left_of_the_middle_gives_one_short_left_step_then_a_stop(self):
        rig = Rig()
        jpeg = picture_with_sign(0.25, 0.15)
        first = rig.look(jpeg)
        self.assertEqual((first.command, first.speed), ("L", 105))
        self.assertAlmostEqual(first.observed["offset"], -0.25, delta=0.02)
        rig.now += 0.05
        self.assertEqual(rig.look(jpeg).command, "S")   # the next tick would come too late
        self.assertEqual(len(rig.waits), 1)
        self.assertAlmostEqual(rig.waits[0], 0.05)

    def test_a_step_ends_at_its_own_time_whether_the_ticks_come_early_or_late(self):
        # Floor test 4a: ending a 0.1 s turn at whichever tick came next ran it for one tick or
        # two, and a two-tick turn swung the sign out of view.
        rig = Rig()
        jpeg = picture_with_sign(0.52, 0.15)
        self.assertEqual(rig.look(jpeg).command, "F")    # a 0.3 s forward step
        rig.now += 0.08                                  # an early tick: 0.22 s left, more than a tick
        self.assertEqual(rig.look(jpeg).command, "F")
        rig.now += 0.11                                  # 0.11 s left: the next tick may come late
        self.assertEqual(rig.look(jpeg).command, "F")
        rig.now += 0.03                                  # 0.08 s left: wait it out, then stop
        self.assertEqual(rig.look(jpeg).command, "S")
        self.assertEqual(len(rig.waits), 1)
        self.assertAlmostEqual(rig.waits[0], 0.08)
        late = Rig()
        late.look(picture_with_sign(0.25, 0.15))         # a 0.1 s turn
        late.now += 0.13                                 # the next tick came late
        self.assertEqual(late.look(jpeg).command, "S")
        self.assertEqual(late.waits, [])

    def test_no_picture_that_arrived_before_the_settle_ended_is_judged(self):
        rig = Rig()
        jpeg = picture_with_sign(0.25, 0.15)
        rig.look(jpeg)
        rig.now += 0.11                       # the step ends: stop, settle until now + 0.5
        rig.look(jpeg)
        rig.now += 0.6                        # past the settle, but the newest picture is old
        stale = rig.look(jpeg, arrived_at=rig.now - 0.2)
        self.assertEqual(stale.command, "S")
        self.assertTrue(stale.reason.startswith("settling"), stale.reason)
        self.assertEqual(rig.look(jpeg).command, "L")   # a picture from after the settle

    def test_a_centered_sign_far_away_gives_a_forward_step_at_the_forward_speed(self):
        decision = Rig().look(picture_with_sign(0.52, 0.15))
        self.assertEqual((decision.command, decision.speed), ("F", 130))
        self.assertAlmostEqual(decision.observed["width"], 0.15, delta=0.02)

    def test_a_sign_wide_enough_stops_and_holds_until_the_next_arm(self):
        rig = Rig()
        arrived = rig.look(picture_with_sign(0.5, 0.40))
        self.assertEqual(arrived.command, "S")
        self.assertTrue(arrived.reason.startswith("arrived"), arrived.reason)
        rig.now += 1
        self.assertEqual(rig.look(picture_with_sign(0.2, 0.15)).command, "S")
        rig.policy.reset()
        self.assertEqual(rig.look(picture_with_sign(0.2, 0.15)).command, "L")

    def test_with_scan_set_a_missing_sign_gives_one_turn_step_that_way_then_a_look(self):
        # The search the next floor tests try: start turned away, step until the sign is in view.
        rig = Rig()
        rig.policy._settings = dict(SETTINGS, scan="L")
        no_sign = picture_with_sign(0.5, 0.15, marker_id=22)
        for _ in range(2):                    # three new pictures must miss it, not one
            self.assertEqual(rig.look(no_sign).command, "S")
            rig.now += 0.1
        first = rig.look(no_sign)
        self.assertEqual((first.command, first.speed), ("L", 105))
        self.assertTrue(first.reason.startswith("sign 20 not in view: scanning"), first.reason)
        rig.now += 0.11
        self.assertEqual(rig.look(no_sign).command, "S")
        rig.now += 0.6
        self.assertEqual(rig.look(picture_with_sign(0.52, 0.15)).command, "F")

    def test_a_sign_missed_in_one_blurred_picture_is_still_approached_and_not_scanned_away_from(self):
        # Floor test 3a: the one picture judged after a stop was blurred by the robot still
        # rocking, so the scan turned away from a sign the next pictures held.
        rig = Rig()
        rig.policy._settings = dict(SETTINGS, scan="L")
        sharp = picture_with_sign(0.52, 0.11)
        canvas = cv2.imdecode(numpy.frombuffer(sharp, numpy.uint8), cv2.IMREAD_COLOR)
        blurred = cv2.imencode(".jpg", cv2.GaussianBlur(canvas, (0, 0), 6))[1].tobytes()
        missed = rig.look(blurred)
        self.assertEqual(missed.command, "S")
        self.assertEqual(missed.reason, "sign 20 not in view (1 of 3 pictures): looking again")
        rig.now += 0.1
        again = rig.policy(Frame(rig.seq, rig.now - 0.1, blurred, 0.0))  # the same picture, next tick
        self.assertEqual(again.reason, "sign 20 not in view (1 of 3 pictures): looking again")
        rig.now += 0.1
        self.assertEqual(rig.look(sharp).command, "F")

    def test_another_sign_alone_does_not_move_the_robot(self):
        decision = Rig().look(picture_with_sign(0.25, 0.15, marker_id=22))
        self.assertEqual(decision.command, "S")
        self.assertEqual(decision.observed["boxes"][0]["label"], "sign 22")


if __name__ == "__main__":
    unittest.main()
