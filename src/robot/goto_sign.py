"""Go-to-sign policy: turn toward one printed station sign and drive up to it, in short steps.

    python src/robot/run.py live --policy src.robot.goto_sign:policy

A station sign carries an ArUco marker (4x4, dictionary DICT_4X4_50). Each frame is turned by
the profile's `rotate` and searched for the marker named by `marker_id`. The policy moves in
steps: one short move, a stop, then a look at a picture taken after the robot came to rest.
Once it arrives it holds still and asks for a beep about once a second (`observed["beep"]`, which
run.py's beeper sends) until the camera shows the item is out of the scooper, or `beep_max_s`
has passed.

On HarveyRobot one 0.25 s pivot at speed 105 turned the camera's view by about half its width
(floor test, Dec 18), and the camera's picture arrives late. A turn held until the target looks centered would overshoot by the time
the picture caught up, so each move is short and is judged only from a picture taken after it.
"""
import json
import time
from pathlib import Path

import numpy

from src.robot.controller import Decision
from src.robot.goto_item import turn_upright
from src.robot.scooper import ScooperWatch

SETTINGS_NAME = "goto_sign.json"
# Measured on the floor (Dec 18, pulses-20261218-223129-floor-1c): a 0.1 s pivot at 105 moved the
# sign 0.19 to 0.20 of the picture's width, a 0.15 s one 0.42 to 0.44, and 0.3 s forward at 160
# made a sign about 1.5 m away 8% wider (at 130, 4%). The firmware's 0.15 s full-power start does
# most of a short move, so a step's size is not proportional to its time.
DEFAULT_SETTINGS = {
    "marker_id": 20,        # the sign to drive to; the printed signs carry 20 to 24
    "turn_speed": 105,
    "turn_s": 0.1,          # one turn step: about 0.2 of the width, so it lands inside +-center
    "forward_speed": 160,
    "forward_s": 0.3,       # one forward step
    "settle_s": 0.5,        # after a stop, pictures that arrived sooner are not judged
    "center": 0.10,         # sign center farther than this from the middle (of the width) turns
    "arrive_width": 0.36,   # sign at least this wide (of the picture's width): arrived
    "scan": "none",         # with the sign out of view: "none" waits, "L" or "R" turns a step that way
    # Floor test 3a (live-20261218-234738-648690): the one picture judged after a stop was blurred by
    # the robot still rocking, missed a sign that the pictures before and after it held, and the
    # scan turned away from it for a full circle. A sign is out of view only once this many new
    # pictures in a row miss it.
    "miss_pictures": 3,
    "beep_max_s": 60,       # after arriving, beep at most this long; 0 beeps until the item is out
    "scooper_box": [0.10, 0.845, 0.77, 0.995],  # where the scooper sits: left, top, right, bottom
}


def check_settings(given):
    settings = dict(DEFAULT_SETTINGS)
    if not isinstance(given, dict) or set(given) - set(settings):
        raise ValueError("%s may only set %s" % (SETTINGS_NAME, ", ".join(settings)))
    settings.update(given)
    for key, low, high in (("marker_id", 0, 49), ("turn_speed", 1, 255), ("forward_speed", 1, 255),
                           ("miss_pictures", 1, 10)):
        if type(settings[key]) is not int or not low <= settings[key] <= high:
            raise ValueError("%s %s must be a whole number from %d to %d" % (SETTINGS_NAME, key, low, high))
    # Each step stays under the firmware's 600 ms watchdog only because the loop resends it every
    # tick; the cap keeps one mistaken step short.
    for key, low, high in (("turn_s", 0.05, 0.5), ("forward_s", 0.05, 0.5), ("settle_s", 0.1, 3.0),
                           ("center", 0.01, 0.45), ("arrive_width", 0.05, 1.0)):
        value = settings[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError("%s %s must be a number from %s to %s" % (SETTINGS_NAME, key, low, high))
    if settings["scan"] not in ("none", "L", "R"):
        raise ValueError("%s scan must be none, L or R" % SETTINGS_NAME)
    limit = settings["beep_max_s"]
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 0 <= limit <= 600:
        raise ValueError("%s beep_max_s must be a number from 0 to 600" % SETTINGS_NAME)
    box = settings["scooper_box"]
    if not (isinstance(box, list) and len(box) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 for v in box)
            and box[0] < box[2] and box[1] < box[3]):
        raise ValueError("%s scooper_box must be [left, top, right, bottom], fractions from 0 to 1"
                         % SETTINGS_NAME)
    return settings


