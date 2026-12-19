"""Mission policy: go to an item, wait for it to be loaded, then take it to a container sign.

    python src/robot/run.py live --policy src.robot.mission:policy

Two legs, each in the go-to-sign policy's short steps (a move, a stop, a look):

1. The item: YOLO26n finds the largest box of a wanted class, the robot turns toward it and drives
   up until the box's bottom edge reaches `arrive_bottom`. It stops and beeps until the camera sees
   the scooper change and hold still: the item has been put in and the hand is away.
2. The container: the sign carrying ArUco marker `marker_id`. At the sign it stops and beeps until
   the scooper changes again: the item has been taken out.

From loading until unloading, every decision's boxes also hold the item in the scooper, with
"kind": "held", which the page draws in a color of its own. It is where the scooper changed when
the item went in, measured once: the scooper rides with the camera, so a carried item stays put.
If on the way to the sign the scooper looks empty again for a second, the item is gone: the box
clears and the mission starts again from the item.

Every decision also carries the boxes of everything the item detector saw in a recent picture
(the scene), so the page shows them while the robot settles, waits or seeks the sign. While the
item is carried they keep the detector's own class names: no other object is the item then.

While the scooper is loaded, no other object becomes the target. An arm (watch arms again after
each camera pause) keeps the carry and only starts the way to the sign again; once the item is out
at the sign, or the scooper looks empty on the way, the mission starts again from the item.

A start whose first picture shows the scooper already holding something (see LOADED_EDGES) skips the
item: the mission goes straight to the sign, and objects in the path are obstacles, never the item.

With a saved picture of the empty scooper (EMPTY_LOOK_NAME beside the profile, made by
save_empty_scooper.py), every scooper check compares against that look instead: the start, the
arrival at the item, the way to the sign, and the search for an item, where an item put in the
scooper and held still for LOAD_STILL_S counts as a start with the item in. The box for the item in
the scooper is then where the scooper differs from its empty look.

Settings: `mission.json` beside the profile takes the go-to-sign keys (shared by both legs; the
container is `marker_id`) and `classes`, `confidence`, `arrive_bottom` and `name` for the item.
`classes` ["any"] takes a box of any class as the item, and `name` is what the page calls it: an
item the detector has no class for, such as a circuit board, is then shown by its own name.
`find_item` false skips the item leg: with the scooper empty the robot holds still and waits for an
item to be put in (which needs the saved empty look), then goes to the sign.

While the robot stands still, every decision also boxes the signs in view, so the page shows which
sign the camera reads at any time.
"""
import json
import time
from pathlib import Path

import numpy

from src.robot.controller import Decision
from src.robot.goto_item import TIE_RATIO, WEIGHTS, YoloDetector, turn_upright
from src.robot.goto_sign import ArucoSigns, GoToSign, check_settings as check_sign_settings, check_speeds, \
    of_the_robot
from src.robot.scooper import ScooperWatch

SETTINGS_NAME = "mission.json"
ITEM_DEFAULTS = {"classes": ["cup", "bottle", "sports ball"], "confidence": 0.5,
                 "arrive_bottom": 0.75,  # the go-to-item policy's stop line; not yet tuned on a drive
                 "name": None, "find_item": True}
