"""The robot's uptime in each run's log, so a restart can be told from a Wi-Fi gap.

The firmware's GET /health line ends with uptime=<whole seconds since the ESP32 started>. A run
reads it at its start and end, after each fault, and when the robot answers again after missed
replies, and logs each reading as a robot_status line. Between two readings the uptime grows by
the time that passed, through any Wi-Fi gap; it starts again from 0 when the ESP32 restarts, as a
brown-out from the motors would.
"""
import re
import threading

from src.robot.phones import ask_health

ASK_TIMEOUT_S = 1.5  # as long as the session's firmware lookup waits for /health
RETRY_S = 2.0
TRIES = 30  # with RETRY_S, about a minute of asking for a robot that has gone quiet
# The firmware truncates to whole seconds and a reply can take ASK_TIMEOUT_S, so an uptime short
# of the expected one by less than this is the same run. A restart shows only once the robot had
# been up longer than this before it.
SLACK_S = 5.0
FOLLOWED = {"fault": "after a fault", "reply_back": "after missed replies"}
# Logs are copied off the laptop, so a reply is kept only when it cannot hold the robot's address:
# an error's name, an HTTP status, or a one-word body.
KEPT_REPLY = re.compile(r"HTTP \d{3}|[A-Za-z_]{1,40}")


class RobotUptime:
    def __init__(self, address, port, log, clock, state, ask=ask_health, retry_s=RETRY_S, tries=TRIES):
        """`state()` is the controller's state for each line; `ask(address, port, timeout)` is
        phones.ask_health's shape."""
        self._address, self._port = address, port
        self._log, self._clock, self._state = log, clock, state
        self._ask, self._retry_s, self._tries = ask, retry_s, tries
        self._lock = threading.Lock()
        self._last = None  # (clock time, uptime_s) of the newest reading with a status line
        self._follower = None
        self._following = False
        self._finishing = threading.Event()

    def read(self, why):
        """Asks once and logs the reading. Returns the robot's status dict, or None."""
        status, said, ask_ms = self._ask_once()
        self._write(why, None, status, said, ask_ms, 1)
        return status

    def on_event(self, line):
        """An EventLog hook. After a fault or missed replies it asks until the robot answers.

        It runs inside the controller's step, so it only starts a thread."""
        if line["event"] not in FOLLOWED or self._finishing.is_set():
            return
        with self._lock:
            if self._following:
                return
            self._following = True
            self._follower = threading.Thread(target=self._follow, args=(line["event"], line.get("reason")),
                                              daemon=True)
            self._follower.start()

    def finish(self):
        """Ends any asking still going on, then reads once more for the end of the run."""
        self._finishing.set()
        with self._lock:
            follower = self._follower
        if follower:
            follower.join(ASK_TIMEOUT_S + 1)
        return self.read("end")

    def _follow(self, event, after):
        for attempt in range(1, self._tries + 1):
            status, said, ask_ms = self._ask_once()
            if status or attempt == self._tries or self._finishing.wait(self._retry_s):
                # Cleared before the line is written, so an event that follows the line starts
                # asking again.
                with self._lock:
                    self._following = False
                self._write(event, after, status, said, ask_ms, attempt)
                return

    def _ask_once(self):
        began = self._clock()
        status, said = self._ask(self._address, self._port, ASK_TIMEOUT_S)
        return status, said, round((self._clock() - began) * 1000)

    def _write(self, why, after, status, said, ask_ms, tries):
        fields = {"why": why, "after": after, "tries": tries, "reply": None, "ask_ms": ask_ms,
                  "uptime_s": None, "expected_uptime_s": None, "restarted": None}
        lead = "%s (%s)" % (FOLLOWED[why], after) if after else FOLLOWED.get(why, why)
        if status is None:
            fields["reply"] = said if KEPT_REPLY.fullmatch(said or "") else "not a status line"
            reason = "%s: no status line from the robot after %d %s, last reply %s" % (
                lead, tries, "try" if tries == 1 else "tries", fields["reply"])
        else:
            at = self._clock()
            with self._lock:
                last, self._last = self._last, (at, status["uptime_s"])
            fields.update(uptime_s=status["uptime_s"], rssi=status["rssi"], joined=status["joined"],
                          wifi_mode=status["mode"])
            if last is None:
                reason = "%s: the robot has been up %d s" % (lead, status["uptime_s"])
            else:
                expected = last[1] + (at - last[0])
                fields.update(expected_uptime_s=round(expected),
                              restarted=status["uptime_s"] + SLACK_S < expected)
                reason = "%s: the robot %s: up %d s, %d s if it had stayed up" % (
                    lead, "restarted" if fields["restarted"] else "stayed up", status["uptime_s"], expected)
        self._log.write("robot_status", self._state(), reason=reason, **fields)
