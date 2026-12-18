"""Intent (the task's goal): a fail-closed /cmd adapter for the firmware's HTTP contract."""
import socket
import time
import unittest

from standins import RobotStandIn

from src.robot.drive import DriveError, Esp32Drive, NoReply


class Cmd(unittest.TestCase):
    def setUp(self):
        self.robot = RobotStandIn()
        self.addCleanup(self.robot.close)
        self.drive = Esp32Drive("127.0.0.1", self.robot.port, 0.3)

    def test_sends_the_firmware_request(self):
        self.drive.send("L", 150)
        self.drive.send("S", 0)
        self.assertEqual(self.robot.paths(), ["/cmd?d=L&s=150", "/cmd?d=S&s=0"])
        self.assertEqual(self.robot.connection_headers, ["close", "close"])

    def test_wrong_late_or_trickled_replies_fail_and_are_not_retried(self):
        for mode in ("wrong", "hang", "trickle"):
            self.robot.mode = mode
            self.robot.requests.clear()
            start = time.monotonic()
            # Only a missed deadline is a late reply the controller rides out; a wrong reply faults.
            with self.assertRaises(DriveError, msg=mode) as raised:
                self.drive.send("F", 150)
            self.assertEqual(isinstance(raised.exception, NoReply), mode != "wrong", mode)
            # A 0.3 s limit, with room for a busy computer; the trickled reply lasts 1.5 s.
            self.assertLess(time.monotonic() - start, 1.0, mode)
            self.assertEqual(len(self.robot.requests), 1, mode)

    def test_nothing_listening_fails(self):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        with self.assertRaises(NoReply):
            Esp32Drive("127.0.0.1", port, 0.3).send("F", 150)

    def test_a_command_the_firmware_does_not_define_is_never_sent(self):
        for command, speed in (("X", 150), ("F", 256), ("F", -1), ("F", "150")):
            with self.assertRaises(DriveError):
                self.drive.send(command, speed)
        self.assertEqual(self.robot.requests, [])


if __name__ == "__main__":
    unittest.main()
