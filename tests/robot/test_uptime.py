"""The robot's uptime readings tell a restart from a Wi-Fi gap: test 5 of the demo test plan, which
asks each run's log to show whether a silent robot restarted or only lost the network."""
import io
import json
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.robot.events import EventLog  # noqa: E402
from src.robot.phones import read_status  # noqa: E402
from src.robot.uptime import RobotUptime  # noqa: E402

# The /health reply HarveyRobot gave on the group's phone hotspot, at other uptimes.
HEALTH = "mode=client ip=10.131.59.242 joined=yes rssi=-46 uptime=%ds"


class Readings(unittest.TestCase):
    def setUp(self):
        self.now = [100.0]
        self.replies = []
        self.stream = io.StringIO()
        clock = lambda: self.now[0]
        self.uptime = RobotUptime("10.131.59.242", 80, EventLog(self.stream, clock, "laptop_monotonic"), clock,
                                  lambda: "armed", ask=self.ask, retry_s=0.01)

    def ask(self, address, port, timeout):
        reply = self.replies.pop(0)
        return (read_status(reply), reply) if reply.startswith("mode=") else (None, reply)

    def readings(self):
        return [line for line in map(json.loads, self.stream.getvalue().splitlines())
                if line["event"] == "robot_status"]

    def follow(self, event, reason, replies):
        count = len(self.readings())
        self.replies += replies
        self.uptime.on_event({"event": event, "reason": reason})
        end = time.monotonic() + 5
        while len(self.readings()) == count:
            if time.monotonic() > end:
                raise AssertionError("no reading after %s" % event)
            time.sleep(0.01)

    def test_a_wifi_gap_keeps_the_uptime_counting_and_a_restart_starts_it_again(self):
        self.replies.append(HEALTH % 4896)
        self.uptime.read("start")
        # 30 s later the robot answers again after missed replies; the first two asks get nothing.
        self.now[0] = 130.0
        self.follow("reply_back", None, ["TimeoutError", "TimeoutError", HEALTH % 4926])
        # 60 s after that a fault, and the robot answers having been up only 12 s.
        self.now[0] = 190.0
        self.follow("fault", "camera lost", [HEALTH % 12])
        self.now[0] = 200.0
        self.replies.append(HEALTH % 22)
        self.uptime.finish()

        got = [(line["why"], line["tries"], line["uptime_s"], line["expected_uptime_s"], line["restarted"])
               for line in self.readings()]
        self.assertEqual(got, [("start", 1, 4896, None, None),
                               ("reply_back", 3, 4926, 4926, False),
                               ("fault", 1, 12, 4986, True),
                               ("end", 1, 22, 22, False)])


if __name__ == "__main__":
    unittest.main()
