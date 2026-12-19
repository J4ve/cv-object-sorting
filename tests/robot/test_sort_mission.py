"""Intent (the captain's words, Dec 18: "we need 5 classes to work"; the task's goal: the robot
picks the sign that matches the item's class): once the item is in the scooper, the sorting
mission names it from the item area of the upright picture and takes it to its class's printed
sign (Boards 20, Power 21, Tools 22, Devices 23, Cables 24). An item it cannot name with enough
agreement goes to no sign. Pictures are real sample photos (see test_mission); the five-class
model is a stand-in that names the class a test sets, since the exported model's accuracy is
measured on held-out pictures (results/five_class).
Bug from the camera-only check of Dec 19 (watch-20261219-mvp-items), the captain's "not resetting":
the scooper's empty look, learned at arrival, held the USB cable, so after the cable came out the
page kept "Cables in scooper" through a battery, scissors, a mouse and an ultrasonic board, and boxed
the empty scooper as a sink. The captain's pick for the label: "scissors (Tools) in scooper"."""
import io
import json
import unittest

import numpy
from PIL import Image

from test_goto_sign import picture_with_sign
from test_mission import cup, held
from standins import PHOTOS
from test_scooper_beep import BOX, Scene, with_patch

from src.robot import run
from src.robot.camera import Frame
from src.robot.goto_item import Box
from src.robot.goto_sign import ArucoSigns
from src.robot.mission import EMPTY_SHARE, GoToItemSteps, check_settings
from src.robot.scooper import ScooperWatch
from src.robot.sort_mission import CLASSES, OUTLINE_SHAPE, SortingMission, check_settings as check_sorting

PRINTED_SIGNS = {"Boards": 20, "Power": 21, "Tools": 22, "Devices": 23, "Cables": 24}


