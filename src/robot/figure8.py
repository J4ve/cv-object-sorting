"""The Figure-8 line-following policy: one camera frame in, one guarded decision out.

The line is traced from the bottom of the picture away from the robot, one short step at
a time, keeping the direction it arrived with. That direction is what carries the path
straight through a crossing. Nothing here is timed: every command comes from the frame.

Angles are degrees from "straight ahead" (up in the picture), positive to the right.
Offsets run from -1 (left edge) to 1 (right edge). Pixel sizes are those of the picture
after it is scaled to WIDTH.

Run with: python src/robot/run.py replay|live --policy src.robot.figure8:policy
"""
import json
import math
from pathlib import Path

import cv2
import numpy as np

from src.robot.controller import Decision

WIDTH = 320
CONFIG = Path(__file__).resolve().parent / "figure8.json"
# Provisional until the taped track is filmed: see figure8.example.json and README.md.
DEFAULTS = {
    "line": "white",           # "white": lighter than the floor; "black": darker
    "rotate": 0,               # 0, 90, 180 or 270 degrees clockwise, to put "ahead" at the top
    "contrast": 40,            # how much the line must differ from the floor around it (0-255)
    "min_width_px": 4,
    "max_width_px": 40,
    "near_row": 0.9,           # fraction of the height; keep it above any part of the robot in view
    "far_row": 0.4,
    "turn_on": 0.22,           # steering error that starts a turn
    "turn_off": 0.1,           # and the smaller one that ends it
    "slow_speed": 130,         # must not exceed the profile's speed
    "acquire_frames": 3,       # good frames in a row before moving
    "finish_crossings": 2,     # stop after this many crossings; 0 never stops by itself
}
_LIMITS = {"rotate": (0, 270), "contrast": (1, 255), "min_width_px": (1, 100), "max_width_px": (3, 150),
           "near_row": (0.3, 1.0), "far_row": (0.0, 0.9), "turn_on": (0.01, 1.0), "turn_off": (0.0, 1.0),
           "slow_speed": (0, 255), "acquire_frames": (1, 30), "finish_crossings": (0, 1000)}
_FRACTIONS = ("near_row", "far_row", "turn_on", "turn_off")

_ARC = np.arange(-99, 100, 3)          # where the next step of the path may lie
_MAX_TURN = 75                         # a sharper bend within one step is not the same line
_HARD_BEND = 45                        # more than a curve asks of one step
_AMBIGUOUS = 20                        # two branches this close in bend are equally plausible
_JUNCTION_ARMS = 4                     # a crossing has four ways out; a plain line has two
_MIN_CLIMB = 0.2                       # of the height: a shorter stretch could be any edge
_MIN_ROW_GAP = 0.3                     # less between near_row and far_row leaves no way to count
# How far down from far_row to near_row (0 to 1) something ends before it counts as close.
_AHEAD = 0.3                           # a crossing still coming, and a line seen far enough
_FORK_CLOSE = 0.5                      # a fork the robot must not drive into


def load_settings(path=CONFIG):
    given = json.loads(Path(path).read_text(encoding="utf-8-sig")) if Path(path).exists() else {}
    return check_settings(given)


def check_settings(given):
    """The defaults with `given` laid over them, or ValueError."""
    settings = dict(DEFAULTS)
    unknown = sorted(set(given) - set(DEFAULTS))
    if unknown:
        raise ValueError("unknown Figure-8 setting: %s" % ", ".join(unknown))
    settings.update(given)
    if settings["line"] not in ("white", "black"):
        raise ValueError('Figure-8 line must be "white" or "black"')
    for key, (low, high) in _LIMITS.items():
        value = settings[key]
        kinds = (int, float) if key in _FRACTIONS else (int,)
        if type(value) not in kinds or not low <= value <= high:
            raise ValueError("Figure-8 %s must be a number from %s to %s" % (key, low, high))
    if settings["rotate"] not in (0, 90, 180, 270):
        raise ValueError("Figure-8 rotate must be 0, 90, 180 or 270")
    if round(settings["near_row"] - settings["far_row"], 6) < _MIN_ROW_GAP:
        raise ValueError("Figure-8 far_row must be at least %s smaller than near_row" % _MIN_ROW_GAP)
    if settings["turn_off"] > settings["turn_on"] or settings["min_width_px"] >= settings["max_width_px"]:
        raise ValueError("Figure-8 turn_off or min_width_px is larger than its partner")
    return settings


