"""Saves the look of the empty scooper, which the mission compares every scooper check against.

    python src/robot/save_empty_scooper.py --profile profile.json
    python src/robot/save_empty_scooper.py --profile profile.json --from logs/<run>-frames/000123.jpg

The first takes the newest picture from the loop's own page, so the loop must be running; the
second takes a recorded frame. Take it with the scooper empty, in the light the robot runs in. It
is saved beside the profile as mission.EMPTY_LOOK_NAME, and the loop reads it again at the next arm.
"""
import argparse
import io
import json
import sys
import urllib.request
from pathlib import Path

import numpy

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.robot.goto_item import turn_upright  # noqa: E402
from src.robot.mission import EMPTY_LOOK_NAME, SETTINGS_NAME, check_settings, scooper_edges  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--profile", required=True)
    parser.add_argument("--from", dest="source", help="a recorded frame, as the camera sent it")
    args = parser.parse_args(argv)
    profile_path = Path(args.profile)
    profile = json.loads(profile_path.read_text(encoding="utf-8-sig"))
    if args.source:
        picture = turn_upright(Path(args.source).read_bytes(), profile["rotate"])
    else:
        # The page serves its newest picture already turned upright.
        url = "http://127.0.0.1:%d/frame.jpg" % profile["dashboard_port"]
        with urllib.request.urlopen(url, timeout=5) as answer:
            picture = turn_upright(answer.read(), 0)
    settings = profile_path.parent / SETTINGS_NAME
    box = check_settings(json.loads(settings.read_text(encoding="utf-8-sig")) if settings.exists() else {})[
        "scooper_box"]
    if scooper_edges(numpy.asarray(picture), box) is None:
        sys.exit("The picture is too dark to show the scooper: nothing was saved.")
    out = profile_path.parent / EMPTY_LOOK_NAME
    buffer = io.BytesIO()
    picture.save(buffer, "PNG")
    out.write_bytes(buffer.getvalue())
    print("Saved the empty scooper's look: %s (%d x %d). The loop uses it from the next arm."
          % (out, picture.width, picture.height))


if __name__ == "__main__":
    main()
