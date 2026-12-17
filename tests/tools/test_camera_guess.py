"""Tests for tools/camera-guess/camera_guess.py: camera reading against a stand-in stream, the
address prompt, failures, the portrait turn, and the page of item boxes.

Run from the repository root: python -m unittest tests.tools.test_camera_guess
"""
import importlib.util
import io
import re
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock
from pathlib import Path

from tests.tools.standin_camera import StandinCamera

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = sorted((ROOT / "src" / "vision" / "samples").glob("*.jpg"))

_spec = importlib.util.spec_from_file_location(
    "camera_guess", ROOT / "tools" / "camera-guess" / "camera_guess.py"
)
camera_guess = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(camera_guess)

# The item finder's boxes on a real robot camera frame from an earlier HarveyRobot test run
# (two narrow upright shapes and a wide dark area on the left), and the model's guess for each.
ROBOT_FRAME_BOXES = [(0.83, 0.09, 0.93, 0.85), (0.6, 0.0, 0.72, 0.82), (0.0, 0.0, 0.4, 1.0)]
ROBOT_FRAME_GUESSES = [("Cardboard", 0.642), ("Cardboard", 0.686), ("Cardboard", 0.987)]


class ItemBoxesTest(unittest.TestCase):
    # Intent: the captain asked that the view find several items but select one, draw the
    # selected one's box in its own color, and show a guess on every box.

    def test_picks_the_largest_box(self):
        # Areas by hand: 0.10 x 0.76 = 0.076, 0.12 x 0.82 = 0.098, 0.40 x 1.00 = 0.40.
        self.assertEqual(camera_guess.pick_item(ROBOT_FRAME_BOXES), 2)
        self.assertIsNone(camera_guess.pick_item([]))

    def test_page_labels_every_box_and_colors_the_picked_one_apart(self):
        result = {
            "seconds": 0.0, "jpeg": SAMPLES[0].read_bytes(), "label": "Cardboard", "confidence": 0.677,
            "boxes": ROBOT_FRAME_BOXES, "guesses": ROBOT_FRAME_GUESSES, "picked": 2,
        }
        with tempfile.TemporaryDirectory() as out:
            page = camera_guess.write_page([result], "http://127.0.0.1:4747/video", Path(out)).read_text(encoding="utf-8")
        others = re.findall(r'class="box other" style="([^"]*)"><span class="([^"]*)">([^<]*)<', page)
        picked = re.findall(r'class="box picked" style="([^"]*)"><span class="([^"]*)">([^<]*)<', page)
        # The box starting at 83% across hangs its tag from its right edge, or the tag would run
        # past the picture's edge and be cut off.
        self.assertEqual(others, [
            ("left:83.00%;top:9.00%;width:10.00%;height:76.00%", "tag right", "Cardboard 64.2%"),
            ("left:60.00%;top:0.00%;width:12.00%;height:82.00%", "tag", "Cardboard 68.6%"),
        ])
        self.assertEqual(picked, [("left:0.00%;top:0.00%;width:40.00%;height:100.00%", "tag", "Cardboard 98.7%")])
        other_border = re.search(r"\.other \{ border: (\S+) solid (\S+?);", page).groups()
        picked_border = re.search(r"\.picked \{ border: (\S+) solid (\S+?);", page).groups()
        self.assertNotEqual(other_border[1], picked_border[1])


