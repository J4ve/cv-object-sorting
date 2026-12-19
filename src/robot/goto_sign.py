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
    "avoid": False,         # steer around objects in the path, when the policy is given an obstacle finder
}

# Obstacles: a box counts as in the path when it reaches below FLOOR_LINE (an object standing on the
# floor ahead; the wall and the signs end higher up) and overlaps PATH, the middle of the picture
# the robot drives into. Around one, the robot turns away in turn steps, at most AVOID_TURNS, then
# takes PASS_STEPS forward steps with the path clear before it looks for the sign again.
FLOOR_LINE = 0.5
PATH = (0.3, 0.7)
AVOID_TURNS = 6
PASS_STEPS = 2
# Floor run 9 of Dec 19 (live-20261219-131642-663514, 9:19 PM) turned left and right 8 times in
# 8 s near the Devices sign: each 0.1 s turn moved the sign about 0.24 of the width, past the
# other side of +-center (offsets 0.10 to 0.16 each way). Once a centering turn would go back the
# way the last one came, the target counts as centered within OVERSHOOT times center until the
# leg starts again or loses it.
OVERSHOOT = 2
# A sign can hide behind an object standing in front of it (floor test 6's camera-only check: a
# bottle in front of the Boards sign hid its marker, and the scan would have circled). When the sign
# vanishes behind an object it was just seen past, the robot goes around that object, and again if
# the object is back in the middle while it turns back, at most HIDE_ROUNDS times. One turn step
# moves the view about STEP_SHIFT of the width (floor test 1c: 0.19 to 0.20), so a sign seen before
# a step is looked for that much to either side.
HIDE_ROUNDS = 3
STEP_SHIFT = 0.2


def in_front_of(box, sign):
    """Whether a box (left, top, right, bottom) stands on the floor nearer than a sign it overlaps
    sideways: its bottom edge is lower than the sign's by more than half the sign's height. The sign's
    own paper, or something hung on the wall beside it, ends higher."""
    x0, _, x1, y1 = box
    left, top, right, bottom = sign
    return x0 < right and x1 > left and y1 > bottom + 0.5 * (bottom - top)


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
    if not isinstance(settings["avoid"], bool):
        raise ValueError("%s avoid must be true or false" % SETTINGS_NAME)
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


def of_the_robot(box, scooper):
    """Whether a box (left, top, right, bottom) is the scooper, its load or something at the camera,
    never an object on the floor ahead: half of it or more lies in the scooper, or it reaches past the
    scooper's middle. The scooper hides the floor below its top edge, so a floor object ends above
    that. The share test alone missed the scooper boxed as a sink across the whole width: 43% inside
    in a live run's log (live-20261218-091919), and 49.97% in floor test 6's camera-only check
    (watch-20261219-floor6-part1c), where the robot took it for the item."""
    x0, y0, x1, y1 = box
    left, top, right, bottom = scooper
    inside = max(0.0, min(right, x1) - max(left, x0)) * max(0.0, min(bottom, y1) - max(top, y0))
    return inside >= 0.5 * (x1 - x0) * (y1 - y0) or y1 > (top + bottom) / 2


