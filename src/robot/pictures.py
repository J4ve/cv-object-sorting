"""Saves about one picture a second of what the loop decided, and one each time the chosen move
changes (at most 5 a second), in a folder beside the run's log.

Each picture is the frame a command was decided from, turned by the profile's `rotate`, with
the policy's boxes drawn on it (the target thicker, in yellow; the item carried in the scooper
orange and an object in the way red, as on the page) and a strip above it naming the
command, its speed, whether it was sent, the reason, the target's offset and bottom edge, and the
log line it belongs to. The file name starts with that line's `n`, so a picture and its line in
the log can be matched.

The control step only hands over the frame and the line; a thread of the saver's own decodes,
draws and writes, so a slow disk never delays a command. When that thread is still busy, a
newer picture replaces the one waiting: nothing queues up.
"""
import io
import textwrap
import threading
from pathlib import Path

from src.robot.dashboard import clean_boxes, upright

INTERVAL_S = 1.0
CHANGE_GAP_S = 0.2  # a change of move is pictured too, but not within this long of the last picture
MAX_PICTURES = 600  # a run's cap: 10 minutes at one a second
MAX_SIDE = 640      # pixels; larger frames are scaled down so a run's folder stays small
QUALITY = 70
BOX = (74, 222, 128)      # the page's box green
TARGET = (250, 204, 21)
KINDS = {"held": ((245, 158, 11), (0, 0, 0)), "obstacle": ((239, 68, 68), (255, 255, 255))}  # box, text
MOVES = {"F": "forward", "B": "back", "L": "pivot left", "R": "pivot right", "S": "stop"}


def file_name(line):
    return "%06d-%s.jpg" % (line["n"], line["command"])


def _label(pen, font, size, xy, text, color, top, ink=(0, 0, 0)):
    """A filled tag with `text`, above the box at `xy` when it fits there, else inside it."""
    left, box_top = xy
    width, height = pen.textlength(text, font=font) + 6, size + 4
    y = box_top - height if box_top - height >= top else box_top
    pen.rectangle((left, y, left + width, y + height), fill=color)
    pen.text((left + 3, y + 2), text, fill=ink, font=font)


