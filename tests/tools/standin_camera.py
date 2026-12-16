"""A stand-in for the phone camera's MJPEG stream, to test without the phone.

Serves the given JPEG pictures in a loop as multipart/x-mixed-replace at /video, at a steady
rate, and records each requested path so a test can show which routes a tool asked for.
With `page=True` it answers /video with a short HTML page instead, as a camera app that is
busy or misconfigured might.

Run by hand: python -m tests.tools.standin_camera <folder of .jpg files> [--port 4747] [--fps 10]
"""
import argparse
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BOUNDARY = "standinframe"


class StandinCamera:
    def __init__(self, frames: list, fps: float = 10.0, port: int = 0, page: bool = False):
        self.frames = frames
        self.fps = fps
        self.page = page
        self.requests = []
        self._server = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/video"

    def start(self) -> "StandinCamera":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    def _handler(self):
        camera = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                camera.requests.append(self.path)
                if self.path != "/video":
                    self.send_error(404)
                    return
                if camera.page:
                    body = b"<html><body>Camera is busy</body></html>"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(200)
                self.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={BOUNDARY}")
                self.end_headers()
                i = 0
                try:
                    while True:
                        jpeg = camera.frames[i % len(camera.frames)]
                        self.wfile.write(
                            f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\n"
                            f"Content-Length: {len(jpeg)}\r\n\r\n".encode("ascii")
                            + jpeg
                            + b"\r\n"
                        )
                        self.wfile.flush()
                        i += 1
                        time.sleep(1.0 / camera.fps)
                except (ConnectionError, OSError):
                    pass  # the client hung up, which ends every stream

        return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve JPEG files as a stand-in MJPEG camera.")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--port", type=int, default=4747)
    parser.add_argument("--fps", type=float, default=10.0)
    parser.add_argument("--page", action="store_true", help="answer with an HTML page, not video")
    args = parser.parse_args()
    frames = [p.read_bytes() for p in sorted(args.folder.glob("*.jpg"))]
    if not frames and not args.page:
        raise SystemExit(f"No .jpg files in {args.folder}")
    camera = StandinCamera(frames, args.fps, args.port, args.page).start()
    print(f"Stand-in camera at {camera.url} ({len(frames)} pictures). Ctrl+C stops it.", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        camera.stop()


if __name__ == "__main__":
    main()
