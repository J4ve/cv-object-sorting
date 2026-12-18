"""Go-to-item policy: turn toward one item and drive up to it. See README.md beside this file.

    python src/robot/run.py watch --policy src.robot.goto_item:policy

Each frame is turned by the profile's `rotate`, a detector boxes what it sees, and the
largest box of a wanted class becomes the target. The rule then picks one command.
Boxes are fractions (0 to 1) of the turned picture, left and top first.
"""
import hashlib
import io
import json
import time
from importlib import metadata
from dataclasses import dataclass
from pathlib import Path

from src.robot.controller import Decision
from src.robot.dashboard import ROTATIONS

SETTINGS_NAME = "goto_item.json"
DEFAULT_SETTINGS = {"classes": ["cup", "bottle", "sports ball"], "confidence": 0.5,
                    "search": "off", "search_turn_s": 0.2, "search_pause_s": 0.3, "search_steps": 12}
SEARCH_TURN_S = (0.1, 0.5)    # allowed range of search_turn_s
SEARCH_PAUSE_S = (0.1, 1.0)   # allowed range of search_pause_s
SEARCH_STEPS = (1, 24)        # allowed range of search_steps
LOOK_FRAMES = 3               # frames with no target a search looks at after each pause; the third decides
WEIGHTS = Path(__file__).resolve().parent / "yolo26n.pt"

# The rule's numbers come from the plan, not from the robot: none is tuned on a drive yet.
CENTER_START = 0.08       # target center farther than this from the middle (of the width) starts a turn
CENTER_STOP = 0.05        # a turn in progress goes on until the center is this close or closer
STOP_BOTTOM = 0.75        # target bottom edge at or below this fraction of the height: arrived
AGREE_FRAMES = 3          # frames in a row that must give the same move before it is sent
MISSED_FRAMES = 2         # frames with no target through which a move in progress is kept
AWAY_S = 1.0              # seconds the target must be clearly away before an arrival hold is released
AWAY_BOTTOM = 0.70        # a target whose bottom edge is above this fraction of the height is clearly away
MAX_JUMP = 0.25           # a target center that moves more than this between frames is not trusted
TIE_RATIO = 0.9           # the second-largest target this close in area to the largest is a tie
DETECTOR_FLOOR = 0.25     # the detector reports boxes from here up so the page can show near misses
IMAGE_SIZE = 640


@dataclass(frozen=True)
class Box:
    label: str
    confidence: float
    left: float
    top: float
    right: float
    bottom: float

    @property
    def area(self):
        return (self.right - self.left) * (self.bottom - self.top)

    @property
    def center(self):
        return (self.left + self.right) / 2, (self.top + self.bottom) / 2

    def as_json(self):
        return {"label": self.label, "confidence": round(self.confidence, 3),
                "box": [round(v, 4) for v in (self.left, self.top, self.right, self.bottom)]}


def load_settings(folder):
    """Defaults plus the file `goto_item.json` in `folder`, when there is one."""
    path = Path(folder) / SETTINGS_NAME
    return check_settings(json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {})


def check_settings(given):
    """The defaults with `given` laid over them, or ValueError."""
    settings = dict(DEFAULT_SETTINGS)
    if not isinstance(given, dict) or set(given) - set(settings):
        raise ValueError("%s may only set %s" % (SETTINGS_NAME, ", ".join(settings)))
    settings.update(given)
    classes = settings["classes"]
    if not isinstance(classes, list) or not classes or not all(isinstance(c, str) and c for c in classes):
        raise ValueError("%s classes must be a list of class names" % SETTINGS_NAME)
    confidence = settings["confidence"]
    if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) \
            or not DETECTOR_FLOOR <= confidence <= 1:
        raise ValueError("%s confidence must be a number from %s to 1" % (SETTINGS_NAME, DETECTOR_FLOOR))
    if settings["search"] not in ("off", "L", "R"):
        raise ValueError('%s search must be "off", "L" or "R"' % SETTINGS_NAME)
    for key, (low, high) in (("search_turn_s", SEARCH_TURN_S), ("search_pause_s", SEARCH_PAUSE_S)):
        value = settings[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError("%s %s must be a number from %s to %s" % (SETTINGS_NAME, key, low, high))
    steps = settings["search_steps"]
    if isinstance(steps, bool) or not isinstance(steps, int) or not SEARCH_STEPS[0] <= steps <= SEARCH_STEPS[1]:
        raise ValueError("%s search_steps must be a whole number from %s to %s" % ((SETTINGS_NAME,) + SEARCH_STEPS))
    return settings


def turn_upright(jpeg, rotate):
    """The frame as an RGB picture turned `rotate` degrees clockwise."""
    from PIL import Image
    if rotate not in ROTATIONS:
        raise ValueError("rotate must be one of %s" % ", ".join(map(str, ROTATIONS)))
    with Image.open(io.BytesIO(jpeg)) as picture:
        picture = picture.convert("RGB")
    # Pillow's ROTATE_90 is counterclockwise, so a clockwise quarter turn is ROTATE_270.
    method = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}
    return picture.transpose(method[rotate]) if rotate else picture


