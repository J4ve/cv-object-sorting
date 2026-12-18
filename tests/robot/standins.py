"""Local stand-ins for the phone camera and the ESP32, on loopback sockets.

The robot's replies follow firmware/HarveyRobot (200 "OK" on /cmd). The camera sends
the repository's real sample photos as multipart MJPEG, the form phone camera apps use,
to one viewer at a time: like the DroidCam phone app, it answers any other request with
a 200 text/html "DroidCam is Busy" page and closes it.
"""
import select
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

PHOTOS = [p.read_bytes() for p in sorted((REPO / "src" / "vision" / "samples").glob("*.jpg"))]


class _Server:
    def __init__(self, handler):
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.http.daemon_threads = True
        self.http.owner = self
        self.port = self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()


class _RobotHandler(BaseHTTPRequestHandler):
    def parse_request(self):
        parsed = super().parse_request()
        if parsed:
            self.server.owner.lines.append(self.requestline)  # any method, not only GET
        return parsed

    def do_GET(self):
        robot = self.server.owner
        robot.requests.append((time.monotonic(), self.path))
        robot.connection_headers.append(self.headers.get("Connection"))
        mode = robot.mode
        try:
            if len(robot.requests) == robot.stall_request:
                time.sleep(2.0)
            if mode == "redirect":
                self.send_response(302)
                self.send_header("Location", "/cmd?d=F&s=150")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if mode == "hang":
                time.sleep(1.0)
            if mode == "wrong":
                self.send_response(404)
                self.send_header("Content-Length", "9")
                self.end_headers()
                self.wfile.write(b"Not found")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            body = robot.health.encode() if self.path == "/health" and robot.health else b"OK"
            if self.path == "/blue":
                robot.blue = not robot.blue
                body = b"ON" if robot.blue else b"OFF"
            self.send_header("Content-Length", str(len(body)))
            if mode == "trickle":
                # A header line every 0.15 s: each read beats the socket timeout, the
                # whole reply takes 1.5 s, so only a total deadline cuts it short.
                for i in range(10):
                    self.flush_headers()
                    time.sleep(0.15)
                    self.send_header("X-Slow", str(i))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # the client gave up, which these modes exist to provoke

    def log_message(self, *args):
        pass


class RobotStandIn(_Server):
    def __init__(self):
        self.requests = []
        self.lines = []
        self.stall_request = None  # the number of one request to answer 2 s late
        self.connection_headers = []
        self.mode = "ok"
        self.health = None  # the body of GET /health; None answers "OK" like any other path
        self.blue = False   # the blue light: GET /blue switches it and answers ON or OFF, as the firmware does
        super().__init__(_RobotHandler)

    def paths(self):
        return [path for _, path in self.requests]


class _CameraHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        camera = self.server.owner
        if camera.mode == "down":
            self.send_error(503)
            return
        with camera.lock:
            busy = camera.viewers > 0
            if busy:
                camera.busy_answers += 1
            else:
                camera.viewers += 1
        if busy:
            page = b"<html><head><title>DroidCam is Busy</title></head></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)
            return
        try:
            self._stream(camera)
        finally:
            with camera.lock:
                camera.viewers -= 1

    def _viewer_left(self):
        readable, _, _ = select.select([self.connection], [], [], 0)
        if not readable:
            return False
        try:
            return self.connection.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def _stream(self, camera):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        sent = 0
        try:
            while camera.mode != "down" and not camera.closed and not self._viewer_left():
                if camera.mode != "pause":
                    photos = camera.photos
                    jpeg = photos[0] if camera.mode == "frozen" else photos[sent % len(photos)]
                    sent += 1
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n")
                    self.wfile.flush()
                time.sleep(0.05)
        except OSError:
            pass

    def log_message(self, *args):
        pass


class CameraStandIn(_Server):
    """mode: play, pause (connection open, no frames), frozen (one picture over and over), down."""

    def __init__(self, photos=PHOTOS):
        self.photos = photos    # may be replaced while playing: the robot's view changes
        self.mode = "play"
        self.closed = False
        self.lock = threading.Lock()
        self.viewers = 0
        self.busy_answers = 0
        super().__init__(_CameraHandler)
        self.url = "http://127.0.0.1:%d/video" % self.port

    def close(self):
        self.closed = True
        super().close()