def check_speeds(settings, profile):
    """ValueError when a step's speed is above the profile's speed, which caps every move: the
    controller would refuse the first such step as an invalid decision and fault mid-run."""
    for key in ("turn_speed", "forward_speed"):
        if settings[key] > profile["speed"]:
            raise ValueError("%s %d is above the profile's speed %d, which caps every move: raise speed in "
                             "the profile or lower %s" % (key, settings[key], profile["speed"], key))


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
        self.obstacles = None    # with "avoid": a function from a picture to the boxes of what it shows
        self.empty_look = None   # an upright picture of the empty scooper, the look an arrival compares against
        self.emptied = None      # (rgb, t) -> the scooper's reading, "out" once it is empty; replaces the
                                 # arrival's own look for the unload
        self.seen = None         # the boxes it gave for the newest picture, until the caller takes them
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
        check_speeds(self._settings, profile)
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
        self._avoid = None       # while going around an obstacle: the turn side and the steps so far
        self._scan_toward = None  # after going around: the side the sign was left on
        self._last_sign = None   # the sign's box in the newest picture that showed it, until a scan step
        self._hider = None       # the label of the object the sign hid behind, while going around it
        self._hidden_rounds = 0  # go-arounds for a hidden sign since it was last seen
        self._last_turn = None   # "L" or "R": the last turn that centered the target
        self._overshot = False   # a turn back was skipped: the wider center holds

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
        rgb = numpy.asarray(turn_upright(frame.jpeg, self._rotate))
        seen = self._scooper.look(rgb, frame.t) if self.emptied is None else self.emptied(rgb, frame.t)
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

    def _in_the_way(self, picture, target, observed):
        """The nearest box in the robot's path, marked on the page, or None."""
        if not self._settings["avoid"] or self.obstacles is None:
            return None
        self.seen = self.obstacles(picture)
        # A box around a whole sign the camera reads is the sign's paper or the wall it stands on: an
        # object in front would hide the marker. In the camera-only check of Dec 19
        # (watch-20261219-121704-795506) the detector boxed the paper around sign 22 as a refrigerator
        # reaching 0.48 down, and the printed paper reaches 0.46 of the marker's height below it, near
        # in_front_of's half.
        signs = [box["box"] for box in observed.get("boxes", []) if box["label"].startswith("sign ")]
        blocking = []
        for box in self.seen:
            x0, y0, x1, y1 = box["box"]
            if (y1 <= FLOOR_LINE or x1 <= PATH[0] or x0 >= PATH[1]
                    or of_the_robot(box["box"], self._settings["scooper_box"])
                    or any(x0 <= left and y0 <= top and right <= x1 and bottom <= y1
                           for left, top, right, bottom in signs)
                    or (target and x0 < target["box"][2] and x1 > target["box"][0]
                        and y0 < target["box"][3] and y1 > target["box"][1]
                        and not in_front_of(box["box"], target["box"]))):
                continue
            blocking.append(box)
        if not blocking:
            return None
        nearest = max(blocking, key=lambda box: box["box"][3])
        observed["boxes"] = observed["boxes"] + [dict(nearest, label="%s in the way" % nearest["label"],
                                                      kind="obstacle")]
        return nearest

    def _hiding(self, picture, observed):
        """The object the sign is hidden behind, marked on the page, or None."""
        if not self._settings["avoid"] or self.obstacles is None or self._hidden_rounds >= HIDE_ROUNDS:
            return None
        if self._last_sign is None and self._hider is None:
            return None
        self.seen = self.obstacles(picture)
        found = []
        for box in self.seen:
            x0, _, x1, _ = box["box"]
            if of_the_robot(box["box"], self._settings["scooper_box"]):
                continue
            if self._last_sign is not None:
                left, top, right, bottom = self._last_sign
                if in_front_of(box["box"], (left - STEP_SHIFT, top, right + STEP_SHIFT, bottom)):
                    found.append(box)
            elif box["label"] == self._hider and x1 > PATH[0] and x0 < PATH[1]:
                found.append(box)  # back in the middle while turning back: the sign is still behind it
        if not found:
            return None
        nearest = max(found, key=lambda box: box["box"][3])
        observed["boxes"] = observed["boxes"] + [dict(
            nearest, label="%s hiding sign %d" % (nearest["label"], self._settings["marker_id"]), kind="obstacle")]
        return nearest

    def _go_around(self, picture, target, observed):
        settings, avoid = self._settings, self._avoid
        blocking = self._in_the_way(picture, target, observed)
        if blocking:
            if avoid["turns"] >= AVOID_TURNS:
                return Decision("S", "%s still in the way after %d turns: holding" % (blocking["label"], AVOID_TURNS),
                                observed=observed)
            avoid["turns"] += 1
            avoid["passed"] = 0
            return self._start(avoid["turn"], settings["turn_speed"], settings["turn_s"],
                               "%s still in the way: turning away" % blocking["label"], observed)
        if avoid["passed"] >= PASS_STEPS:
            self._avoid = None
            self._scan_toward = "L" if avoid["turn"] == "R" else "R"
            return Decision("S", "past the obstacle: looking for sign %d" % settings["marker_id"], observed=observed)
        avoid["passed"] += 1
        return self._start("F", settings["forward_speed"], settings["forward_s"],
                           "path clear: going past the obstacle (%d of %d)" % (avoid["passed"], PASS_STEPS), observed)

    def _decide(self, frame):
        settings = self._settings
        picture = turn_upright(frame.jpeg, self._rotate)
        boxes, target, missing = self._look(picture)
        observed = {"boxes": boxes, "target": None, "offset": None}
        if self._avoid is not None:
            return self._go_around(picture, target, observed)
        if target is None:
            if missing.endswith("not in view"):
                if frame.seq != self._missed_seq:
                    self._misses, self._missed_seq = self._misses + 1, frame.seq
                if self._misses < settings["miss_pictures"]:
                    return Decision("S", "%s (%d of %d pictures): looking again"
                                    % (missing, self._misses, settings["miss_pictures"]), observed=observed)
            hider = self._hiding(picture, observed) if missing.endswith("not in view") else None
            self._last_sign = None
            self._last_turn, self._overshot = None, False
            if hider:
                self._hider = hider["label"]
                self._hidden_rounds += 1
                x0, _, x1, _ = hider["box"]
                turn = "R" if (x0 + x1) / 2 < 0.5 else "L"
                self._avoid = {"turn": turn, "turns": 1, "passed": 0}
                return self._start(turn, settings["turn_speed"], settings["turn_s"],
                                   "%s hidden behind %s: going around it (%d of %d), turning %s" % (
                                       missing.split(" not in view")[0], hider["label"], self._hidden_rounds,
                                       HIDE_ROUNDS, "right" if turn == "R" else "left"), observed)
            # Only a target out of view starts a scan: two of them is not a reason to turn away.
            scan = self._scan_toward or settings["scan"]
            if missing.endswith("not in view") and scan != "none":
                return self._start(scan, settings["turn_speed"], settings["turn_s"],
                                   missing + ": scanning", observed)
            return Decision("S", missing, observed=observed)
        self._scan_toward = None
        self._last_sign, self._hider, self._hidden_rounds = list(target["box"]), None, 0
        name, (left, _, right, _) = target["label"], target["box"]
        offset = (left + right) / 2 - 0.5
        size, measure, close = self._closeness(target)
        observed.update(target=target, offset=round(offset, 4))
        observed[measure] = round(size, 4)
        if close:
            self._arrived_at = self._clock()
            self.arrived_label = name
            self._scooper = ScooperWatch(settings["scooper_box"], still_s=self._still_s)
            if self.empty_look is not None:
                self._scooper.learn(self.empty_look)
            observed["beep"] = True
            return Decision("S", "arrived: %s %s %.2f" % (name, measure, size), observed=observed)
        band = settings["center"] * (OVERSHOOT if self._overshot else 1)
        if round(abs(offset), 6) > band:
            command = "L" if offset < 0 else "R"
            if self._last_turn not in (None, command) and round(abs(offset), 6) <= settings["center"] * OVERSHOOT:
                self._overshot = True
            else:
                self._last_turn = command
                return self._start(command, settings["turn_speed"], settings["turn_s"], "%s %s of the middle by %.2f"
                                   % (name, "left" if offset < 0 else "right", abs(offset)), observed)
        blocking = self._in_the_way(picture, target, observed)
        if blocking:
            x0, _, x1, _ = blocking["box"]
            turn = "R" if (x0 + x1) / 2 < 0.5 else "L"
            self._avoid = {"turn": turn, "turns": 1, "passed": 0}
            return self._start(turn, settings["turn_speed"], settings["turn_s"],
                               "%s in the way at %.2f of the width: turning %s" % (
                                   blocking["label"], (x0 + x1) / 2, "right" if turn == "R" else "left"), observed)
        return self._start("F", settings["forward_speed"], settings["forward_s"], "%s centered%s, %s %.2f" % (
            name, " within %.2f" % (settings["center"] * OVERSHOOT) if self._overshot else "", measure, size),
            observed)

    def _start(self, command, speed, seconds, why, observed):
        why = "%s: %s step of %.2f s" % (why, command, seconds)
        self._misses = 0
        # Timed from after the detection, just before the command goes out: timed from the start
        # of the call, a slow detection ate into the step, and one step ended at the next tick.
        self._step = (command, speed, self._clock() + seconds, why, observed)
        return Decision(command, why, speed=speed, observed=observed)


# What `--policy src.robot.goto_sign:policy` loads. run.py calls its prepare() once before the loop.
policy = GoToSign()
