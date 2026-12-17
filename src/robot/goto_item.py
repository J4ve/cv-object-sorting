"""Go-to-item policy: turn toward one item and drive up to it. See README.md beside this file.

    python src/robot/run.py watch --policy src.robot.goto_item:policy

Each frame is turned by the profile's `rotate`, a detector boxes what it sees, and the
largest box of a wanted class becomes the target. The rule then picks one command.
Boxes are fractions (0 to 1) of the turned picture, left and top first.
"""
import io
import json
import time
from dataclasses import dataclass
from pathlib import Path

from src.robot.controller import Decision
from src.robot.dashboard import ROTATIONS

SETTINGS_NAME = "goto_item.json"
DEFAULT_SETTINGS = {"classes": ["cup", "bottle", "sports ball"], "confidence": 0.5, "weights": "yolo26n.pt"}

# The rule's numbers come from the task's spec, not from the robot: none is tuned on a drive yet.
CENTER_TOLERANCE = 0.08   # target center this far from the middle (of the width) is turned toward
STOP_BOTTOM = 0.75        # target bottom edge at or below this fraction of the height: arrived
AGREE_FRAMES = 3          # frames in a row that must give the same move before it is sent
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
    settings, given = dict(DEFAULT_SETTINGS), {}
    path = Path(folder) / SETTINGS_NAME
    if path.exists():
        given = json.loads(path.read_text(encoding="utf-8-sig"))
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
    if not isinstance(settings["weights"], str) or not settings["weights"]:
        raise ValueError("%s weights must be a file name" % SETTINGS_NAME)
    # A file's own weights name is relative to the file; the default one lives with the code, so a
    # profile in another folder never makes a run download the model again.
    base = Path(folder) if "weights" in given else Path(__file__).resolve().parent
    settings["weights_path"] = str((base / settings["weights"]).resolve())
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
        self.reset()

    def prepare(self, profile, folder):
        """Reads the settings next to the profile and loads the detector before the first frame,
        so loading time can never make the first frame stale."""
        self._rotate = profile["rotate"]
        self._settings = load_settings(folder)
        if self._detector is None:
            self._detector = YoloDetector(self._settings["weights_path"])

    def reset(self):
        """Called at every arm: the robot may have been moved, so what was seen is forgotten."""
        self._streak = 0
        self._last_raw = None
        self._last_center = None
        self._arrived = False
        self._seen_seq = None
        self._seen = None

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
        tie = len(wanted) > 1 and wanted[1].area >= TIE_RATIO * wanted[0].area
        target = wanted[0] if wanted else None

        if self._arrived:
            command, why = "S", "arrived: holding until the next arm"
        else:
            raw, why = self._raw_move(target, tie)
            command, why = self._agree(raw, why, target, tie)
        observed = {"boxes": [b.as_json() for b in boxes],
                    "target": target.as_json() if target else None,
                    "tie": tie, "agree": self._streak, "detector_ms": detector_ms,
                    "total_ms": round((self._clock() - began) * 1000)}
        return Decision(command, why, observed=observed)

    @staticmethod
    def _raw_move(target, tie):
        if target is None:
            return None, "no target"
        if tie:
            return None, "two targets tie"
        center_x, _ = target.center
        # Rounded: a center that is exactly 0.08 away must not tip over on binary floating point.
        if round(abs(center_x - 0.5), 6) > CENTER_TOLERANCE:
            return ("L", "target left of the middle") if center_x < 0.5 else ("R", "target right of the middle")
        if round(target.bottom, 6) >= STOP_BOTTOM:
            return "ARRIVED", "target's bottom edge at %.2f" % target.bottom
        return "F", "target centered, bottom edge at %.2f" % target.bottom

    def _agree(self, raw, why, target, tie):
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