def upright(jpeg, rotate):
    """The frame as the policy sees it: decoded, turned and scaled to WIDTH."""
    picture = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if picture is None:
        raise ValueError("frame is not a readable picture")
    if rotate:
        picture = np.rot90(picture, -rotate // 90).copy()
    height = round(picture.shape[0] * WIDTH / picture.shape[1])
    return cv2.resize(picture, (WIDTH, height), interpolation=cv2.INTER_AREA)


def line_mask(picture, settings):
    """True where something narrower than a line's widest differs enough from its surroundings."""
    gray = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)
    size = int(settings["max_width_px"] * 1.6) | 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    operation = cv2.MORPH_TOPHAT if settings["line"] == "white" else cv2.MORPH_BLACKHAT
    contrast = cv2.morphologyEx(gray, operation, kernel)
    mask = (contrast > settings["contrast"]).astype(np.uint8)
    # Drops specks and thin strokes, such as a camera app's watermark.
    return cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))


def _runs(flags):
    """[(first, last), ...] of the True stretches."""
    edges = np.flatnonzero(np.diff(np.concatenate(([0], flags.astype(np.int8), [0]))))
    return [(int(a), int(b) - 1) for a, b in zip(edges[::2], edges[1::2])]


def _sample(mask, x, y, radius, degrees):
    radians = np.radians(degrees)
    xs = np.rint(x + radius * np.sin(radians)).astype(int)
    ys = np.rint(y - radius * np.cos(radians)).astype(int)
    inside = (xs >= 0) & (xs < mask.shape[1]) & (ys >= 0) & (ys < mask.shape[0])
    values = np.zeros(len(degrees), dtype=bool)
    values[inside] = mask[ys[inside], xs[inside]] > 0
    return values


def _joined(mask, x, y, radius):
    """The part of the mask within `radius` of (x, y) that touches that point."""
    reach = int(radius) + 2
    cx, cy = int(round(x)), int(round(y))
    left, top = max(0, cx - reach), max(0, cy - reach)
    patch = mask[top:cy + reach + 1, left:cx + reach + 1].copy()
    disc = np.zeros_like(patch)
    cv2.circle(disc, (cx - left, cy - top), reach, 1, -1)
    _, labels = cv2.connectedComponents(patch & disc)
    here = labels[cy - top, cx - left]
    joined = np.zeros_like(mask)
    if here:
        joined[top:top + patch.shape[0], left:left + patch.shape[1]] = labels == here
    return joined


def _arms(mask, x, y, radius):
    """How many separate ways lead out of a small circle around (x, y)."""
    around = _sample(mask, x, y, radius, np.arange(0, 360, 4))
    count = len(_runs(around))
    return count - 1 if count > 1 and around[0] and around[-1] else count


def _start(mask, settings, expected):
    """Where the line enters the bottom of the view: ((x, y, run width), None) or (None, why).

    `expected` is (x, y, heading, run width) from the last frame, or None when starting fresh.
    """
    height, width = mask.shape
    near = min(height - 1, int(settings["near_row"] * height))
    lowest_start = max(0, int(near - 0.3 * height))
    for y in range(near, lowest_start, -4):
        widest = settings["max_width_px"] * 1.5
        runs = _runs(mask[y])
        if expected:
            want = expected[0] + math.tan(math.radians(expected[2])) * (expected[1] - y)
            gate = 0.2 * width
            widest = min(widest, 2 * expected[3])
            # Where the line itself has grown far wider it is crossing: start above that row,
            # never on the other arm beside it.
            if any(a <= want <= b and b - a + 1 > 2 * expected[3] for a, b in runs):
                continue
        else:
            want, gate = width / 2, 0.3 * width
        widths = {(a + b) / 2: b - a + 1 for a, b in runs
                  if settings["min_width_px"] <= b - a + 1 <= widest}
        close = sorted((c for c in widths if abs(c - want) <= gate), key=lambda c: abs(c - want))
        if not close:
            continue
        # With a remembered line only a near dead heat counts: at a crossing the other arm
        # runs a line width or two from the one the heading points along.
        margin = expected[3] / 2 if expected else 0.08 * width
        if len(close) > 1 and abs(close[1] - want) - abs(close[0] - want) < margin:
            return None, "two lines equally close"
        x, run = close[0], widths[close[0]]
        # Two arms not yet apart read as one wider run whose middle is beside the line.
        if expected and run > 1.4 * expected[3] and abs(want - x) <= run / 2:
            x, run = want, expected[3]
        return (x, float(y), run), None
    if expected:
        return None, "line not found near its last position"
    return None, "no line at the bottom of the view"


