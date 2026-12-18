"""Intent (the captain's words, Dec 18: "we need 5 classes to work"; the task's goal: the robot
picks the sign that matches the item's class): once the item is in the scooper, the sorting
mission names it from the item area of the upright picture and takes it to its class's printed
sign (Boards 20, Power 21, Tools 22, Devices 23, Cables 24). An item it cannot name with enough
agreement goes to no sign. Pictures are real sample photos (see test_mission); the five-class
model is a stand-in that names the class a test sets, since the exported model's accuracy is
measured on held-out pictures (results/five_class)."""
import io
import unittest

from PIL import Image

from test_goto_sign import picture_with_sign
from test_mission import cup
from test_scooper_beep import Scene

from src.robot.camera import Frame
from src.robot.goto_sign import ArucoSigns
from src.robot.mission import GoToItemSteps, check_settings
from src.robot.sort_mission import CLASSES, SortingMission, check_settings as check_sorting

PRINTED_SIGNS = {"Boards": 20, "Power": 21, "Tools": 22, "Devices": 23, "Cables": 24}


class Namer:
    """Names each picture with the next (class, confidence) of `answers`, the last one repeating."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.sizes = []

    def probabilities(self, picture):
        self.sizes.append(picture.size)
        name, confidence = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        rest = (1 - confidence) / (len(CLASSES) - 1)
        return {c: confidence if c == name else rest for c in CLASSES}


class Rig:
    def __init__(self, answers, sorting=None):
        self.now = 100.0
        self.namer = Namer(answers)
        clock = lambda: self.now  # noqa: E731
        item = GoToItemSteps(detector=lambda picture: [cup(0.5, 0.8)], rotate=0, clock=clock)
        self.mission = SortingMission(classifier=self.namer, sorting=check_sorting(sorting or {}), item=item,
                                      settings=check_settings({"marker_id": 20}), clock=clock)
        self.mission._legs[1]._detector = ArucoSigns()
        self.mission._legs[1]._rotate = 0
        self.mission._rotate = 0
        self.seq = 0

    def look(self, jpeg, seconds=0.1):
        self.now += seconds
        self.seq += 1
        return self.mission(Frame(self.seq, self.now, jpeg, 0.0))

    def hold(self, jpeg, seconds):
        return [self.look(jpeg) for _ in range(round(seconds / 0.1))]

    def load(self):
        """Arrives at the item and has it put in the scooper; the decisions after it is loaded."""
        scene = Scene(marker_id=30)
        self.look(scene.empty, 0)
        self.hold(scene.empty, 1.0)
        return self.hold(scene.loaded, 2.0)


class Sorting(unittest.TestCase):
    def test_each_class_goes_to_its_own_printed_sign(self):
        for name in CLASSES:
            with self.subTest(name):
                rig = Rig([(name, 0.9)])
                after = rig.load()
                named = [d for d in after if d.reason.startswith("item named")]
                self.assertEqual(len(named), 1, [d.reason for d in after])
                self.assertIn("container is sign %d" % PRINTED_SIGNS[name], named[0].reason)
                toward = rig.look(picture_with_sign(0.52, 0.15, PRINTED_SIGNS[name]))
                self.assertEqual((toward.command, toward.reason.endswith("[container]")), ("F", True))
                self.assertEqual(toward.observed["item_class"], name)

    def test_another_class_sign_alone_does_not_move_the_robot(self):
        rig = Rig([("Tools", 0.9)])
        rig.load()
        decision = rig.look(picture_with_sign(0.52, 0.15, PRINTED_SIGNS["Boards"]))
        self.assertEqual(decision.command, "S")
        self.assertEqual(decision.reason, "sign 22 not in view [container]")

    def test_a_class_is_chosen_only_after_three_pictures_agree_at_the_confidence(self):
        # Low confidence, then a change of class: neither may pick a sign.
        rig = Rig([("Power", 0.5), ("Power", 0.9), ("Power", 0.9), ("Cables", 0.9), ("Cables", 0.9),
                   ("Cables", 0.9)])
        after = rig.load()
        reasons = [d.reason for d in after]
        first = next(i for i, r in enumerate(reasons) if r.startswith("naming the item"))
        self.assertTrue(all(r.startswith("naming the item") for r in reasons[first:first + 5]), reasons)
        self.assertIn("container is sign 24", reasons[first + 5])

    def test_a_picture_seen_twice_counts_once(self):
        rig = Rig([("Devices", 0.9)])
        rig.mission._legs[0].finished = True    # the item leg is over: the item is in the scooper
        loaded = Scene(marker_id=30).loaded
        same = [rig.mission(Frame(100, rig.now, loaded, 0.0)) for _ in range(4)]
        self.assertTrue(all(d.reason.startswith("naming the item") for d in same), [d.reason for d in same])
        self.assertEqual(same[-1].observed["item"]["agreeing"], 1)
        rig.look(loaded)
        self.assertIn("container is sign 23", rig.look(loaded).reason)

    def test_an_item_not_named_in_time_stays_stopped_until_the_next_arm(self):
        rig = Rig([("Boards", 0.4)], sorting={"identify_s": 2})
        after = rig.load() + rig.hold(Scene(marker_id=30).loaded, 2.0)
        self.assertTrue(after[-1].reason.startswith("item not named within 2 s"), after[-1].reason)
        rig.namer.answers = [("Boards", 0.9)]   # sure only after the time is up: still no sign
        later = rig.hold(Scene(marker_id=30).loaded, 1.0) + [rig.look(picture_with_sign(0.52, 0.15, 20))]
        self.assertTrue(all(d.command == "S" and d.reason.startswith("item not named") for d in later),
                        [d.reason for d in later])
        rig.mission.reset()
        rig.namer.answers = [("Boards", 0.9)]
        again = rig.load()
        self.assertTrue(any("container is sign 20" in d.reason for d in again), [d.reason for d in again])

    def test_the_model_sees_the_item_area_of_the_upright_picture(self):
        rig = Rig([("Tools", 0.9)])
        rig.mission._rotate = 90
        rig.mission._legs[0].finished = True
        scene = Scene(marker_id=30)
        sideways = io.BytesIO()
        with Image.open(io.BytesIO(scene.loaded)) as picture:
            picture.transpose(Image.Transpose.ROTATE_90).save(sideways, "JPEG")  # 640 x 480, as the phone sends
        rig.look(sideways.getvalue())
        # Item area [0.10, 0.55, 0.77, 1.0] of the upright 480 x 640 picture: x 48 to 370, y 352 to 640.
        self.assertEqual(rig.namer.sizes, [(322, 288)])


if __name__ == "__main__":
    unittest.main()
