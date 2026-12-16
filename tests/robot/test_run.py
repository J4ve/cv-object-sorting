"""Intent (the task's goal): no-motion replay output, loss handling checked without motors,
and settings that keep the firmware's 600 ms watchdog as the backup."""
import io
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from standins import PHOTOS

import run
from camera import load_recording
from controller import Decision


def forward(frame):
    return Decision("F", "test drive")


def folder_of(times, directory):
    rows = ["file,t_s"]
    for i, t in enumerate(times):
        (Path(directory) / ("%d.jpg" % i)).write_bytes(PHOTOS[i % len(PHOTOS)])
        rows.append("%d.jpg,%s" % (i, t))
    (Path(directory) / "frames.csv").write_text("\n".join(rows), encoding="utf-8")
    return load_recording(directory, 10)


class Replay(unittest.TestCase):
    def test_a_gap_in_the_recording_latches_and_no_network_is_touched(self):
        with tempfile.TemporaryDirectory() as directory:
            # 0.0 to 0.3 s of video, a 1.2 s hole, then video again.
            recording = folder_of([0.0, 0.1, 0.2, 0.3, 1.5, 1.6, 1.7], directory)
            stream = io.StringIO()
            refuse = AssertionError("replay opened a connection")
            with mock.patch.object(socket.socket, "connect", side_effect=refuse), \
                    mock.patch.object(socket, "getaddrinfo", side_effect=refuse):
                controller, sent = run.replay(recording, forward, stream, run.load_profile(None, False))
        lines = [json.loads(line) for line in stream.getvalue().splitlines()]
        moving = [line["t_s"] for line in lines if line.get("command") == "F"]
        fault = [line for line in lines if line["event"] == "fault"]
        # The last frame before the hole is at 0.3, so it is over 500 ms old from 0.9 on.
        self.assertEqual((moving[0], moving[-1]), (0.0, 0.8))
        self.assertEqual([(line["t_s"], line["reason"]) for line in fault], [(0.9, "video stale")])
        self.assertEqual(sent[-1], ("S", 0))
        self.assertEqual(controller.state, "fault")
        self.assertEqual({line["result"] for line in lines if line["event"] == "command"},
                         {"not sent: no-motion replay"})

    def test_frames_without_times_play_at_the_given_rate(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, photo in (("b.jpg", PHOTOS[1]), ("a.jpg", PHOTOS[0])):
                (Path(directory) / name).write_bytes(photo)
            self.assertEqual(load_recording(directory, 4), [(0.0, PHOTOS[0]), (0.25, PHOTOS[1])])


class Profile(unittest.TestCase):
    def load(self, **values):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profile.json"
            path.write_text(json.dumps(values), encoding="utf-8")
            return run.load_profile(path, True)

    def test_refuses_settings_that_would_outlast_the_watchdog_or_lack_an_address(self):
        good = {"camera_url": "http://127.0.0.1:4747/video", "robot_address": "127.0.0.1"}
        self.assertEqual(self.load(**good)["speed"], 150)
        example = json.loads((run.HERE / "profile.example.json").read_text(encoding="utf-8"))
        for bad in (dict(good, tick_ms=300, command_timeout_ms=300), dict(good, speed=256),
                    dict(good, stale_ms="500"), {"robot_address": "127.0.0.1"}, example):
            with self.assertRaises(ValueError, msg=bad):
                self.load(**bad)


if __name__ == "__main__":
    unittest.main()