def trace(mask, settings, expected=None):
    """Follows the line away from the robot.

    Returns a dict: points [(x, y), ...], junction (the lowest crossing on the path, or
    None), fork (the y where two branches were equally plausible, or None), why (set when
    there is no line to follow at all).
    """
    result = {"points": [], "junction": None, "fork": None, "why": None}
    start, why = _start(mask, settings, expected)
    if not start:
        result["why"] = why
        return result
    height, width = mask.shape
    thickness = cv2.distanceTransform(mask, cv2.DIST_L2, 3)
    x, y, result["width"] = start
    heading = max(-45.0, min(45.0, expected[2])) if expected else 0.0
    result["points"].append((x, y))
    far = settings["far_row"] * height
    line_width = None
    for _ in range(16):
        here = 2 * float(thickness[int(y), int(round(x))])
        if line_width is None:
            line_width = max(here, settings["min_width_px"])
        radius = max(12.0, min(45.0, 2.2 * line_width))
        arc = heading + _ARC
        # A stretch far wider than one line covers is lines merging at a crossing.
        merged = 1.6 * math.degrees(line_width / radius)
        options, others = [], []
        # Only what is joined to the line here: something else nearby is not a way on.
        for first, last in _runs(_sample(_joined(mask, x, y, radius), x, y, radius, arc)):
            middle = float(arc[first] + arc[last]) / 2
            if arc[last] - arc[first] > merged and arc[first] < heading < arc[last]:
                middle = heading
            bend = middle - heading
            # Only a straight, unbroken step is taken. Any other way out still counts at a fork.
            straight = _sample(mask, x, y, radius / 2, np.array([middle]))[0]
            (options if straight and abs(bend) <= _MAX_TURN else others).append((abs(bend), middle))
        if not options:
            # Several ways out and none ahead: a fork, not the end of the line.
            if len(others) > 1:
                result["fork"] = y
            break
        options.sort()
        # Ways closer together than the line is wide are one ragged line, not two branches.
        close = (len(options) > 1 and options[1][0] - options[0][0] < _AMBIGUOUS
                 and radius * math.radians(abs(options[1][1] - options[0][1])) > line_width)
        # Nothing near straight ahead and more than one way out is a split, not a bend.
        split = options[0][0] > _HARD_BEND and len(options) + len(others) > 1
        if close or split:
            result["fork"] = y
            break
        direction = options[0][1]
        nx = x + radius * math.sin(math.radians(direction))
        ny = y - radius * math.cos(math.radians(direction))
        if not (0 <= nx < width and 0 <= ny < height):
            break
        junction = _arms(mask, nx, ny, radius * 0.9) >= _JUNCTION_ARMS
        width_here = 2 * float(thickness[int(ny), int(nx)])
        # Where thin lines cross, the overlap can outgrow the circle the ways out were
        # counted on: count them again around the whole of it.
        if not junction and width_here > 2.5 * line_width:
            junction = _arms(mask, nx, ny, 1.5 * width_here) >= _JUNCTION_ARMS
        # A line keeps its width, apart from where it crosses itself. Clutter does not.
        if not junction and not 0.4 * line_width <= width_here <= 2.5 * line_width:
            break
        x, y = nx, ny
        result["points"].append((x, y))
        if junction:
            # Hold the incoming heading: inside a crossing the mask is wide in every direction.
            if result["junction"] is None:
                result["junction"] = (x, y)
        else:
            heading = (heading + direction) / 2 if len(result["points"]) > 2 else direction
        if y <= far:
            break
    climbed = result["points"][0][1] - min(py for _, py in result["points"])
    if (len(result["points"]) < 3 or climbed < _MIN_CLIMB * height) and result["fork"] is None:
        result["why"] = "the line is too short to follow"
    return result