def load_settings(folder):
    path = Path(folder) / SETTINGS_NAME
    return check_settings(json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {})


class ArucoSigns:
    """Finds 4x4 ArUco markers; returns (id, left, top, right, bottom) in fractions of the picture."""

    def __init__(self):
        import cv2
        import numpy
        self._cv2, self._np = cv2, numpy
        self._detector = cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50))

    def __call__(self, picture):
        gray = self._cv2.cvtColor(self._np.asarray(picture), self._cv2.COLOR_RGB2GRAY)
        corners, ids, _ = self._detector.detectMarkers(gray)
        height, width = gray.shape
        found = []
        for points, marker in zip(corners if ids is not None else [], ids.flatten() if ids is not None else []):
            xs, ys = points[0][:, 0], points[0][:, 1]
            found.append((int(marker), float(xs.min()) / width, float(ys.min()) / height,
                          float(xs.max()) / width, float(ys.max()) / height))
        return found


# What the unload phase says, for a leg that ends when its item leaves the scooper.
UNLOAD_WORDS = {"waiting": "beeping until the item is out of the scooper",
                "done": "the item is out of the scooper"}


class GoToSign:
    def __init__(self, detector=None, settings=None, rotate=90, clock=time.monotonic, words=UNLOAD_WORDS,
                 sleep=time.sleep, still_s=1.0):
        self._detector = detector
        self._settings = settings
        self._rotate = rotate
        self._clock = clock  # run.py replaces it with the loop's clock, which stamps each frame
        self._sleep = sleep  # and a replay, which has no real time to wait, with one that returns
        self._tick_s = 0.1   # the loop's tick, from the profile
        self._preset = None
        self._words = words
        self._still_s = still_s  # how long the changed scooper holds still before the leg ends
        self.reset()

    def use_clock(self, clock, sleep=None):
        self._clock = clock
        if sleep is not None:
            self._sleep = sleep

    def use_settings(self, settings):
        self._preset = check_settings(settings)

    def current_settings(self):
        return dict(self._settings) if self._settings else None

    def describe(self):
        import cv2
        return {"detector": "ArUco DICT_4X4_50", "opencv": cv2.__version__}

    def prepare(self, profile, folder):
        self._rotate = profile["rotate"]
        self._tick_s = profile["tick_ms"] / 1000
        self._settings = self._preset or load_settings(folder)
        if self._detector is None:
            self._detector = ArucoSigns()

    def reset(self):
        """Called at every arm: the robot may have been moved, so the step in progress is dropped."""
        self._step = None       # (command, speed, until, why, observed) while a move runs
        self._settled_at = None  # pictures that arrived before this time are not judged
        self._arrived_at = None  # the loop's time of arrival; the robot then holds until the next arm
        self._scooper = None
        self._misses = 0         # new pictures in a row, since the last move, that missed the target
        self._missed_seq = None  # the last of them: the loop can hand the same picture to two ticks
        self.finished = False    # true once the scooper changed after arriving: the leg is over
        self.arrived_label = None  # the label of the box it arrived at
        self.scooper_change = None  # where the scooper changed when the leg ended

    def __call__(self, frame):
        now = self._clock()
        if self._step:
            command, speed, until, why, observed = self._step
            # Ticks come about tick_s apart, some early and some late. Ending a step at whichever
            # tick came after its end ran a 0.1 s turn for one tick or two, and a two-tick turn
            # lost the sign (floor test 4a, live-20261218-235942-266471: the scan then circled for
            # 24 s). So the last tick before the end waits out the rest and stops the move.
            if until - now > self._tick_s:
                return Decision(command, why, speed=speed, observed=observed)
            if until > now:
                self._sleep(until - now)
            self._step = None
            self._settled_at = max(now, until) + self._settings["settle_s"]
        if self._settled_at is not None and (now < self._settled_at or frame.t < self._settled_at):
            return Decision("S", "settling: waiting for a picture taken after the stop")
        if self._arrived_at is not None:
            return self._unload(frame, now)
        return self._decide(frame)

    def scooper_look(self, rgb, t):
        """The scooper watch's reading of one more upright picture, against the look it learned."""
        return self._scooper.look(rgb, t)

    def _unload(self, frame, now):
        seen = self._scooper.look(numpy.asarray(turn_upright(frame.jpeg, self._rotate)), frame.t)
        limit = self._settings["beep_max_s"]
        if seen["item"] == "out":
            if not self.finished:
                self.scooper_change = self._scooper.changed_box()
            self.finished = True
            why, beep = "arrived: %s" % self._words["done"], False
        elif limit and now - self._arrived_at >= limit:
            why, beep = "arrived: stopped beeping after %g s" % limit, False
        else:
            why, beep = "arrived: %s" % self._words["waiting"], True
        return Decision("S", why, observed={"scooper": seen, "beep": beep})

    def _look(self, picture):
        """The boxes to show, the target (one of them) or None, and why there is none."""
        signs = self._detector(picture)
        boxes = [{"label": "sign %d" % marker, "confidence": 1.0,
                  "box": [round(v, 4) for v in (left, top, right, bottom)]}
                 for marker, left, top, right, bottom in signs]
        marker_id = self._settings["marker_id"]
        wanted = [box for box, sign in zip(boxes, signs) if sign[0] == marker_id]
        if len(wanted) != 1:
            return boxes, None, "sign %d not in view" % marker_id if not wanted else "sign seen twice"
        return boxes, wanted[0], None

    def _closeness(self, target):
        """How close the target looks, its name, and whether that is close enough to stop."""
        left, _, right, _ = target["box"]
        width = right - left
        # Rounded, so a value exactly on a line does not tip over on binary floating point.
        return width, "width", round(width, 6) >= self._settings["arrive_width"]

    def _decide(self, frame):
        settings = self._settings
        boxes, target, missing = self._look(turn_upright(frame.jpeg, self._rotate))
        observed = {"boxes": boxes, "target": None, "offset": None}
        if target is None:
            if missing.endswith("not in view"):
                if frame.seq != self._missed_seq:
                    self._misses, self._missed_seq = self._misses + 1, frame.seq
                if self._misses < settings["miss_pictures"]:
                    return Decision("S", "%s (%d of %d pictures): looking again"
                                    % (missing, self._misses, settings["miss_pictures"]), observed=observed)
            # Only a target out of view starts a scan: two of them is not a reason to turn away.
            if missing.endswith("not in view") and settings["scan"] != "none":
                return self._start(settings["scan"], settings["turn_speed"], settings["turn_s"],
                                   missing + ": scanning", observed)
            return Decision("S", missing, observed=observed)
        name, (left, _, right, _) = target["label"], target["box"]
        offset = (left + right) / 2 - 0.5
        size, measure, close = self._closeness(target)
        observed.update(target=target, offset=round(offset, 4))
        observed[measure] = round(size, 4)
        if close:
            self._arrived_at = self._clock()
            self.arrived_label = name
            self._scooper = ScooperWatch(settings["scooper_box"], still_s=self._still_s)
            observed["beep"] = True
            return Decision("S", "arrived: %s %s %.2f" % (name, measure, size), observed=observed)
        if round(abs(offset), 6) > settings["center"]:
            command = "L" if offset < 0 else "R"
            return self._start(command, settings["turn_speed"], settings["turn_s"],
                               "%s %s of the middle by %.2f" % (name, "left" if offset < 0 else "right", abs(offset)),
                               observed)
        return self._start("F", settings["forward_speed"], settings["forward_s"],
                           "%s centered, %s %.2f" % (name, measure, size), observed)

    def _start(self, command, speed, seconds, why, observed):
        why = "%s: %s step of %.2f s" % (why, command, seconds)
        self._misses = 0
        # Timed from after the detection, just before the command goes out: timed from the start
        # of the call, a slow detection ate into the step, and one step ended at the next tick.
        self._step = (command, speed, self._clock() + seconds, why, observed)
        return Decision(command, why, speed=speed, observed=observed)


# What `--policy src.robot.goto_sign:policy` loads. run.py calls its prepare() once before the loop.
policy = GoToSign()