class YoloDetector:
    """YOLO26n as downloaded (COCO classes) on the processor, at 640 pixels."""

    def __init__(self, weights_path):
        from ultralytics import YOLO  # a heavy import: only a live, watch or replay run with this policy pays it
        self._model = YOLO(weights_path)
        # The first prediction builds the model's buffers: pay it here, not on the first frame of a run.
        from PIL import Image
        self(Image.new("RGB", (IMAGE_SIZE, IMAGE_SIZE)))

    def __call__(self, picture):
        result = self._model.predict(picture, imgsz=IMAGE_SIZE, conf=DETECTOR_FLOOR, device="cpu",
                                     verbose=False)[0]
        width, height = picture.size
        names = self._model.names
        boxes = []
        for (x1, y1, x2, y2), score, index in zip(result.boxes.xyxy.tolist(), result.boxes.conf.tolist(),
                                                  result.boxes.cls.tolist()):
            boxes.append(Box(names[int(index)], float(score), x1 / width, y1 / height, x2 / width, y2 / height))
        return boxes


class GoToItem:
    """The policy the controller calls with a Frame. `detector` is the slot: a callable taking an
    RGB picture and returning Boxes. Without one, prepare() loads YOLO26n."""

    def __init__(self, detector=None, settings=None, rotate=90, clock=time.perf_counter):
        self._detector = detector
        self._settings = settings
        self._rotate = rotate
        self._clock = clock
        self._preset = None
        self.reset()

    def use_settings(self, settings):
        """Settings a recorded run saved: prepare() takes them instead of reading goto_item.json."""
        self._preset = check_settings(settings)

    def current_settings(self):
        return dict(self._settings) if self._settings else None

    def describe(self):
        """The model behind the decisions, for the run's log: which weights and the libraries running them."""
        weights = Path(WEIGHTS)
        found = {"weights": weights.name, "sha256": None}
        if weights.exists():
            found["sha256"] = hashlib.sha256(weights.read_bytes()).hexdigest()[:12]
        for package in ("ultralytics", "torch"):
            try:
                found[package] = metadata.version(package)
            except metadata.PackageNotFoundError:
                found[package] = None
        return found

    def prepare(self, profile, folder):
        """Reads the settings next to the profile and loads the detector before the first frame,
        so loading time can never make the first frame stale."""
        self._rotate = profile["rotate"]
        self._settings = self._preset or load_settings(folder)
        if self._detector is None:
            self._detector = YoloDetector(str(WEIGHTS))

    def reset(self):
        """Called at every arm: the robot may have been moved, so what was seen is forgotten."""
        self._streak = 0
        self._last_raw = None
        self._last_center = None
        self._arrived = False
        self._missed = 0
        self._away_since = None
        self._seen_seq = None
        self._seen = None
        self._phase = None    # None, "pause", "look", "turn" or "done": where a search is
        self._step = 0        # turns the search has made since the last arm or move toward a target
        self._since = None    # frame.t the pause or the turn began
        self._looked = 0
        self._side = None     # "L" or "R": which side of the middle the last untied target was on

    def __call__(self, frame):
        if frame.seq == self._seen_seq:
            # The loop ticks faster than the camera: the same picture is neither detected nor counted twice.
            return self._seen
        decision = self._decide(frame)
        self._seen_seq, self._seen = frame.seq, decision
        return decision

    def _decide(self, frame):
        began = self._clock()
        picture = turn_upright(frame.jpeg, self._rotate)
        asked = self._clock()
        boxes = self._detector(picture)
        detector_ms = round((self._clock() - asked) * 1000)
        wanted = sorted((b for b in boxes if b.label in self._settings["classes"]
                         and b.confidence >= self._settings["confidence"]), key=lambda b: -b.area)
        # Rounded like the other thresholds, so an exactly 10% difference is a tie on any float error.
        tie = len(wanted) > 1 and round(wanted[1].area, 6) >= round(TIE_RATIO * wanted[0].area, 6)
        target = wanted[0] if wanted else None

        if self._arrived and self._cup_away(target, tie, frame.t):
            self._arrived, self._away_since = False, None
            self._streak, self._last_raw, self._last_center, self._missed = 0, None, None, 0
        if self._arrived:
            command, why = "S", "arrived: holding until the cup is away for %.0f s or the next arm" % AWAY_S
            self._phase = None
        else:
            raw, why = self._raw_move(target, tie)
            command, why = self._agree(raw, why, target, tie)
            if target is not None and not tie:
                self._side = "L" if target.center[0] < 0.5 else "R"
            if target is not None and command in ("L", "R", "F"):
                self._step = 0
            # Only the rule's own "no target" stop searches: a tie, a jump stop, a count waiting on a seen
            # target and the ride-through all have a target or send a move.
            if target is None and command == "S" and self._settings["search"] != "off":
                command, why = self._search(frame.t)
            else:
                self._phase = None
        # offset and bottom are the two numbers the rule compares with CENTER_START, CENTER_STOP,
        # STOP_BOTTOM and AWAY_BOTTOM.
        observed = {"boxes": [b.as_json() for b in boxes],
                    "target": target.as_json() if target else None,
                    "offset": round(target.center[0] - 0.5, 4) if target else None,
                    "bottom": round(target.bottom, 4) if target else None,
                    "tie": tie, "agree": self._streak,
                    "search": {"phase": self._phase, "step": self._step,
                               "turn": self._search_turn() if self._phase == "turn" else None},
                    "detector_ms": detector_ms,
                    "total_ms": round((self._clock() - began) * 1000)}
        return Decision(command, why, observed=observed)

    def _search_turn(self):
        return self._side or self._settings["search"]

    def _search(self, t):
        """Pause, look, turn: S for search_pause_s, then LOOK_FRAMES look frames (the first LOOK_FRAMES - 1
        send S, the last sends the turn or, after search_steps turns, the hold), then search_turn_s of L or R,
        repeated search_steps times. Phases run on frame.t so a replay keeps their timing."""
        settings = self._settings
        turn, steps = self._search_turn(), settings["search_steps"]
        if self._phase is None:
            self._phase, self._since = "pause", t
        if self._phase == "pause":
            if round(t - self._since, 6) < settings["search_pause_s"]:
                return "S", "searching: pause after step %d" % self._step
            self._phase, self._looked = "look", 0
        if self._phase == "look":
            self._looked += 1
            if self._looked < LOOK_FRAMES:
                return "S", "searching: look %d of %d" % (self._looked, LOOK_FRAMES)
            if self._step >= steps:
                self._phase = "done"
            else:
                self._phase, self._since, self._step = "turn", t, self._step + 1
        elif self._phase == "turn" and round(t - self._since, 6) >= settings["search_turn_s"]:
            self._phase, self._since = "pause", t
            return "S", "searching: pause after step %d" % self._step
        if self._phase == "turn":
            return turn, "searching: turn %s, step %d of %d" % (turn, self._step, steps)
        return "S", "searched %d steps: nothing found; holding until the next arm" % self._step

    def _cup_away(self, target, tie, t):
        """True once the target has been missing, tied or clearly short of the stop line for AWAY_S."""
        away = target is None or tie or round(target.bottom, 6) < AWAY_BOTTOM
        if not away:
            self._away_since = None
            return False
        if self._away_since is None:
            self._away_since = t
        return round(t - self._away_since, 6) >= AWAY_S

    def _raw_move(self, target, tie):
        if target is None:
            return None, "no target"
        if tie:
            return None, "two targets tie"
        center_x, _ = target.center
        # A turn in progress needs only CENTER_STOP, so noise around one line cannot flip L/F/R.
        # Rounded: a center that is exactly on a line must not tip over on binary floating point.
        turning = self._last_raw in ("L", "R")
        if round(abs(center_x - 0.5), 6) > (CENTER_STOP if turning else CENTER_START):
            return ("L", "target left of the middle") if center_x < 0.5 else ("R", "target right of the middle")
        if round(target.bottom, 6) >= STOP_BOTTOM:
            return "ARRIVED", "target's bottom edge at %.2f" % target.bottom
        return "F", "target centered, bottom edge at %.2f" % target.bottom

    def _agree(self, raw, why, target, tie):
        if target is None and self._streak >= AGREE_FRAMES and self._last_raw in ("L", "R", "F") \
                and self._missed < MISSED_FRAMES:
            # A moving robot rides through a frame or two the detector missed; the count and the
            # last center stay, so the same target coming back goes on at once.
            self._missed += 1
            return self._last_raw, "no target: keeping %s (missed %d of %d frames)" % (
                self._last_raw, self._missed, MISSED_FRAMES)
        self._missed = 0
        center = target.center if target and not tie else None
        jumped = (center is not None and self._last_center is not None
                  and round(max(abs(center[0] - self._last_center[0]), abs(center[1] - self._last_center[1])), 6) > MAX_JUMP)
        self._last_center = center
        if raw is None or jumped:
            self._streak, self._last_raw = 0, None
            return "S", "target jumped between frames" if jumped else why
        self._streak = self._streak + 1 if raw == self._last_raw else 1
        self._last_raw = raw
        if self._streak < AGREE_FRAMES:
            return "S", "%s (%d of %d frames)" % (why, self._streak, AGREE_FRAMES)
        if raw == "ARRIVED":
            self._arrived = True
            return "S", "arrived: %s; holding until the next arm" % why
        return raw, "%s (%d frames)" % (why, self._streak)


# What `--policy src.robot.goto_item:policy` loads. run.py calls its prepare() once before the loop.
policy = GoToItem()