class PortraitTest(unittest.TestCase):
    # Intent: the captain asked for DroidCam's landscape picture to be turned 90 degrees to
    # portrait, clockwise, before the item finder and the model see it. Needs OpenCV and NumPy.

    def test_turns_each_frame_clockwise_to_portrait_before_finding_and_guessing(self):
        import cv2
        import numpy as np

        # A 16:9 landscape cut of a real sample photo: its top 288 rows, which cut the bottle
        # off at the bottom edge. A clockwise turn moves that bottom edge to the left.
        photo = (ROOT / "src" / "vision" / "samples" / "plastic_sample.jpg").read_bytes()
        sample = cv2.imdecode(np.frombuffer(photo, np.uint8), cv2.IMREAD_COLOR)
        landscape = sample[:288]
        jpeg = cv2.imencode(".jpg", landscape, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()

        class RecordingModel:
            def __init__(self):
                self.sizes = []

            def predict(self, image):
                self.sizes.append(image.size)
                return {"raw_label": "Plastic", "confidence": 0.9}

        model = RecordingModel()
        [result] = camera_guess.classify([(0.0, jpeg)], model)

        saved = cv2.imdecode(np.frombuffer(result["jpeg"], np.uint8), cv2.IMREAD_COLOR).astype(int)
        self.assertEqual(saved.shape, (512, 288, 3))
        clockwise = np.abs(saved - np.rot90(landscape, k=-1)).mean()
        counter_clockwise = np.abs(saved - np.rot90(landscape, k=1)).mean()
        self.assertLess(clockwise, 3)
        self.assertGreater(counter_clockwise, 20)
        # The whole frame went to the model as a portrait picture (PIL sizes are width, height).
        self.assertEqual(model.sizes[0], (288, 512))
        self.assertTrue(result["boxes"])
        self.assertEqual([box[0] for box in result["boxes"]], [0.0] * len(result["boxes"]))


class GrabFramesTest(unittest.TestCase):
    def test_each_kept_frame_is_a_whole_served_picture(self):
        # Intent: the tool grabs frames from the phone camera's stream for the model to judge.
        pictures = [p.read_bytes() for p in SAMPLES]
        with StandinCamera(pictures, fps=20) as camera:
            frames = camera_guess.grab_frames(camera.url, count=3, every_s=0, log=lambda _: None)
        self.assertEqual([jpeg for _, jpeg in frames], pictures[:3])

    def test_turns_the_address_droidcam_shows_into_its_stream(self):
        # Intent: the launcher asks for the address DroidCam shows and accepts it with or
        # without the port. The address is the one typed in a real run on the phone hotspot.
        for typed in ("10.131.59.191", "10.131.59.191:4747", " http://10.131.59.191:4747/video "):
            self.assertEqual(
                camera_guess.camera_url_from_address(typed), "http://10.131.59.191:4747/video"
            )

    def test_any_failure_prints_a_problem_line(self):
        # Intent: a run that fails for any reason says PROBLEM on the screen instead of closing
        # silently, as one did when the model loading step raised OSError in a console window.
        def failing_load():
            raise OSError("[WinError 6] The handle is invalid")

        with tempfile.TemporaryDirectory() as out, \
                mock.patch.object(camera_guess, "load_classifier", failing_load), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as screen:
            code = camera_guess.main(["--url", "http://127.0.0.1:4747/video", "--out", out, "--no-open"])
            log = next(Path(out).glob("*/run-log.txt")).read_text(encoding="utf-8")
        self.assertNotEqual(code, 0)
        self.assertIn("PROBLEM: The program failed: OSError: [WinError 6] The handle is invalid", screen.getvalue())
        self.assertIn("Traceback", log)

    def test_enter_alone_reads_the_hotspot_camera(self):
        # Intent: the captain asked for 10.131.59.191:4747, the camera phone's address on their
        # hotspot, to be what Enter alone uses when no earlier run saved an address.
        asked = []

        def note_url(url, *args, **kwargs):
            asked.append(url)
            raise camera_guess.CameraError("stopped before reading")

        with tempfile.TemporaryDirectory() as out, \
                mock.patch.object(camera_guess, "SAVED_URL", Path(out) / "camera-address.txt"), \
                mock.patch.object(camera_guess, "load_classifier", lambda: SimpleNamespace(class_names=["Cardboard"])), \
                mock.patch.object(camera_guess, "grab_frames", note_url), \
                mock.patch("sys.stdin", io.StringIO("\n")), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as screen:
            camera_guess.main(["--ask", "--out", out, "--no-open"])
        self.assertIn("Press Enter alone to use 10.131.59.191:4747: ", screen.getvalue())
        self.assertEqual(asked, ["http://10.131.59.191:4747/video"])

    def test_refuses_the_robot_board(self):
        # Intent: the tool reads the camera only and never contacts the ESP32 robot board,
        # neither its /cmd motor route nor its hotspot address.
        with StandinCamera([SAMPLES[0].read_bytes()]) as camera:
            motor_url = camera.url.replace("/video", "/cmd?d=F&s=220")
            with self.assertRaises(ValueError):
                camera_guess.grab_frames(motor_url, count=1, log=lambda _: None)
            self.assertEqual(camera.requests, [])
        with self.assertRaises(ValueError):
            camera_guess.check_camera_url("http://192.168.4.1/")


if __name__ == "__main__":
    unittest.main()