def draw(jpeg, line, rotate):
    """The frame behind a command line, upright, with its boxes and move written above it, as JPEG bytes."""
    from PIL import Image, ImageDraw, ImageFont
    picture = upright(jpeg, rotate)
    scale = MAX_SIDE / max(picture.size)
    if scale < 1:
        picture = picture.resize((round(picture.width * scale), round(picture.height * scale)),
                                 Image.Resampling.BILINEAR)
    width, height = picture.size
    size = max(11, width // 26)
    font = ImageFont.load_default(size)
    seen = line.get("observed") if isinstance(line.get("observed"), dict) else {}
    sent = "sent" if line["result"] == "sent" else "would send"
    command = line["command"]
    move = MOVES.get(command, command) + (" at speed %d" % line["speed"] if command != "S" else "")
    target = clean_boxes({"boxes": [seen["target"]]}) if seen.get("target") else []
    texts = ["%s %s (%s)" % (command, move, sent), line["reason"]]
    if target:
        left, _, right, bottom = target[0]["box"]
        # The two numbers the go-to-item rule compares with its thresholds, read off the box drawn below.
        texts.append("target %s %.2f: offset %+.3f, bottom %.3f"
                     % (target[0]["label"], target[0]["confidence"], (left + right) / 2 - 0.5, bottom))
    texts.append("log line %d, frame %d at %.3f s" % (line["n"], line["frame_id"], line["frame_t_s"]))
    texts.append("frame %d ms old at the decision, policy %s ms" % (line["frame_age_ms"], line.get("policy_ms", "-")))
    texts.append("UTC %s" % line.get("utc", "-").replace("T", " ").replace("+00:00", ""))
    # Wrapped by character count: the default font's letters are near 0.55 of its size wide.
    rows = [row for text in texts for row in textwrap.wrap(text, max(20, int(width / (size * 0.55)))) or [""]]
    step = size + 4
    strip = step * len(rows) + 8
    canvas = Image.new("RGB", (width, height + strip), (0, 0, 0))
    canvas.paste(picture, (0, strip))
    pen = ImageDraw.Draw(canvas)
    for index, text in enumerate(rows):
        pen.text((6, 4 + step * index), text, fill=(255, 255, 255), font=font)
    boxes = clean_boxes(seen)
    # Logs written before the mission dropped an obstacle's own green box hold both; the green label
    # would cover the red one.
    marked = [box["box"] for box in boxes if box.get("kind") == "obstacle"]
    boxes = [box for box in boxes if box.get("kind") or box["box"] not in marked]
    for boxes, color, thickness, tag in ((boxes, BOX, 2, ""), (target, TARGET, 4, "target ")):
        for item in boxes:
            kind = item.get("kind")
            box_color, ink = KINDS.get(kind, (color, (0, 0, 0)))
            left, top, right, bottom = item["box"]
            corners = (left * width, strip + top * height, right * width, strip + bottom * height)
            pen.rectangle(corners, outline=box_color, width=3 if kind else thickness)
            # The carried item's confidence is not the detector's (the mission sets 1.0), so it has none.
            text = item["label"] if kind == "held" else "%s%s %.2f" % (tag, item["label"], item["confidence"])
            _label(pen, font, size, corners[:2], text, box_color, strip, ink)
    out = io.BytesIO()
    canvas.save(out, "JPEG", quality=QUALITY)
    return out.getvalue()


class PictureSaver:
    def __init__(self, folder, rotate, interval_s=INTERVAL_S, limit=MAX_PICTURES, drawer=draw,
                 change_gap_s=CHANGE_GAP_S):
        # Pillow loads here, before the loop runs: a missing one fails at start, and the first
        # picture does not pay the imports while a control step runs.
        from PIL import ImageDraw, ImageFont, JpegImagePlugin  # noqa: F401
        self.folder = Path(folder)
        self._rotate, self._interval, self._limit, self._draw = rotate, interval_s, limit, drawer
        self._change_gap = change_gap_s
        self._lock = threading.Lock()
        self._waiting = None
        self._last_t = None
        self._last_command = None
        self.taken = 0     # pictures chosen, at most `limit`
        self.saved = 0
        self.changes = 0   # of those saved, the ones chosen because the move changed before a second had passed
        self.replaced = 0  # chosen, then replaced by a newer one before the thread got to it
        self.error = None  # the first failure to draw or write, by its type name
        self._wake = threading.Event()
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._save_forever, daemon=True)

    @property
    def full(self):
        return self.taken >= self._limit

    def start(self):
        self._thread.start()

    def stop(self):
        """Saves what is waiting, then ends the thread."""
        self._halt.set()
        self._wake.set()
        self._thread.join(10)

    def on_command(self, frame, line):
        with self._lock:
            changed = self._last_command is not None and line["command"] != self._last_command
            self._last_command = line["command"]
            # t_s is in whole tenths of a millisecond; rounding keeps 0.6 - 0.4 from counting as under 0.2.
            since = None if self._last_t is None else round(line["t_s"] - self._last_t, 4)
            due = since is None or since >= self._interval
            if self.full or not (due or (changed and since >= self._change_gap)):
                return
            self._last_t = line["t_s"]
            self.taken += 1
            if self._waiting is not None:
                self.replaced += 1
            self._waiting = (frame, line, not due)
        self._wake.set()

    def summary(self):
        return {"folder": str(self.folder), "saved": self.saved, "changes": self.changes, "limit": self._limit,
                "full": self.full, "replaced": self.replaced, "error": self.error}

    def _save_forever(self):
        while not self._halt.is_set():
            self._wake.wait()
            self._wake.clear()
            self._save_waiting()
        self._save_waiting()

    def _save_waiting(self):
        with self._lock:
            waiting, self._waiting = self._waiting, None
        if waiting is None:
            return
        frame, line, on_change = waiting
        try:
            picture = self._draw(frame.jpeg, line, self._rotate)
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / file_name(line)).write_bytes(picture)
            self.saved += 1
            self.changes += on_change
        except Exception as error:  # a picture that cannot be made must not end the run; the summary names it
            self.error = self.error or type(error).__name__
