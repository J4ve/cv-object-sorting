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

Settings: `mission.json` beside the profile takes the go-to-sign keys (shared by both legs; the
container is `marker_id`) and `classes`, `confidence` and `arrive_bottom` for the item.
"""
import json
import time
from pathlib import Path

from src.robot.controller import Decision
from src.robot.goto_item import TIE_RATIO, WEIGHTS, YoloDetector
from src.robot.goto_sign import ArucoSigns, GoToSign, check_settings as check_sign_settings

SETTINGS_NAME = "mission.json"
ITEM_DEFAULTS = {"classes": ["cup", "bottle", "sports ball"], "confidence": 0.5,
                 "arrive_bottom": 0.75}  # the go-to-item policy's stop line; not yet tuned on a drive
LOAD_WORDS = {"waiting": "beeping until an item is in the scooper", "done": "an item is in the scooper"}


def check_settings(given):
    """Item settings and go-to-sign settings from one dict, or ValueError."""
    if not isinstance(given, dict):
        raise ValueError("%s must hold an object" % SETTINGS_NAME)
    item = dict(ITEM_DEFAULTS)
    item.update({k: v for k, v in given.items() if k in ITEM_DEFAULTS})
    classes = item["classes"]
    if not isinstance(classes, list) or not classes or not all(isinstance(c, str) and c for c in classes):
        raise ValueError("%s classes must be a list of class names" % SETTINGS_NAME)
    for key, low, high in (("confidence", 0.25, 1.0), ("arrive_bottom", 0.3, 1.0)):
        value = item[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError("%s %s must be a number from %s to %s" % (SETTINGS_NAME, key, low, high))
    sign = check_sign_settings({k: v for k, v in given.items() if k not in ITEM_DEFAULTS})
    return dict(sign, **item)


class GoToItemSteps(GoToSign):
    """The go-to-sign steps with an item from the detector as the target."""

    def __init__(self, detector=None, settings=None, rotate=90, clock=time.monotonic):
        super().__init__(detector, settings, rotate, clock, words=LOAD_WORDS)

    def _look(self, picture):
        boxes = self._detector(picture)
        shown = [box.as_json() for box in boxes]
        wanted = sorted((pair for pair in zip(boxes, shown) if pair[0].label in self._settings["classes"]
                         and pair[0].confidence >= self._settings["confidence"]), key=lambda pair: -pair[0].area)
        if not wanted:
            return shown, None, "item not in view"
        # Rounded like the other thresholds, so an exactly 10% difference is a tie on any float error.
        if len(wanted) > 1 and round(wanted[1][0].area, 6) >= round(TIE_RATIO * wanted[0][0].area, 6):
            return shown, None, "two items tie"
        return shown, wanted[0][1], None

    def _closeness(self, target):
        bottom = target["box"][3]
        return bottom, "bottom", round(bottom, 6) >= self._settings["arrive_bottom"]


class Mission:
    def __init__(self, item=None, container=None, settings=None, clock=time.monotonic):
        self._legs = [item or GoToItemSteps(clock=clock), container or GoToSign(clock=clock)]
        self._settings = settings
        self._preset = None
        if settings:
            self._give(settings)
        self.reset()

    def _give(self, settings):
        self._settings = settings
        for leg in self._legs:
            leg._settings = settings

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
        item, container = self._legs
        item._rotate = container._rotate = profile["rotate"]
        if item._detector is None:
            item._detector = YoloDetector(str(WEIGHTS))
        if container._detector is None:
            container._detector = ArucoSigns()

    def reset(self):
        """Called at every arm: the mission starts again from the item."""
        self._leg = 0
        self._held = None
        for leg in self._legs:
            leg.reset()

    def __call__(self, frame):
        if self._leg == 0 and self._legs[0].finished:
            self._leg = 1
        leg = self._legs[self._leg]
        decision = leg(frame)
        if self._leg == 1 and leg.finished:
            return Decision("S", "done: %s" % decision.reason, observed=decision.observed)
        if self._leg == 0 and leg.finished and self._held is None:
            self._held = {"label": "%s in scooper" % leg.arrived_label, "confidence": 1.0, "kind": "held",
                          "box": leg.scooper_change or list(self._settings["scooper_box"])}
        observed = decision.observed
        if self._held:
            observed = dict(observed or {}, boxes=list((observed or {}).get("boxes", [])) + [self._held])
        # The leg goes last, so a reason still starts with "arrived" where run.py counts arrivals.
        return Decision(decision.command, "%s [%s]" % (decision.reason, ("item", "container")[self._leg]),
                        speed=decision.speed, observed=observed)


# What `--policy src.robot.mission:policy` loads. run.py calls its prepare() once before the loop.
policy = Mission()