class Figure8Policy:
    """Callable as a controller policy. reset() forgets everything, as at each arm."""

    def __init__(self, settings=None):
        self.settings = settings or load_settings()
        self.reset()

    def use_settings(self, settings):
        """Settings a recorded run saved."""
        self.settings = check_settings(settings)

    def current_settings(self):
        return dict(self.settings)

    def reset(self):
        self._seq = None
        self._last = None
        self._expected = None       # (x, y, heading, width) of the line in the last good frame
        self._good = 0
        self._turning = "F"
        self._junction_frames = 0
        self._clear_frames = 0
        self._came_from_afar = True     # the robot may be armed with the first crossing already near
        self.crossings = 0

    def __call__(self, frame):
        # The loop ticks faster than a slow camera: one picture counts once.
        if frame.seq != self._seq:
            self._seq = frame.seq
            self._last = self._decide(upright(frame.jpeg, self.settings["rotate"]))
        return self._last

    def _decide(self, picture):
        s = self.settings
        height, width = picture.shape[:2]
        seen = {"size": [width, height], "rotate": s["rotate"], "crossings": self.crossings}
        if s["finish_crossings"] and self.crossings >= s["finish_crossings"]:
            return Decision("S", "finished: %d crossings passed" % self.crossings, observed=seen)
        path = trace(line_mask(picture, s), s, self._expected)
        points = path["points"]
        seen["path"] = [[int(round(x)), int(round(y))] for x, y in points]
        if path["why"]:
            return self._halt(path["why"], seen)
        if path["fork"] is not None and (path["fork"] >= self._row(_FORK_CLOSE, height) or len(points) < 3):
            return self._halt("ambiguous: two branches are equally likely", seen)

        offset = lambda x: (x - width / 2) / (width / 2)
        (nx, ny), (fx, fy) = points[0], points[-1]
        ahead = points[min(2, len(points) - 1)]
        self._expected = (nx, ny, math.degrees(math.atan2(ahead[0] - nx, ny - ahead[1])), path["width"])
        near, far = offset(nx), offset(fx)
        error = (near + far) / 2
        seen.update(near=round(near, 3), far=round(far, 3), error=round(error, 3),
                    heading_deg=round(math.degrees(math.atan2(fx - nx, ny - fy)), 1),
                    junction=path["junction"] and [int(round(v)) for v in path["junction"]],
                    fork=path["fork"] is not None)
        self._count_crossing(path["junction"], height)
        seen["crossings"] = self.crossings
        if s["finish_crossings"] and self.crossings >= s["finish_crossings"]:
            return Decision("S", "finished: %d crossings passed" % self.crossings, observed=seen)

        self._good += 1
        if self._good < s["acquire_frames"]:
            return Decision("S", "acquiring the line", observed=seen)

        limit = s["turn_off"] if self._turning != "F" else s["turn_on"]
        self._turning = "F" if abs(error) <= limit else ("R" if error > 0 else "L")
        side = {"F": "line ahead", "L": "line to the left", "R": "line to the right"}[self._turning]
        speed = None
        if path["fork"] is not None:
            speed, side = s["slow_speed"], side + ", slow: fork ahead"
        elif path["junction"] is not None:
            speed, side = s["slow_speed"], side + ", slow: crossing"
        elif fy > self._row(_AHEAD, height):
            speed, side = s["slow_speed"], side + ", slow: short view of the line"
        return Decision(self._turning, side, speed, observed=seen)

    def _row(self, share, height):
        """A height between the two rows the line is read at, so moving them moves it too."""
        far, near = self.settings["far_row"], self.settings["near_row"]
        return (far + share * (near - far)) * height

    def _halt(self, why, seen):
        # The remembered position stays, so the same line is picked up again, never a new one
        # beside it: a line elsewhere needs stop and arm. Movement resumes only after
        # acquire_frames good frames.
        self._good = 0
        self._turning = "F"
        return Decision("S", why, observed=seen)

    def _count_crossing(self, junction, height):
        """A crossing counts once: seen low in the view, then gone for three frames.

        The next count needs a crossing seen farther up first, so one that drops out of sight
        for a moment while still under the robot is not counted again.
        """
        if junction is not None:
            self._clear_frames = 0
            if junction[1] < self._row(_AHEAD, height):
                self._came_from_afar = True
            elif self._came_from_afar:
                self._junction_frames += 1
        elif self._junction_frames:
            self._clear_frames += 1
            if self._clear_frames >= 3:
                if self._junction_frames >= 2:
                    self.crossings += 1
                    self._came_from_afar = False
                self._junction_frames = self._clear_frames = 0


policy = Figure8Policy()