def upright(jpeg):
    with Image.open(io.BytesIO(jpeg)) as picture:
        return picture.convert("RGB")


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
    def __init__(self, answers, sorting=None, **settings):
        self.now = 100.0
        self.namer = Namer(answers)
        clock = lambda: self.now  # noqa: E731
        item = GoToItemSteps(detector=lambda picture: [cup(0.5, 0.8)], rotate=0, clock=clock)
        self.mission = SortingMission(classifier=self.namer, sorting=check_sorting(sorting or {}), item=item,
                                      settings=check_settings(dict({"marker_id": 20}, **settings)), clock=clock)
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
        return self.hold(scene.loaded, 4.0)   # loading waits for 3 s of a still scooper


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

    def test_an_item_not_named_in_time_stays_stopped_and_keeps_being_named_until_the_pictures_agree(self):
        # The captain on Dec 19, after an Arduino was never named: one "not named" must not stop the loop
        # for good.
        rig = Rig([("Boards", 0.4)], sorting={"identify_s": 2})
        after = rig.load() + rig.hold(Scene(marker_id=30).loaded, 2.0)
        self.assertEqual((after[-1].command, after[-1].reason),
                         ("S", "item not named after 2 s: still trying, Boards 0.40 [naming]"))
        rig.namer.answers = [("Boards", 0.9)]
        later = rig.hold(Scene(marker_id=30).loaded, 0.3)
        self.assertEqual([d.reason.split(":")[0] for d in later],
                         ["item not named after 2 s", "item not named after 2 s", "item named Boards (0.90)"])

    def test_an_arm_while_the_named_item_is_carried_keeps_its_class_and_sign(self):
        # The mission's later ask (test_mission): while the scooper is loaded, an arm keeps the carry.
        rig = Rig([("Tools", 0.9)])
        rig.load()
        asked = len(rig.namer.sizes)
        rig.mission.reset()
        rig.namer.answers = [("Boards", 0.9)]   # were it named again, it would go to sign 20
        toward = rig.look(picture_with_sign(0.52, 0.15, PRINTED_SIGNS["Tools"]))
        self.assertEqual((toward.command, toward.reason),
                         ("F", "sign 22 centered, width 0.15: F step of 0.30 s [container]"))
        self.assertEqual(toward.observed["item_class"], "Tools")
        self.assertEqual(len(rig.namer.sizes), asked)

    def test_the_model_sees_only_the_scooper_of_the_upright_picture(self):
        # The captain's ask, Dec 18 ("we need to fix that the arduiono isnt a tool"): on a recorded
        # watch run the area above the scooper made the model name an Arduino in the scooper Tools.
        rig = Rig([("Tools", 0.9)])
        rig.mission._rotate = 90
        rig.mission._legs[0].finished = True
        scene = Scene(marker_id=30)
        sideways = io.BytesIO()
        with Image.open(io.BytesIO(scene.loaded)) as picture:
            picture.transpose(Image.Transpose.ROTATE_90).save(sideways, "JPEG")  # 640 x 480, as the phone sends
        rig.look(sideways.getvalue())
        # Scooper [0.10, 0.845, 0.77, 0.995] of the upright 480 x 640 picture: x 48 to 370, y 541 to 637.
        self.assertEqual(rig.namer.sizes, [(322, 96)])

    def test_an_item_already_in_the_scooper_is_named_before_any_move_then_goes_to_its_own_sign(self):
        # The captain's demo, Dec 19 ("when we put an object to the scooper, it should detect what it
        # is and deliver it to the correct sign"). Replaying run 4 (live-20261219-065755-477164) with
        # the start-loaded path skipped naming and drove for the default sign 20.
        rig = Rig([("Devices", 0.9)])
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        # Sign 23 just left of the middle, a metal part's photo in the scooper.
        start = with_patch(picture_with_sign(0.43, 0.15, PRINTED_SIGNS["Devices"]), PHOTOS[2], *middle)
        decisions = [rig.look(unique(start, n)) for n in range(3)]
        self.assertEqual([d.command for d in decisions], ["S", "S", "S"])
        self.assertEqual([d.reason for d in decisions], [
            "naming the item: Devices 0.90, 1 of 3 pictures agree [naming]",
            "naming the item: Devices 0.90, 2 of 3 pictures agree [naming]",
            "item named Devices (0.90): container is sign 23 [naming]"])
        toward = rig.look(unique(start, 3))
        self.assertTrue(toward.reason.startswith("sign 23 "), toward.reason)
        self.assertEqual(toward.observed["item_class"], "Devices")

    def test_the_carried_items_box_stays_while_it_is_named_then_carries_its_class(self):
        # The mission's later ask (test_mission): from loading until unloading the item in the
        # scooper has a box of its own on the page.
        rig = Rig([("Tools", 0.9)])
        after = rig.load()
        naming = [d for d in after if d.reason.endswith("[naming]")]
        self.assertEqual(len(naming), 3, [d.reason for d in after])
        box = held(naming[0])
        self.assertEqual(box["label"], "cup in scooper, naming: Tools 0.90")
        # The item area lies on the scooper box: a box of its own there would hide one of the labels.
        self.assertEqual([len(d.observed["boxes"]) for d in naming], [1, 1, 1])
        named = dict(box, label="Tools in scooper")
        # The third agreeing picture names it, and its page already shows the class.
        self.assertEqual([held(d) for d in naming], [box, box, named])
        toward = rig.look(picture_with_sign(0.52, 0.15, PRINTED_SIGNS["Tools"]))
        self.assertEqual(held(toward), named)


def unique(jpeg, n):
    """The picture with one corner pixel set by n: a live camera never sends the same bytes for
    long, and the loop stops on a picture that stays the same (video frozen)."""
    with Image.open(io.BytesIO(jpeg)) as picture:
        picture = picture.convert("RGB")
    picture.putpixel((0, 0), (n % 256, 0, 0))
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=95)
    return out.getvalue()


class LostOnTheWay(unittest.TestCase):
    def test_an_item_lost_on_the_way_is_named_again_and_the_next_goes_to_its_own_sign(self):
        # The mission starts again from the item when the scooper looks empty on the way to the
        # sign (test_mission); the next item must go to its own class's sign, not the lost one's.
        rig = Rig([("Tools", 0.9)])
        rig.load()
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        far = picture_with_sign(0.52, 0.15, PRINTED_SIGNS["Tools"])
        on_the_way = rig.hold(with_patch(far, PHOTOS[1], *middle), 1.0)
        self.assertIn("F", [d.command for d in on_the_way])
        emptied = rig.hold(far, 1.5)
        self.assertIn("the scooper is empty again: looking for the item [item]", [d.reason for d in emptied])
        rig.namer.answers = [("Cables", 0.9)]
        named = [d.reason for d in rig.load() if d.reason.startswith("item named")]
        self.assertEqual(named, ["item named Cables (0.90): container is sign 24 [naming]"])


