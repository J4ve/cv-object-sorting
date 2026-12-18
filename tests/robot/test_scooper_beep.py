"""Intent (the captain's ask, Dec 18): "if the bot is clsoe to the container or board sign, it
should beep until the object is no longer inside the scooper". Once the go-to-sign policy
arrives, it asks for a beep until the camera shows the scooper's item gone and the hand away,
at most beep_max_s, and run.py's beeper turns those asks into /beep requests and nothing else.
Pictures are real sample photos: the item and the hand are patches cut from other real photos
and pasted where the scooper sits."""
import io
import json
import time
import unittest

import numpy
from PIL import Image

from standins import PHOTOS, CameraStandIn, RobotStandIn
from test_goto_sign import picture_with_sign, Rig

from src.robot import run
from src.robot.controller import Decision
from src.robot.goto_sign import check_settings

BOX = check_settings({})["scooper_box"]


def pixels(jpeg):
    with Image.open(io.BytesIO(jpeg)) as picture:
        return numpy.array(picture.convert("RGB"))


def jpeg_of(rgb):
    out = io.BytesIO()
    Image.fromarray(rgb).save(out, "JPEG", quality=90)
    return out.getvalue()


def patch_from(photo, width, height):
    with Image.open(io.BytesIO(photo)) as picture:
        return numpy.array(picture.convert("RGB").resize((width, height)))


def with_patch(scene_jpeg, photo, left, top, right, bottom):
    """The scene with a real photo squeezed into the given part of the picture (fractions)."""
    rgb = pixels(scene_jpeg).copy()
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = round(left * w), round(top * h), round(right * w), round(bottom * h)
    rgb[y0:y1, x0:x1] = patch_from(photo, x1 - x0, y1 - y0)
    return jpeg_of(rgb)


class Scene:
    """The arrival view: the sign 0.40 of the width wide, an item filling the scooper's middle."""

    def __init__(self, marker_id=20):
        self.empty = picture_with_sign(0.5, 0.40, marker_id)
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        self.loaded = with_patch(self.empty, PHOTOS[1], *middle)
        self.hand_at = lambda shift: with_patch(self.loaded, PHOTOS[2], 0.3 + shift, top - 0.08, 0.6 + shift, bottom)


def arrive(rig, scene):
    first = rig.look(scene.loaded)
    assert first.reason.startswith("arrived"), first.reason
    return first


def watch(rig, jpeg, seconds, every=0.1):
    """Shows the same picture for `seconds` of frames; returns the decisions."""
    seen = []
    for _ in range(round(seconds / every)):
        rig.now += every
        seen.append(rig.look(jpeg))
    return seen


class ScooperBeep(unittest.TestCase):
    def test_arriving_with_an_item_asks_for_beeps_while_it_stays(self):
        rig, scene = Rig(), Scene()
        self.assertTrue(arrive(rig, scene).observed["beep"])
        held = watch(rig, scene.loaded, 3.0)
        self.assertEqual({d.command for d in held}, {"S"})
        self.assertTrue(all(d.observed["beep"] for d in held))
        self.assertEqual(held[-1].observed["scooper"]["item"], "in")

    def test_beeping_ends_once_the_item_is_out_and_the_scooper_stays_still_for_1_s(self):
        rig, scene = Rig(), Scene()
        arrive(rig, scene)
        watch(rig, scene.loaded, 1.0)
        reaching = []
        for s in range(4):
            rig.now += 0.1
            reaching.append(rig.look(scene.hand_at(s / 10)))
        self.assertTrue(all(d.observed["beep"] for d in reaching))
        after = watch(rig, scene.empty, 1.6)
        beeps = [d.observed["beep"] for d in after]
        self.assertTrue(beeps[0])
        self.assertFalse(beeps[-1])
        quiet_from = beeps.index(False)
        self.assertGreaterEqual(quiet_from, 9)    # still for 1 s at 0.1 s a frame
        self.assertFalse(any(beeps[quiet_from:]))
        self.assertTrue(after[-1].reason.endswith("the item is out of the scooper"), after[-1].reason)

    def test_a_hand_that_leaves_the_item_behind_does_not_stop_the_beeping(self):
        rig, scene = Rig(), Scene()
        arrive(rig, scene)
        watch(rig, scene.loaded, 1.0)
        for s in range(4):
            rig.now += 0.1
            rig.look(scene.hand_at(s / 10))
        after = watch(rig, scene.loaded, 3.0)
        self.assertTrue(all(d.observed["beep"] for d in after))

    def test_beeping_stops_after_beep_max_s_with_the_item_still_in(self):
        rig, scene = Rig(), Scene()
        rig.policy._settings = dict(rig.policy._settings, beep_max_s=5)
        arrive(rig, scene)
        held = watch(rig, scene.loaded, 6.0)
        beeps = [d.observed["beep"] for d in held]
        self.assertTrue(all(beeps[:48]))          # up to 4.8 s after arriving
        self.assertFalse(any(beeps[50:]))         # from 5.1 s
        self.assertTrue(held[-1].reason.endswith("after 5 s"), held[-1].reason)


