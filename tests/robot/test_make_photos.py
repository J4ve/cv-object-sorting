"""Intent (the captain's ask during floor test 6): each test keeps a video and pictures of its key
moments (item found, the orange box of the item in the scooper, sign found, the red box of an
object in the way, arrival) in a folder on the laptop, named by test and time, for documentation."""
import csv
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from standins import REPO

spec = importlib.util.spec_from_file_location("make_photos", REPO / "tools" / "robot-loop" / "make_photos.py")
make_photos = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_photos)

FRAMES = REPO / "tests" / "robot" / "frames" / "items"


def command(n, utc, reason, observed, t):
    return {"schema": 1, "n": n, "event": "command", "t_s": t, "utc": utc, "command": "S", "speed": 0,
            "reason": reason, "observed": observed, "frame_id": n, "frame_t_s": t, "frame_age_ms": 40,
            "policy_ms": 30, "result": "not sent: no-motion replay"}


# Lines as the loop logged them in floor tests 5 and 6 (watch-20261219-floor5-part1e and
# watch-20261219-floor6-part1c), renumbered into one run with times 0, 0.5, 1.0 and 5.0 s.
LINES = [
    command(1, "2026-12-18T16:57:14.000+00:00", "arrived: arduino bottom 0.90 [item]", {
        "boxes": [{"label": "arduino", "confidence": 0.807, "box": [0.4311, 0.3305, 0.9983, 0.9029]}],
        "target": {"label": "arduino", "confidence": 0.807, "box": [0.4311, 0.3305, 0.9983, 0.9029]}}, 0.0),
    command(2, "2026-12-18T16:57:14.500+00:00", "arrived: an item is in the scooper [item]", {
        "boxes": [{"label": "arduino in scooper", "confidence": 1.0, "kind": "held", "box": [0.1, 0.845, 0.77, 0.995]}]},
        0.5),
    command(3, "2026-12-18T16:57:15.000+00:00", "sign 20 left of the middle by 0.35: L step of 0.10 s [container]", {
        "boxes": [{"label": "sign 20", "confidence": 1.0, "box": [0.075, 0.0688, 0.2333, 0.1922]},
                  {"label": "arduino in scooper", "confidence": 1.0, "kind": "held", "box": [0.1, 0.845, 0.77, 0.995]}],
        "target": {"label": "sign 20", "confidence": 1.0, "box": [0.075, 0.0688, 0.2333, 0.1922]}}, 1.0),
    command(4, "2026-12-18T16:57:19.000+00:00",
            "bottle in the way at 0.26 of the width: turning right: R step of 0.10 s [container]", {
                "boxes": [{"label": "sign 20", "confidence": 1.0, "box": [0.4708, 0.0703, 0.6083, 0.1906]},
                          {"label": "bottle in the way", "confidence": 0.896, "box": [0.1545, 0.1058, 0.3731, 0.5773],
                           "kind": "obstacle"},
                          {"label": "arduino in scooper", "confidence": 1.0, "kind": "held",
                           "box": [0.2214, 0.845, 0.6444, 0.995]}],
                "target": {"label": "sign 20", "confidence": 1.0, "box": [0.4708, 0.0703, 0.6083, 0.1906]}}, 5.0),
]


class Photos(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        log = self.root / "watch-test.jsonl"
        log.write_text("".join(json.dumps(line) + "\n" for line in LINES), encoding="utf-8")
        frames = self.root / "watch-test-frames"
        frames.mkdir()
        with open(frames / "frames.csv", "w", newline="", encoding="utf-8") as sink:
            writer = csv.writer(sink)
            writer.writerow(["file", "t_s", "frame_id", "n", "segment"])
            for index, line in enumerate(LINES, 1):
                name = "%06d.jpg" % line["n"]
                (frames / name).write_bytes((FRAMES / ("frame-%d.jpg" % index)).read_bytes())
                writer.writerow([name, line["t_s"], line["frame_id"], line["n"], 1])
        (frames / "run.json").write_text(json.dumps({"test_id": "watch-test", "profile": {"rotate": 90}}),
                                         encoding="utf-8")
        self.folder, self.moments, self.written, _ = make_photos.make_folder(log, self.root / "photos")

    def test_each_key_moment_gets_the_picture_of_its_first_log_line_in_run_order(self):
        with open(self.folder / "moments.csv", encoding="utf-8") as source:
            rows = [(row["moment"], row["log_line"], row["picture"]) for row in csv.DictReader(source)]
        self.assertEqual(rows, [
            ("item found + item reached", "1", "01 item found + item reached.jpg"),
            ("item in the scooper", "2", "02 item in the scooper.jpg"),
            ("sign found", "3", "03 sign found.jpg"),
            ("object in the way", "4", "04 object in the way.jpg"),
        ])
        for _, _, picture in rows:
            self.assertGreater((self.folder / picture).stat().st_size, 10000, picture)

    def test_the_folder_is_named_by_test_and_its_start_time(self):
        self.assertTrue(self.folder.name.startswith("watch-test 2026-12-1"), self.folder.name)

    def test_the_video_keeps_real_time_and_cuts_a_long_pause_to_one_second(self):
        # Frames at 0, 0.5, 1.0 and 5.0 s show 0.5, 0.5, 1 (the 4 s pause cut) and 0.1 s: 2.1 s at 10 a second.
        import cv2
        video = cv2.VideoCapture(str(self.folder / "video.mp4"))
        count = 0
        while video.read()[0]:
            count += 1
        video.release()
        self.assertEqual((self.written, count), (21, 21))


if __name__ == "__main__":
    unittest.main()
