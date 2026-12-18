"""Measures how far each pulse of a floor_pulses.py run moved the camera's view.

    python tools/robot-loop/pulse_shift.py src/robot/logs/pulses-<time>-<test id>.jsonl

For each pulse it matches points between the picture before and after, and reports the median
shift of the points above --scene-bottom. The robot's own scooper sits at the bottom of the
picture and moves with the camera, so its points barely shift: left in, they outvote the scene
and hide the turn. A pivot to the robot's left slides the scene right (positive dx); driving
forward slides the floor ahead down (positive dy).

Needs OpenCV and NumPy. Reads the frames folder beside the log; prints one JSON line per pulse.
"""
import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

MATCH_DISTANCE = 40   # ORB Hamming distance; above this most matches on these pictures were wrong


def shift(before, after, scene_bottom):
    orb = cv2.ORB_create(4000)
    kb, db = orb.detectAndCompute(before, None)
    ka, da = orb.detectAndCompute(after, None)
    if db is None or da is None:
        return None
    matches = [m for m in cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(db, da)
               if m.distance < MATCH_DISTANCE]
    start = np.float32([kb[m.queryIdx].pt for m in matches]).reshape(-1, 2)
    end = np.float32([ka[m.trainIdx].pt for m in matches]).reshape(-1, 2)
    scene = start[:, 1] < scene_bottom * before.shape[0]
    if scene.sum() < 5:
        return {"points": int(scene.sum())}
    dx, dy = np.median(end[scene] - start[scene], axis=0)
    return {"points": int(scene.sum()), "dx_px": round(float(dx), 1), "dy_px": round(float(dy), 1),
            "dx_of_width": round(float(dx) / before.shape[1], 3)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log")
    parser.add_argument("--scene-bottom", type=float, default=2 / 3,
                        help="fraction of the picture's height above which points count as scene")
    args = parser.parse_args(argv)
    log = Path(args.log)
    frames = log.with_name(log.stem + "-frames")
    pulses, current = {}, None
    for text in log.read_text(encoding="utf-8").splitlines():
        line = json.loads(text)
        if line["event"] in ("before", "after"):
            current = line["pulse"]
            pulses.setdefault(current, {})[line["event"]] = line["frame"]
        elif line["event"] == "pulse" and current is not None:
            pulses[current]["sent"] = [line["command"], line["speed"], line["seconds"]]
    for number, pulse in sorted(pulses.items()):
        if "before" not in pulse or "after" not in pulse:
            continue
        before = cv2.imread(str(frames / pulse["before"]), cv2.IMREAD_GRAYSCALE)
        after = cv2.imread(str(frames / pulse["after"]), cv2.IMREAD_GRAYSCALE)
        print(json.dumps(dict(pulse=number, sent=pulse.get("sent"), **(shift(before, after, args.scene_bottom) or {}))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
