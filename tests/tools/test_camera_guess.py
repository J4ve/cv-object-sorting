"""Tests for tools/camera-guess/camera_guess.py's camera reading, against a stand-in stream.

Run from the repository root: python -m unittest tests.tools.test_camera_guess
"""
import importlib.util
import unittest
from pathlib import Path

from tests.tools.standin_camera import StandinCamera

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = sorted((ROOT / "src" / "vision" / "samples").glob("*.jpg"))

_spec = importlib.util.spec_from_file_location(
    "camera_guess", ROOT / "tools" / "camera-guess" / "camera_guess.py"
)
camera_guess = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(camera_guess)


class GrabFramesTest(unittest.TestCase):
    def test_each_kept_frame_is_a_whole_served_picture(self):
        # Intent: the tool grabs frames from the phone camera's stream for the model to judge.
        pictures = [p.read_bytes() for p in SAMPLES]
        with StandinCamera(pictures, fps=20) as camera:
            frames = camera_guess.grab_frames(camera.url, count=3, every_s=0, log=lambda _: None)
        self.assertEqual([jpeg for _, jpeg in frames], pictures[:3])

    def test_turns_the_address_droidcam_shows_into_its_stream(self):
        # Intent: on the no-internet hotspot the camera has its own address, which the launcher
        # asks for; a person may type it as DroidCam shows it, with or without the port.
        for typed in ("192.168.43.12", "192.168.43.12:4747", " http://192.168.43.12:4747/video "):
            self.assertEqual(
                camera_guess.camera_url_from_address(typed), "http://192.168.43.12:4747/video"
            )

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