ANY = ["any"]
# The item search with any class may not drive at people or bags. In the floor runs of Dec 19
# (live-20261219-131642-663514) the detector boxed people, a backpack and a handbag in the room;
# feet are no class of its own and show as a person or not at all. A suitcase stays an item: the
# detector named the Arduino on the floor a suitcase (watch-20261219-floor5-part1e).
NOT_TARGETS = ("person", "backpack", "handbag")
LOAD_WORDS = {"waiting": "beeping until an item is in the scooper", "done": "an item is in the scooper"}
# Floor test 5's camera-only check (watch-20261219-floor5-part1b): a hand reaching in slowly at the
# scooper's end held still enough for 1 s and was taken for the item, 2 s before the item went in,
# and the robot would have driven off with the hand still there. Loading waits for 3 s of stillness.
LOAD_STILL_S = 3.0
# The camera-only check of floor test 5: the captain took the item back out before any sign, and
# its box stayed, because only the sign's own check could end the carry. On the way, a scooper this
# close to its empty look (share of its pixels still changed) for this long has lost the item.
EMPTY_SHARE = 0.05
EMPTY_S = 1.0
# Test 1's floor runs of Dec 19 (live-20261219-053540-654239, live-20261219-054401-288136) began with
# the Arduino already in the scooper, and the item search took a storage bin, then a bottle, for the
# item. A start whose first picture of the scooper shows something in it skips the search and goes to
# the sign. The measure is the share of edge pixels in the scooper strip: 0.006 to 0.010 on the plain
# empty scooper in floor tests 5 and 6, and 0.04 to 0.08 with the Arduino in it.
LOADED_EDGES = 0.03
# A carry that started that way learned no empty look at loading: on the way, a strip this plain for
# EMPTY_S has lost the item.
EMPTY_EDGES = 0.015
# The first picture of both test 1 runs was nearly black (strip mean gray 16 and 17) while the camera
# woke: its strip read as plain as an empty scooper, and in the second run the detector still boxed an
# object at 0.26 in it, which the search turned toward. Of 3265 recorded pictures, the 33 dark ones
# have a strip mean under 30, all others over 45: a strip darker than this shows no scooper at all,
# and a start waits for a picture that does before the search may move.
DARK_MEAN = 40
# The camera-only check of Dec 19 (watch-20261219-mvp-items) learned the look at arrival with the USB
# cable already in the scooper: no empty scooper matched it afterward, so the cable's box and class
# stayed through a battery, scissors, a mouse and an ultrasonic board. Against a saved picture of the
# empty scooper, the share of changed pixels read 0.000 to 0.013 empty, and 0.19 (the battery) to 1.0
# (the mouse) with an item in. An item reads as in at the scooper watch's own share, LOADED_SHARE.
EMPTY_LOOK_NAME = "scooper_empty.png"
LOADED_SHARE = 0.14
# The detector takes about 0.14 s a picture on the laptop, longer than a 0.1 s tick, so it runs for
# the scene only while the robot stands still: on a tick that starts, runs or ends a move it would end
# a short step late. Test 1's third floor run (live-20261219-062651-472081) ran it on the tick that
# stops a step: five of its 0.1 s turn steps ran at least 125 ms, and six turned the view 0.42 to 0.49
# of its width. Scene boxes older than SCENE_KEEP_S are not shown.
SCENE_EVERY_S = 0.3
SCENE_KEEP_S = 1.0