class InTheLoop(unittest.TestCase):
    def test_a_replay_through_the_loop_names_the_item_and_heads_for_its_sign(self):
        # The task's goal: the change is wired into the laptop loop (run.py), which hands the
        # policy its own clock and sleep. A replay sends nothing to the robot.
        rig = Rig([("Cables", 0.9)])
        scene = Scene(marker_id=30)
        sign = picture_with_sign(0.52, 0.15, PRINTED_SIGNS["Cables"])
        pictures = [scene.empty] * 11 + [scene.loaded] * 40 + [sign] * 5
        recording = [(round(i * 0.1, 1), unique(jpeg, i)) for i, jpeg in enumerate(pictures)]
        stream = io.StringIO()
        # The profile's speed cap must allow the sign steps' own speeds (forward 160 by default).
        run.replay(recording, rig.mission, stream, dict(run.load_profile(None, False), rotate=0, speed=255))
        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
        reasons = [line.get("reason", "") for line in lines]
        named = next(i for i, r in enumerate(reasons + ["item named"]) if r.startswith("item named"))
        self.assertEqual(reasons[named:named + 1], ["item named Cables (0.90): container is sign 24 [naming]"],
                         reasons)
        self.assertIn(("F", "[container]"), [(line.get("command"), line.get("reason", "")[-11:])
                                             for line in lines[named:]])