class Beeper(unittest.TestCase):
    def setUp(self):
        self.camera, self.robot = CameraStandIn(), RobotStandIn()
        self.addCleanup(self.camera.close)
        self.addCleanup(self.robot.close)

    def beeps(self):
        return self.robot.paths().count("/beep")

    def watch_with_beep(self, policy, seconds, stop_after=None):
        profile = dict(run.load_profile(None, False), camera_url=self.camera.url, dashboard_port=0,
                       robot_address="127.0.0.1", robot_port=self.robot.port)
        stream = io.StringIO()

        def typed():
            if stop_after is not None:
                time.sleep(stop_after)
                self.at_stop = (self.beeps(), self.robot.blue)
                yield "stop"
            time.sleep(seconds - (stop_after or 0))
            self.at_quit = self.robot.blue
            yield "quit"

        run.watch(profile, policy, stream, typed(), io.StringIO(), None, None, beep=True)
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    def test_watch_with_beep_beeps_once_a_second_with_the_blue_light_on_and_never_moves(self):
        lines = self.watch_with_beep(lambda frame: Decision("F", "arrived", observed={"beep": True}), 3.3)
        # GET /health only reads the status line for the run's uptime; any other request would act.
        self.assertEqual(set(self.robot.paths()) - {"/health"}, {"/beep", "/blue"})
        self.assertIn(self.beeps(), (3, 4))
        self.assertEqual({line["status"] for line in lines if line["event"] == "beep"}, {200})
        self.assertTrue(self.at_quit)                 # on while it beeps
        self.assertFalse(self.robot.blue)             # off once the run ends

    def test_no_beep_and_no_blue_light_once_the_policy_stops_asking(self):
        started = time.monotonic()

        def until_1_s(frame):
            return Decision("S", "test", observed={"beep": time.monotonic() - started < 1.0})

        lines = self.watch_with_beep(until_1_s, 3.0)
        self.assertIn(self.beeps(), (1, 2))
        self.assertFalse(self.at_quit)
        self.assertEqual([line["light"] for line in lines if line["event"] == "blue"], ["ON", "OFF"])

    def test_a_blue_light_already_on_is_on_while_it_beeps_and_off_after(self):
        self.robot.blue = True                        # someone switched it on from the drive page
        started = time.monotonic()

        def until_1_s(frame):
            return Decision("S", "test", observed={"beep": time.monotonic() - started < 1.0})

        lines = self.watch_with_beep(until_1_s, 2.5)
        self.assertEqual([line["light"] for line in lines if line["event"] == "blue"], ["ON", "OFF"])
        self.assertNotIn("blue_missed", [line["event"] for line in lines])  # the robot answered every switch
        self.assertFalse(self.robot.blue)

    def test_beeping_and_the_light_end_once_the_loop_is_stopped_even_while_the_policy_still_asks(self):
        self.watch_with_beep(lambda frame: Decision("S", "arrived", observed={"beep": True}), 3.5, stop_after=1.5)
        beeps, light = self.at_stop
        self.assertGreaterEqual(beeps, 1)
        self.assertTrue(light)
        self.assertLessEqual(self.beeps() - beeps, 1)  # at most one already on its way
        self.assertFalse(self.at_quit)

if __name__ == "__main__":
    unittest.main()
