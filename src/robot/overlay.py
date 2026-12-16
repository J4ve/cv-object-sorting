"""Draws each logged command on the recorded frame it was decided from.

    python src/robot/overlay.py LOG.jsonl FRAMES_FOLDER OUT_FOLDER

LOG is the event log of a replay of FRAMES_FOLDER with the Figure-8 policy, so what is
drawn is what that run saw and commanded, not a second reading of the frame.
Green: the traced line, from the near point (large dot) to the far point. Red ring: a
crossing. The text is the command, its speed and why.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import cv2  # noqa: E402

from src.robot.camera import load_recording  # noqa: E402
from src.robot.figure8 import upright  # noqa: E402

SCALE = 2


def draw(jpeg, line):
    seen = line.get("observed") or {}
    picture = upright(jpeg, seen.get("rotate", 0))
    picture = cv2.resize(picture, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_LINEAR)
    points = [(x * SCALE, y * SCALE) for x, y in seen.get("path", [])]
    for a, b in zip(points, points[1:]):
        cv2.line(picture, a, b, (0, 220, 0), 3, cv2.LINE_AA)
    for index, point in enumerate(points):
        cv2.circle(picture, point, 9 if index == 0 else 4, (0, 220, 0), -1, cv2.LINE_AA)
    if seen.get("junction"):
        x, y = seen["junction"]
        cv2.circle(picture, (x * SCALE, y * SCALE), 14, (0, 0, 255), 2, cv2.LINE_AA)
    rows = ["%s %s  %s" % (line["command"], line["speed"], line["reason"])]
    if "near" in seen:
        rows.append("near %+.2f  far %+.2f  heading %+.0f deg  crossings %d"
                    % (seen["near"], seen["far"], seen["heading_deg"], seen["crossings"]))
    cv2.rectangle(picture, (0, 0), (picture.shape[1], 14 + 22 * len(rows)), (0, 0, 0), -1)
    for index, text in enumerate(rows):
        cv2.putText(picture, text, (8, 24 + 22 * index), cv2.FONT_HERSHEY_SIMPLEX, 0.55,
                    (255, 255, 255), 1, cv2.LINE_AA)
    return picture


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log")
    parser.add_argument("frames")
    parser.add_argument("out")
    args = parser.parse_args(argv)
    recording = load_recording(args.frames, 10)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    written = 0
    with open(args.log, encoding="utf-8") as handle:
        for line in map(json.loads, handle):
            if line["event"] != "command":
                continue
            # Replay numbers the frames from 1 in the recording's order.
            index = line["frame_id"]
            cv2.imwrite(str(out / ("%05d.jpg" % index)), draw(recording[index - 1][1], line))
            written += 1
    print("Wrote %d overlay pictures to %s" % (written, out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