class FreshEachItem(unittest.TestCase):
    def test_with_the_empty_scooper_saved_an_item_taken_out_clears_and_the_next_item_is_named_fresh(self):
        rig = Rig([("Cables", 0.9)])
        scene = Scene(marker_id=30)  # no printed sign in view
        rig.mission.use_empty_look(upright(scene.empty))
        left, top, right, bottom = BOX
        middle = (left + (right - left) * 0.25, top + 0.01, left + (right - left) * 0.75, bottom - 0.01)
        rig.look(scene.empty, 0)  # arrives at the cup; the item is in the scooper from the next picture on
        first = rig.hold(scene.loaded, 4.0)
        self.assertIn("item named Cables (0.90): container is sign 24 [naming]", [d.reason for d in first])
        self.assertEqual(held(first[-1])["label"], "Cables in scooper")
        emptied = rig.hold(scene.empty, 1.5)
        self.assertIn("the scooper is empty again: looking for the item [item]", [d.reason for d in emptied])
        self.assertIsNone(held(emptied[-1]))
        rig.namer.answers = [("Tools", 0.95)]
        second = rig.hold(with_patch(scene.empty, PHOTOS[2], *middle), 4.0)
        self.assertIn("item named Tools (0.95): container is sign 22 [naming]", [d.reason for d in second])
        self.assertEqual(held(second[-1])["label"], "Tools in scooper")

    def test_with_the_empty_scooper_saved_the_model_reads_the_items_own_outline(self):
        # Bug from the camera-only check of Dec 19 (watch-20261219-121704-795506): an Arduino standing in
        # the scooper read Tools 0.35 to 0.46 on the fixed scooper strip and was never named.
        rig = Rig([("Boards", 0.9)])
        scene = Scene(marker_id=30)
        rig.mission.use_empty_look(upright(scene.empty))
        rig.look(scene.empty, 0)
        after = rig.hold(scene.loaded, 4.0)
        self.assertIn("item named Boards (0.90): container is sign 20 [naming]", [d.reason for d in after])
        width, height = upright(scene.loaded).size
        left, top, right, bottom = BOX
        patch_width = (right - left) * 0.5 * width  # Scene puts the item over the middle half of the scooper
        read_width, read_height = rig.namer.sizes[-1]
        self.assertLess(abs(read_width - patch_width), 0.15 * patch_width, (read_width, patch_width))
        # The strip is far wider than tall, so the crop reaches up to take in an item standing above it.
        self.assertGreaterEqual(read_height + 1, OUTLINE_SHAPE * read_width, (read_width, read_height))
        box = held(after[-1])["box"]
        self.assertLess(abs((box[2] - box[0]) * width - patch_width), 0.15 * patch_width, box)

    def test_an_item_swapped_for_another_with_no_empty_moment_between_is_named_again(self):
        # Bug from the camera-only check of Dec 19 (watch-20261219-mvp-arduino): scissors named Tools were
        # swapped for an Arduino, then for a remote, with a hand over the scooper between them and never
        # an empty moment, and each kept the label "scissors (Tools) in scooper".
        rig = Rig([("Tools", 0.95)])
        scene = Scene(marker_id=30)  # no printed sign in view
        rig.mission.use_empty_look(upright(scene.empty))
        left, top, right, bottom = BOX
        rig.look(scene.empty, 0)
        first = rig.hold(scene.loaded, 4.0)
        self.assertIn("item named Tools (0.95): container is sign 22 [naming]", [d.reason for d in first])
        rig.hold(scene.hand_at(0.0), 1.0)
        rig.namer.answers = [("Devices", 0.85)]  # the remote
        remote = with_patch(scene.empty, PHOTOS[2], left, top + 0.01, right, bottom - 0.01)
        second = rig.hold(remote, 4.0)
        reasons = [d.reason for d in second]
        self.assertIn("another item is in the scooper: named Devices (0.85), container is sign 23 [naming]", reasons)
        self.assertEqual(held(second[-1])["label"], "Devices in scooper")

    def test_the_same_item_looking_changed_is_named_again_without_a_stop_for_a_new_item(self):
        # Floor runs 9 and 12 of Dec 19 (live-20261219-131642): driving with the same item in the scooper, the
        # picture of the scooper changed by 0.15 to 0.54 against the named look and each time read as a swap,
        # stopping the robot to name the item again. A real swap read 0.77 to 0.86, and the same item read up
        # to 0.99 at the sign, so the loop now names the item again before it calls it another one.
        rig = Rig([("Tools", 0.95)])
        scene = Scene(marker_id=30)
        rig.mission.use_empty_look(upright(scene.empty))
        left, top, right, bottom = BOX
        rig.look(scene.empty, 0)
        rig.hold(scene.loaded, 4.0)
        moved = with_patch(scene.empty, PHOTOS[0], left + (right - left) * 0.1, top + 0.01, right - (right - left) * 0.1,
                           bottom - 0.01)
        reasons = [d.reason for d in rig.hold(moved, 4.0)]
        self.assertTrue(any("checked the item again: still Tools 0.95" in reason for reason in reasons), reasons)
        self.assertFalse([reason for reason in reasons if reason.endswith("[naming]")], reasons)

    def carrying_tools_toward_its_sign(self):
        """A rig carrying an item named Tools with the Tools sign far ahead, and two looks of the scooper
        that differ by more than LOADED_SHARE, as the light changes them on the way; the rig shows the first."""
        rig = Rig([("Tools", 0.95)])
        far = picture_with_sign(0.5, 0.15, 22)
        left, top, right, bottom = BOX
        width = right - left
        first = with_patch(far, PHOTOS[1], left + width * 0.25, top + 0.01, left + width * 0.75, bottom - 0.01)
        second = with_patch(far, PHOTOS[0], left + width * 0.1, top + 0.01, right - width * 0.1, bottom - 0.01)
        rig.mission.use_empty_look(upright(far))
        rig.look(far, 0)
        named = [d.reason for d in rig.hold(first, 4.0)]
        self.assertIn("item named Tools (0.95): container is sign 22 [naming]", named)
        return rig, first, second

    def test_an_item_read_two_ways_changes_its_sign_once_and_keeps_it(self):
        # The captain on Dec 19, on the re-check above: "be careful, it might go on a perpetual changing loop
        # and cannot get into the sign". An item read as Cables on one look and Tools on the other changed
        # its sign on every change of look, 8 times in 48 s, and never reached a sign.
        rig, first, second = self.carrying_tools_toward_its_sign()
        reasons = []
        for _ in range(3):
            for look, answer in ((second, ("Cables", 0.9)), (first, ("Tools", 0.9))):
                rig.namer.answers = [answer]
                reasons += [d.reason for d in rig.hold(look, 6.0)]
        changes = [r for r in reasons if r.startswith("another item is in the scooper")]
        self.assertEqual(changes, ["another item is in the scooper: named Cables (0.90), container is sign 24 [naming]"])
        after = reasons[reasons.index(changes[0]) + 1:]
        self.assertFalse([r for r in after if "checking the item again" in r], after)
        self.assertEqual(rig.look(first).observed["item_class"], "Cables")

    def test_on_the_way_another_class_changes_the_sign_only_after_five_pictures_agree(self):
        rig, first, second = self.carrying_tools_toward_its_sign()
        rig.namer.answers = [("Cables", 0.9)] * 4 + [("Tools", 0.9)]
        reasons = [d.reason for d in rig.hold(second, 6.0)]
        self.assertFalse([r for r in reasons if r.endswith("[naming]")], reasons)
        self.assertTrue(any("checked the item again: still Tools 0.90" in r for r in reasons), reasons)
        rig.namer.answers = [("Cables", 0.9)]
        reasons = [d.reason for d in rig.hold(first, 6.0)]
        change = "another item is in the scooper: named Cables (0.90), container is sign 24 [naming]"
        self.assertIn(change, reasons)
        before = reasons[:reasons.index(change)]
        self.assertEqual(len([r for r in before if "checking the item again: Cables 0.90" in r]), 4, before)

    def test_with_the_empty_scooper_saved_an_item_moved_at_the_sign_keeps_the_beeping_until_it_is_out(self):
        # Bug from the camera-only check of Dec 19 (watch-20261219-mvp-arduino2): at the Devices sign a
        # remote still in the scooper read as taken out once it shifted, and the page then drew no boxes.
        rig = Rig([("Boards", 0.9)])
        at_item, at_sign = Scene(marker_id=30), Scene()  # sign 20, close enough to have arrived
        rig.mission.use_empty_look(upright(at_item.empty))
        left, top, right, bottom = BOX
        rig.look(at_item.empty, 0)
        rig.hold(at_item.loaded, 4.0)
        arrived = rig.hold(at_sign.loaded, 2.5)
        waiting = "arrived: beeping until the item is out of the scooper [container]"
        self.assertEqual(arrived[-1].reason, waiting)
        moved = with_patch(at_sign.empty, PHOTOS[1], left + (right - left) * 0.45, top + 0.01, right, bottom - 0.01)
        self.assertEqual({d.reason for d in rig.hold(moved, 3.0)}, {waiting})
        feet = Box("person", 0.8, 0.05, 0.0, 0.45, 0.55)
        rig.mission._legs[0]._detector = lambda picture: [feet]
        out = rig.hold(at_sign.empty, 1.6)
        self.assertEqual(out[-1].reason, "done: arrived: the item is out of the scooper")
        self.assertIn("person", [box["label"] for box in out[-1].observed["boxes"]])
        self.assertIsNone(held(out[-1]))

    def test_start_on_the_page_names_the_item_in_the_scooper_again_where_arm_keeps_its_name(self):
        # Ask (Dec 19): the page's Start re-arms the loop and clears the old item's name.
        rig = Rig([("Tools", 0.95)])
        scene = Scene(marker_id=30)
        rig.mission.use_empty_look(upright(scene.empty))
        rig.look(scene.empty, 0)
        rig.hold(scene.loaded, 4.0)
        rig.namer.answers = [("Devices", 0.85)]
        rig.mission.reset()
        self.assertEqual(held(rig.hold(scene.loaded, 1.0)[-1])["label"], "Tools in scooper")
        rig.mission.start_fresh()
        again = rig.hold(scene.loaded, 1.0)
        self.assertIn("item named Devices (0.85): container is sign 23 [naming]", [d.reason for d in again])

    def test_without_the_item_search_the_robot_waits_showing_signs_until_an_item_is_put_in(self):
        # Ask (Dec 19): the MVP names the item in the scooper and goes to its class's sign; the item search
        # before loading waits until after the MVP, and the page boxes the signs in view at all times.
        rig = Rig([("Boards", 0.9)], find_item=False)
        scene = Scene(marker_id=22)  # the Tools sign in view; a cup ahead the item search would go to
        rig.mission.use_empty_look(upright(scene.empty))
        waiting = rig.hold(scene.empty, 1.0)
        self.assertEqual({(d.command, d.reason) for d in waiting}, {("S", "waiting for an item in the scooper [item]")})
        self.assertIn("sign 22", [box["label"] for box in waiting[-1].observed["boxes"]])
        loaded = rig.hold(scene.loaded, 4.0)
        self.assertIn("item named Boards (0.90): container is sign 20 [naming]", [d.reason for d in loaded])

    def test_an_item_the_detector_names_reads_with_its_name_and_class_and_the_scooper_is_no_sink(self):
        rig = Rig([("Tools", 0.95)])
        # The detector's boxes in the camera-only check: the scissors in the scooper, and the empty
        # scooper itself as a sink.
        rig.mission._legs[0]._detector = lambda picture: [
            cup(0.5, 0.8), Box("scissors", 0.93, 0.09, 0.79, 0.88, 1.0), Box("sink", 0.541, 0.0, 0.81, 1.0, 1.0)]
        after = rig.load()
        self.assertEqual(held(after[-1])["label"], "scissors (Tools) in scooper")
        shown = {box["label"] for d in after for box in (d.observed or {}).get("boxes", [])}
        self.assertEqual(shown & {"sink", "scissors"}, set())


