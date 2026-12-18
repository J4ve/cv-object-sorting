"""Intent (the task's goal): the planned scenario, "pick one item, approach it, beep when close,
then go to the container", with the captain's later ask that at the container it beeps until the
item is out of the scooper. The mission steps up to the item, beeps until the scooper shows it
loaded, then steps to the container sign and beeps until the scooper shows it unloaded.
Pictures are real sample photos (see test_scooper_beep); the item detector is a stand-in that
reports the boxes a test sets, since no committed photo holds a cup."""
import unittest

from test_goto_sign import picture_with_sign
from test_scooper_beep import Scene

from src.robot.camera import Frame
from src.robot.goto_item import Box
from src.robot.goto_sign import ArucoSigns
from src.robot.mission import GoToItemSteps, Mission, check_settings


class Rig:
    def __init__(self):
        self.now = 100.0
        self.items = []
        clock = lambda: self.now  # noqa: E731
        item = GoToItemSteps(detector=lambda picture: list(self.items), rotate=0, clock=clock)
        self.mission = Mission(item=item, settings=check_settings({"marker_id": 20}), clock=clock)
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
        loaded = rig.hold(at_item.loaded, 1.5)         # the item goes in and the hand is away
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

    def test_an_arm_starts_the_mission_again_from_the_item(self):
        rig, scene = Rig(), Scene()
        rig.items = [cup(0.5, 0.8)]
        rig.look(scene.empty, 0)
        rig.hold(scene.empty, 1.0)
        rig.hold(scene.loaded, 1.5)
        rig.mission.reset()
        rig.items = [cup(0.5, 0.5)]
        again = rig.look(scene.loaded)
        self.assertEqual((again.command, again.reason.endswith("[item]")), ("F", True))


if __name__ == "__main__":
    unittest.main()