def check_settings(given):
    """Item settings and go-to-sign settings from one dict, or ValueError."""
    if not isinstance(given, dict):
        raise ValueError("%s must hold an object" % SETTINGS_NAME)
    item = dict(ITEM_DEFAULTS)
    item.update({k: v for k, v in given.items() if k in ITEM_DEFAULTS})
    classes = item["classes"]
    if not isinstance(classes, list) or not classes or not all(isinstance(c, str) and c for c in classes):
        raise ValueError("%s classes must be a list of class names" % SETTINGS_NAME)
    if not isinstance(item["find_item"], bool):
        raise ValueError("%s find_item must be true or false" % SETTINGS_NAME)
    name = item["name"]
    if name is not None and (not isinstance(name, str) or not 0 < len(name) <= 40):
        raise ValueError("%s name must be a word or two, at most 40 characters" % SETTINGS_NAME)
    for key, low, high in (("confidence", 0.25, 1.0), ("arrive_bottom", 0.3, 1.0)):
        value = item[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError("%s %s must be a number from %s to %s" % (SETTINGS_NAME, key, low, high))
    sign = check_sign_settings({k: v for k, v in given.items() if k not in ITEM_DEFAULTS})
    return dict(sign, **item)


def scooper_edges(rgb, box):
    """Share of edge pixels in the scooper strip `box` (fractions) of an upright RGB picture, or None
    when the strip is too dark to show the scooper."""
    import cv2
    height, width = rgb.shape[:2]
    left, top, right, bottom = (round(f * s) for f, s in zip(box, (width, height, width, height)))
    # A fixed size, so the share is the same at any camera resolution.
    strip = cv2.resize(numpy.ascontiguousarray(rgb[top:bottom, left:right]), (320, 72),
                       interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(strip, cv2.COLOR_RGB2GRAY)
    if gray.mean() < DARK_MEAN:
        return None
    return float((cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 60, 150) > 0).mean())


class GoToItemSteps(GoToSign):
    """The go-to-sign steps with an item from the detector as the target."""

    def __init__(self, detector=None, settings=None, rotate=90, clock=time.monotonic):
        super().__init__(detector, settings, rotate, clock, words=LOAD_WORDS, still_s=LOAD_STILL_S)
        self.signs = None  # with a mission: a function from a picture to the boxes of the signs in it

    def _counts(self, box):
        if self._settings["classes"] != ANY:
            return box.label in self._settings["classes"]
        # Any class: in floor test 5's camera-only check (watch-20261219-floor5-part1) the detector
        # boxed the scooper itself as a bowl or a sink and a backpack at the top of the room. An item
        # on the floor in front reaches below the middle of the picture, and the scooper is no item.
        return box.bottom > 0.5 and box.label not in NOT_TARGETS and not of_the_robot(
            (box.left, box.top, box.right, box.bottom), self._settings["scooper_box"])

    def _look(self, picture):
        boxes = self._detector(picture)
        shown = [box.as_json() for box in boxes]
        # A box around a whole sign is its paper or the wall it hangs on (see GoToSign._in_the_way).
        signs = [sign["box"] for sign in self.signs(picture)] if self.signs else []
        wanted = sorted((pair for pair in zip(boxes, shown) if self._counts(pair[0])
                         and pair[0].confidence >= self._settings["confidence"]
                         and not any(pair[0].left <= left and pair[0].top <= top and right <= pair[0].right
                                     and bottom <= pair[0].bottom for left, top, right, bottom in signs)),
                        key=lambda pair: -pair[0].area)
        if not wanted:
            return shown, None, "item not in view"
        # Rounded like the other thresholds, so an exactly 10% difference is a tie on any float error.
        if len(wanted) > 1 and round(wanted[1][0].area, 6) >= round(TIE_RATIO * wanted[0][0].area, 6):
            return shown, None, "two items tie"
        if self._settings["name"]:
            wanted[0][1]["label"] = self._settings["name"]
        return shown, wanted[0][1], None

    def _closeness(self, target):
        bottom = target["box"][3]
        return bottom, "bottom", round(bottom, 6) >= self._settings["arrive_bottom"]


class Mission:
    def __init__(self, item=None, container=None, settings=None, clock=time.monotonic):
        self._legs = [item or GoToItemSteps(clock=clock), container or GoToSign(clock=clock)]
        self._settings = settings
        self._preset = None
        self._empty_look = None   # the empty scooper as an upright RGB picture, or None
        self._empty_file = None   # where it is saved, read again at each arm when it changed
        self._empty_stamp = None
        if settings:
            self._give(settings)
        self.reset()

    def _give(self, settings):
        self._settings = settings
        for leg in self._legs:
            leg._settings = settings
        item, container = self._legs
        # Obstacles are whatever the item detector boxes, by its own class names.
        container.obstacles = (lambda picture: [box.as_json() for box in item._detector(picture)]) \
            if settings["avoid"] else None
        item.signs = lambda picture: container._look(picture)[0] if container._detector is not None else []

    def use_clock(self, clock, sleep=None):
        for leg in self._legs:
            leg.use_clock(clock, sleep)

    def use_settings(self, settings):
        self._preset = check_settings(settings)

    def current_settings(self):
        return dict(self._settings) if self._settings else None

    def describe(self):
        import cv2
        from importlib import metadata
        return {"item": {"weights": Path(WEIGHTS).name, "ultralytics": metadata.version("ultralytics")},
                "container": {"detector": "ArUco DICT_4X4_50", "opencv": cv2.__version__}}

    def prepare(self, profile, folder):
        path = Path(folder) / SETTINGS_NAME
        self._give(self._preset or check_settings(
            json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}))
        check_speeds(self._settings, profile)
        item, container = self._legs
        item._rotate = container._rotate = profile["rotate"]
        if item._detector is None:
            item._detector = YoloDetector(str(WEIGHTS))
        if container._detector is None:
            container._detector = ArucoSigns()
        self._empty_file = Path(folder) / EMPTY_LOOK_NAME
        self._read_empty_look()

    def use_empty_look(self, rgb):
        """The empty scooper's look from an upright RGB picture, or None to learn it at each arrival."""
        self._empty_look = None if rgb is None else numpy.asarray(rgb)
        self._legs[0].empty_look = self._empty_look
        self._legs[1].emptied = None if rgb is None else self._emptied

    def _emptied(self, rgb, t):
        """The scooper's reading at the sign against its saved empty look: "out" once it has looked
        empty for EMPTY_S."""
        # In the camera-only check of Dec 19 (watch-20261219-mvp-arduino2) the look learned on arrival
        # at the sign held a hand and the sign moving, and a remote still in the scooper read as taken
        # out once it shifted: 0.20 to 0.25 of the scooper changed and held still for 1 s.
        if scooper_edges(rgb, self._settings["scooper_box"]) is None:
            return {"item": "in", "dark": True}
        seen = self._watch_from_empty().look(rgb, t)
        if seen["changed"] > EMPTY_SHARE:
            self._emptied_since = None
        elif self._emptied_since is None:
            self._emptied_since = t
        out = self._emptied_since is not None and t - self._emptied_since >= EMPTY_S
        return {"item": "out" if out else "in", "changed": seen["changed"]}

    def _read_empty_look(self):
        if self._empty_file is None:
            return
        stamp = self._empty_file.stat().st_mtime_ns if self._empty_file.exists() else None
        if stamp == self._empty_stamp:
            return
        self._empty_stamp = stamp
        if stamp is None:
            self.use_empty_look(None)
            return
        from PIL import Image
        with Image.open(self._empty_file) as picture:
            self.use_empty_look(picture.convert("RGB"))

    def _watch_from_empty(self, still_s=LOAD_STILL_S):
        watch = ScooperWatch(self._settings["scooper_box"], still_s=still_s)
        watch.learn(self._empty_look)
        return watch

    def reset(self):
        """Called at every arm. While an item is carried only the way to the sign starts again; the item
        leg keeps the empty scooper's look, so an item taken out on the way is still noticed."""
        self._read_empty_look()
        if getattr(self, "_held", None) is not None and not self._legs[1].finished:
            self._empty_since = None
            self._legs[1].reset()
            return
        self._start_over()

    def start_fresh(self):
        """Called by the page's Start instead of reset: the run starts over, and an item already in the
        scooper is named again from new pictures."""
        self._read_empty_look()
        self._start_over()

    def _start_over(self):
        self._leg = 0
        self._held = None
        self._empty_since = None  # the time of the first picture of an empty-looking scooper in a row
        self._check_start = True  # no picture of this start has shown the scooper yet
        self._started_loaded = False
        self._put_in_watch = None  # while looking for an item: the scooper against its saved empty look
        self._emptied_since = None # at the sign: since when the scooper has looked empty
        self._loaded_box = None    # where the scooper differed from its empty look when an item was found in it
        self._scene = []          # the item detector's boxes for the newest picture it saw
        self._scene_t = None      # that picture's time
        for leg in self._legs:
            leg.reset()

    def _lost_on_the_way(self, frame):
        """Whether the scooper has looked empty for EMPTY_S by now: like its look learned before loading,
        or, after a start with the item already in, as plain as an empty scooper."""
        item, container = self._legs
        if self._held is None or container.arrived_label is not None:
            return False
        picture = numpy.asarray(turn_upright(frame.jpeg, item._rotate))
        if self._empty_look is not None:
            if scooper_edges(picture, self._settings["scooper_box"]) is None:
                return False
            empty = self._watch_from_empty().look(picture, frame.t)["changed"] <= EMPTY_SHARE
        elif self._started_loaded:
            edges = scooper_edges(picture, self._settings["scooper_box"])
            if edges is None:
                return False
            empty = edges < EMPTY_EDGES
        else:
            empty = item.scooper_look(picture, frame.t)["changed"] <= EMPTY_SHARE
        if not empty:
            self._empty_since = None
            return False
        if self._empty_since is None:
            self._empty_since = frame.t
        return frame.t - self._empty_since >= EMPTY_S

    def _loaded_at_start(self, frame):
        """Whether the scooper holds something on the first picture of a fresh start that shows it, or
        None while the pictures are too dark to show it."""
        item = self._legs[0]
        picture = numpy.asarray(turn_upright(frame.jpeg, item._rotate))
        edges = scooper_edges(picture, self._settings["scooper_box"])
        if edges is None:
            return None
        self._check_start = False
        if self._empty_look is None:
            return edges >= LOADED_EDGES
        watch = self._watch_from_empty()
        if watch.look(picture, frame.t)["changed"] < LOADED_SHARE:
            return False
        self._loaded_box = watch.changed_box()
        return True

    def _put_in(self, frame):
        """Whether, while the robot looks for an item, one has been put in the scooper: it differs from
        the saved empty look and has held still for LOAD_STILL_S, so the hand is away."""
        if self._empty_look is None or self._leg != 0 or self._held is not None \
                or self._legs[0]._arrived_at is not None:
            return False
        picture = numpy.asarray(turn_upright(frame.jpeg, self._legs[0]._rotate))
        if scooper_edges(picture, self._settings["scooper_box"]) is None:
            return False  # a dark picture differs from any look
        if self._put_in_watch is None:
            self._put_in_watch = self._watch_from_empty()
        if self._put_in_watch.look(picture, frame.t)["item"] != "out":
            return False
        self._loaded_box = self._put_in_watch.changed_box()
        return True

    def __call__(self, frame):
        started_loaded = self._check_start and self._loaded_at_start(frame)
        if started_loaded is None:
            return Decision("S", "picture too dark to see the scooper: waiting [item]")
        put_in = not started_loaded and self._put_in(frame)
        if started_loaded or put_in:
            self._leg, self._started_loaded = 1, True
            self._held = {"label": "%s in scooper" % (self._settings["name"] or "item"), "confidence": 1.0,
                          "kind": "held", "box": self._loaded_box or list(self._settings["scooper_box"])}
        if self._leg == 0 and self._legs[0].finished:
            self._leg = 1
        if self._held and self._lost_on_the_way(frame):
            self._start_over()
            return Decision("S", "the scooper is empty again: looking for the item [item]")
        leg = self._legs[self._leg]
        moving = leg._step is not None  # this tick runs a step or ends it with a stop
        if self._leg == 0 and not self._settings["find_item"]:
            decision = Decision("S", "waiting for an item in the scooper")
        else:
            decision = leg(frame)
        done = self._leg == 1 and leg.finished
        if done:
            # The item is out: its box goes, and the page goes on boxing what the camera sees.
            self._held = None
            decision = Decision("S", "done: %s" % decision.reason, observed=decision.observed)
        if self._leg == 0 and leg.finished and self._held is None:
            self._held = {"label": "%s in scooper" % leg.arrived_label, "confidence": 1.0, "kind": "held",
                          "box": leg.scooper_change or list(self._settings["scooper_box"])}
        observed = dict(decision.observed or {})
        boxes = list(observed.get("boxes", []))
        if self._leg == 0 and "target" in observed:
            self._scene, self._scene_t = boxes, frame.t  # the item leg looked at this very picture
        elif leg.seen is not None:
            self._scene, self._scene_t, leg.seen = leg.seen, frame.t, None  # it looked for obstacles
            # An object the leg marked as in the way keeps only its red box: the page writes each label
            # at its box's corner, so a second box there would cover the red label.
            marked = [box["box"] for box in boxes if box.get("kind") == "obstacle"]
            boxes += [box for box in self._scene if box["box"] not in marked]
        else:
            if decision.command == "S" and not moving and leg._step is None and (
                    self._scene_t is None or frame.t - self._scene_t >= SCENE_EVERY_S):
                item = self._legs[0]
                picture = turn_upright(frame.jpeg, item._rotate)
                # The item leg's look names its target as the item; while carrying, or waiting for an
                # item to be put in, there is none.
                self._scene = item._look(picture)[0] if self._leg == 0 and self._settings["find_item"] else \
                    [box.as_json() for box in item._detector(picture)]
                container = self._legs[1]
                if container._detector is not None:
                    self._scene += container._look(picture)[0]
                self._scene_t = frame.t
            if self._scene_t is not None and frame.t - self._scene_t <= SCENE_KEEP_S:
                shown = {box["label"] for box in boxes if box["label"].startswith("sign ")}
                boxes += [box for box in self._scene if box["label"] not in shown]
        # The detector takes the scooper itself for a sink, a suitcase or a surfboard, and the item in it
        # for whatever it resembles (watch-20261219-mvp-items); the held box alone stands for the scooper.
        boxes = [box for box in boxes if box.get("kind") or box["label"].startswith("sign ")
                 or not of_the_robot(box["box"], self._settings["scooper_box"])]
        if self._held:
            boxes.append(self._held)
        if boxes:
            observed["boxes"] = boxes
        elif "boxes" in observed:
            del observed["boxes"]
        observed = observed or decision.observed
        if done:
            return Decision("S", decision.reason, observed=observed)
        reason = decision.reason + ("; the scooper held an item at the start" if started_loaded else
                                    "; an item was put in the scooper" if put_in else "")
        # The leg goes last, so a reason still starts with "arrived" where run.py counts arrivals.
        return Decision(decision.command, "%s [%s]" % (reason, ("item", "container")[self._leg]),
                        speed=decision.speed, observed=observed)


# What `--policy src.robot.mission:policy` loads. run.py calls its prepare() once before the loop.
policy = Mission()