def mean_color(picture):
    return numpy.asarray(picture.convert("RGB").resize((32, 32))).reshape(-1, 3).mean(axis=0)


class ByLook:
    """Names a picture by which of `items` (photo: (class, confidence)) its colors are closest to, so
    each item in the scooper keeps its own class whatever part of the picture is cut out for it."""

    def __init__(self, items):
        self.items = [(mean_color(upright(photo)), answer) for photo, answer in items.items()]

    def probabilities(self, picture):
        seen = mean_color(picture)
        name, confidence = min(self.items, key=lambda item: numpy.abs(item[0] - seen).sum())[1]
        rest = (1 - confidence) / (len(CLASSES) - 1)
        return {c: confidence if c == name else rest for c in CLASSES}


def scooper_part(start, end):
    """Left, top, right, bottom of the share `start` to `end` of the scooper's width."""
    left, top, right, bottom = BOX
    return left + (right - left) * start, top + 0.01, left + (right - left) * end, bottom - 0.01


LEFT, RIGHT = scooper_part(0.05, 0.40), scooper_part(0.60, 0.95)
GLASS, METAL = PHOTOS[1], PHOTOS[2]
WAITING = "arrived: beeping until the item is out of the scooper [container]"
DELIVERED = "done: arrived: the item is out of the scooper"


