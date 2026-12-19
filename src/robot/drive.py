"""The only two places a drive command can go: nowhere (replay, watch) or the ESP32's /cmd.

The request and reply are those of firmware/HarveyRobot: GET /cmd?d=F|B|L|R|S&s=0..255,
answered 200 "OK". The firmware takes an unknown d as stop and stops by itself after
600 ms without a command, which stays the backup when this computer or the link fails.
While a press on the robot's own drive page holds the wheels, and for 1 s after it, the
firmware still answers "OK" but does not act on these commands.
"""
import http.client
import socket
import threading
import time

COMMANDS = ("F", "B", "L", "R", "S")
WATCHDOG_MS = 600  # WATCHDOG_MS in HarveyRobot.ino


class DriveError(Exception):
    pass


class NoReply(DriveError):
    """No complete answer in time. The command may or may not have reached the robot."""


class NoMotionDrive:
    """Keeps the commands that would have been sent. Opens no connection."""

    moves_robot = False

    def __init__(self):
        self.sent = []

    def send(self, command, speed):
        self.sent.append((command, speed))


class SwitchDrive:
    """A live drive that a run can set to watch: while `watching`, a command goes nowhere, as with
    NoMotionDrive, and the robot gets nothing. The controller alone sets it, as it arms from
    disarmed, so a run never changes between the two on the way."""

    def __init__(self, drive):
        self._drive = drive
        self.watching = False

    @property
    def moves_robot(self):
        return not self.watching

    def send(self, command, speed):
        if not self.watching:
            self._drive.send(command, speed)


class Esp32Drive:
    """One /cmd request at a time, under one deadline, never retried and never queued.

    A missed deadline raises NoReply; any other failure is a plain DriveError.
    """

    moves_robot = True

    def __init__(self, address, port, timeout_s):
        try:
            # Resolved once: a name lookup has no time limit, so it must not happen while driving.
            self._ip = socket.getaddrinfo(address, port, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
        except OSError as error:
            raise DriveError("the robot address did not resolve") from error
        self._port = port
        self._timeout = timeout_s

    def send(self, command, speed):
        if command not in COMMANDS or type(speed) is not int or not 0 <= speed <= 255:
            raise DriveError("invalid command %r at speed %r" % (command, speed))
        start = time.monotonic()
        conn = http.client.HTTPConnection(self._ip, self._port, timeout=self._timeout)
        deadline = None
        try:
            conn.connect()
            # The socket timeout restarts at every read, so a trickled reply needs a total limit.
            deadline = threading.Timer(max(0.0, self._timeout - (time.monotonic() - start)),
                                       _shut_down, (conn.sock,))
            deadline.start()
            # The firmware serves one client at a time: a connection held open would delay
            # the next command, a stop included.
            conn.request("GET", "/cmd?d=%s&s=%d" % (command, speed), headers={"Connection": "close"})
            response = conn.getresponse()
            status, body = response.status, response.read(16)
        except (OSError, http.client.HTTPException) as error:
            raise NoReply("no reply from the robot (%s)" % type(error).__name__) from error
        finally:
            if deadline:
                deadline.cancel()
            conn.close()
        if status != 200 or body != b"OK":
            raise DriveError("unexpected reply from the robot (HTTP %d)" % status)
        if time.monotonic() - start > self._timeout:
            raise NoReply("the robot's reply came too late")


def _shut_down(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # already closed, which is the state wanted