def on(box, part):
    """Whether a box found for an item lies on the item's part of the scooper and spans most of its
    width. Where the photo pasted there looks like the scooper behind it, its edge reads as unchanged."""
    return box[0] >= part[0] - 0.01 and box[2] <= part[2] + 0.01 and box[2] - box[0] >= 0.8 * (part[2] - part[0])


def with_items(view, *placed):
    """The view with each (photo, part) of `placed` in the scooper."""
    for photo, part in placed:
        view = with_patch(view, photo, *part)
    return view


class SeveralItems(unittest.TestCase):
    """Intent (the captain's words, Dec 18): "if 2+ items, it picks one then delivers, then of course keeps
    beeping at the sign if it arrived, wating for removal of the selected item then after removal of
    selected, gonna choose one more and repeat". With the empty scooper's look saved, items lying apart
    in the scooper are named one by one, the surest first. The items are real photos (glass and metal
    parts) pasted into the scooper; the five-class model is a stand-in naming each by its colors."""

    def setUp(self):
        self.empty = Scene(marker_id=30).empty      # no printed sign in view
        self.at_boards = Scene(marker_id=20).empty  # sign 20, close enough to have arrived
        self.both = with_items(self.at_boards, (GLASS, LEFT), (METAL, RIGHT))
        self.rest = with_items(self.at_boards, (METAL, RIGHT))

    def rig(self):
        rig = Rig([("Tools", 0.9)], scan="R")
        rig.mission._classifier = ByLook({GLASS: ("Boards", 0.9), METAL: ("Cables", 0.8)})
        rig.mission.use_empty_look(upright(self.empty))
        return rig

    def name_both(self, rig):
        return rig.hold(with_items(self.empty, (GLASS, LEFT), (METAL, RIGHT)), 0.3)

    def deliver_first(self, rig):
        """Names both, then arrives at the Boards sign with both in the scooper; the decisions there."""
        self.name_both(rig)
        return rig.hold(self.both, 1.0)

    def test_the_scooper_splits_into_one_area_per_item_lying_apart_and_touching_items_read_as_one(self):
        watch = ScooperWatch(BOX)
        watch.learn(numpy.asarray(upright(self.empty)))
        cases = [((), 0), (((GLASS, LEFT),), 1), (((GLASS, LEFT), (METAL, RIGHT)), 2),
                 (((GLASS, scooper_part(0.05, 0.50)), (METAL, scooper_part(0.50, 0.95))), 1)]
        for placed, count in cases:
            with self.subTest(items=len(placed), areas=count):
                watch.look(numpy.asarray(upright(with_items(self.empty, *placed))), 0.0)
                self.assertEqual(len(watch.item_areas(EMPTY_SHARE)), count)
        watch.look(numpy.asarray(upright(with_items(self.empty, (GLASS, LEFT), (METAL, RIGHT)))), 0.0)
        for area, part in zip(watch.item_areas(EMPTY_SHARE), (LEFT, RIGHT)):
            self.assertTrue(on(area["box"], part), (area["box"], part))

    def test_two_items_are_both_named_and_the_surest_goes_first_with_its_box_alone_held(self):
        naming = self.name_both(self.rig())
        self.assertEqual([d.reason for d in naming], [
            "naming the item: Boards 0.90, 1 of 3 pictures agree [naming]",
            "naming the item: Boards 0.90, 2 of 3 pictures agree [naming]",
            "item named Boards (0.90), 1 of 2 items in the scooper: container is sign 20 [naming]"])
        self.assertEqual({d.command for d in naming}, {"S"})
        self.assertEqual(naming[-1].observed["item"]["others"], [{"class": "Cables", "confidence": 0.8}])
        box = held(naming[-1])
        self.assertEqual(box["label"], "Boards in scooper")
        self.assertTrue(on(box["box"], LEFT), box)
        waiting = [b for b in naming[-1].observed["boxes"] if b["label"] == "next: Cables"]
        self.assertEqual(len(waiting), 1, naming[-1].observed["boxes"])
        self.assertTrue(on(waiting[0]["box"], RIGHT), waiting)

    def test_at_the_sign_the_beeping_goes_on_while_the_picked_item_stays_even_with_the_other_taken_out(self):
        rig = self.rig()
        arrived = self.deliver_first(rig)
        self.assertTrue(arrived[0].reason.startswith("arrived: sign 20 width 0.40"), arrived[0].reason)
        self.assertEqual(arrived[-1].reason, WAITING)
        other_out = rig.hold(with_items(self.at_boards, (GLASS, LEFT)), 3.0)
        self.assertEqual({(d.reason, d.observed["beep"]) for d in other_out}, {(WAITING, True)})

    def test_the_beeping_ends_once_the_picked_item_is_out_for_1_s_while_the_other_stays(self):
        rig = self.rig()
        self.deliver_first(rig)
        hand = with_items(self.at_boards, (GLASS, LEFT), (METAL, RIGHT), (PHOTOS[3], scooper_part(0.0, 0.45)))
        reaching = rig.hold(hand, 1.5)   # a hand over the picked item's place
        self.assertEqual({(d.reason, d.observed["beep"]) for d in reaching}, {(WAITING, True)})
        out = rig.hold(self.rest, 1.2)
        beeps = [d.observed.get("beep") for d in out]
        self.assertTrue(all(beeps[:9]), [d.reason for d in out])   # 1 s of its place matching the empty look
        self.assertEqual(out[-1].reason, DELIVERED)
        self.assertFalse(beeps[-1])
        self.assertIsNone(held(out[-1]))

    def test_once_the_scooper_holds_still_for_3_s_the_next_item_is_named_and_its_sign_looked_for(self):
        rig = self.rig()
        self.deliver_first(rig)
        rig.hold(self.rest, 1.2)
        # A hand moving at the scooper: the next item is not named while it moves.
        hand = Scene(marker_id=20).hand_at
        moving = [rig.look(with_items(hand(s / 40), (METAL, RIGHT))) for s in range(10)]
        self.assertEqual({d.reason.split(":")[0] for d in moving}, {"the item is out"})
        self.assertFalse(any(d.observed.get("beep") for d in moving))
        still = rig.hold(self.rest, 3.5)
        reasons = [d.reason for d in still]
        self.assertTrue(all(r.startswith("the item is out: naming the next item") for r in reasons[:29]), reasons)
        self.assertIn("item named Cables (0.80): container is sign 24 [naming]", reasons)
        self.assertEqual({d.command for d in still}, {"S"})
        # Sign 24 is not in view at the Boards sign: after three pictures that miss it, the scan turns.
        looking = rig.hold(self.rest, 0.4)
        self.assertIn("sign 24 not in view: scanning: R step of 0.10 s [container]", [d.reason for d in looking])
        self.assertEqual(looking[-1].observed["item_class"], "Cables")
        self.assertEqual(held(looking[-1])["label"], "Cables in scooper")

    def test_the_next_item_goes_to_its_own_sign_and_beeps_there_until_it_is_out(self):
        rig = self.rig()
        self.deliver_first(rig)
        rig.hold(self.rest, 5.0)
        toward = rig.hold(with_items(picture_with_sign(0.52, 0.15, PRINTED_SIGNS["Cables"]), (METAL, RIGHT)), 1.0)
        self.assertIn(("F", "sign 24 centered, width 0.15: F step of 0.30 s [container]"),
                      [(d.command, d.reason) for d in toward])
        at_cables = Scene(marker_id=24).empty
        there = rig.hold(with_items(at_cables, (METAL, RIGHT)), 1.5)
        self.assertEqual((there[-1].reason, there[-1].observed["beep"]), (WAITING, True))
        out = rig.hold(at_cables, 1.5)
        self.assertEqual(out[-1].reason, DELIVERED)
        self.assertFalse(out[-1].observed.get("beep"))

    def test_the_rest_taken_out_with_the_picked_item_ends_the_run_without_naming(self):
        rig = self.rig()
        self.deliver_first(rig)
        out = rig.hold(self.at_boards, 3.0)
        reasons = [d.reason for d in out]
        self.assertIn(DELIVERED, reasons)
        self.assertEqual(reasons[-1], "done: the scooper is empty: every item is delivered")
        self.assertFalse(any(r.startswith(("naming", "item named")) for r in reasons), reasons)
        # Done holds still until the next Start, even with an item put back in.
        again = rig.hold(self.rest, 4.0)
        self.assertEqual({(d.command, d.reason) for d in again},
                         {("S", "done: the scooper is empty: every item is delivered")})

    def test_a_replay_through_the_loop_delivers_two_items_one_after_the_other(self):
        # The loop (run.py) hands the policy its own clock; a replay sends nothing to the robot.
        rig = self.rig()
        at_cables = Scene(marker_id=24).empty
        pictures = ([self.both] * 20 + [self.rest] * 15 + [with_items(at_cables, (METAL, RIGHT))] * 50
                    + [at_cables] * 20)
        recording = [(round(i * 0.1, 1), unique(jpeg, i)) for i, jpeg in enumerate(pictures)]
        stream = io.StringIO()
        run.replay(recording, rig.mission, stream, dict(run.load_profile(None, False), rotate=0, speed=255))
        commands = [json.loads(line) for line in stream.getvalue().splitlines()]
        commands = [line for line in commands if line.get("event") == "command"]
        self.assertEqual({line["command"] for line in commands}, {"S"})
        firsts = []
        for line in commands:
            reason = line["reason"]
            if reason.startswith(("item named", "arrived: sign", "done:", "the item is out")) \
                    and (not firsts or firsts[-1] != reason):
                firsts.append(reason)
        self.assertEqual(firsts, [
            "item named Boards (0.90), 1 of 2 items in the scooper: container is sign 20 [naming]",
            "arrived: sign 20 width 0.40 [container]",
            DELIVERED,
            "the item is out: naming the next item once the scooper holds still for 3 s [container]",
            "item named Cables (0.80): container is sign 24 [naming]",
            "arrived: sign 24 width 0.40 [container]",
            DELIVERED])
        beeps = [line["reason"] for line in commands if (line.get("observed") or {}).get("beep")]
        self.assertEqual(set(beeps), {"arrived: sign 20 width 0.40 [container]",
                                      "arrived: sign 24 width 0.40 [container]", WAITING})


if __name__ == "__main__":
    unittest.main()
