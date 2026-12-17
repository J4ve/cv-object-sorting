"""Newest-frame camera input: an MJPEG stream (live) or a folder of frames (replay).

Only the newest frame is kept, so a slow consumer never works through a backlog.
MJPEG carries no capture time: a frame's time is when it arrived on this computer, and
a delay inside the phone or the network cannot be seen from here.
"""
import csv
import http.client
import threading
import urllib.parse
from dataclasses import dataclass
from pathlib import Path

MAX_BUFFER = 4 * 1024 * 1024
RECONNECT_S = 0.5
SOCKET_TIMEOUT_S = 2.0


@dataclass(frozen=True)
class Frame:
    seq: int
    t: float
    jpeg: bytes
    # Arrival time of the first frame with these exact bytes. A real sensor's noise makes
    # consecutive JPEGs differ, so a long run of identical ones means a frozen picture.
    unchanged_since: float


class LatestFrame:
    """A one-slot mailbox: put() overwrites, latest() never waits."""

    def __init__(self):
        self._lock = threading.Lock()
        self._frame = None
        self._seq = 0

    def put(self, jpeg, t):
        with self._lock:
            old = self._frame
            same = old is not None and old.jpeg == jpeg
            self._seq += 1
            self._frame = Frame(self._seq, t, jpeg, old.unchanged_since if same else t)

    def drop(self):
        """Forgets the frame of a lost stream, so nothing acts on it or arms with it."""
        with self._lock:
            self._frame = None

    def latest(self):
        with self._lock:
            return self._frame


def _jpeg_end(buf, start):
    """Index just past the picture that starts at `start`, None if it is incomplete,
    or -1 if what starts there is not a picture."""
    p = start + 2
    # Skip header segments by their length: an EXIF thumbnail inside one has its own end marker.
    while p + 2 <= len(buf):
        if buf[p] != 0xFF:
            return -1
        marker = buf[p + 1]
        if marker == 0xFF:  # a fill byte, allowed before any marker
            p += 1
        elif marker == 0x01 or 0xD0 <= marker <= 0xD7:  # markers with no length
            p += 2
        elif marker in (0x00, 0xD8, 0xD9):
            return -1
        else:
            if p + 4 > len(buf):
                return None
            length = int.from_bytes(buf[p + 2:p + 4], "big")
            if length < 2:
                return -1
            p += 2 + length
            if marker == 0xDA:  # picture data follows, up to the end marker
                end = buf.find(b"\xff\xd9", p)
                return None if end < 0 else end + 2
    return None


class JpegSplitter:
    """Cuts whole JPEG pictures out of a byte stream, ignoring whatever lies between them."""

    def __init__(self):
        self._buf = bytearray()

    def feed(self, data):
        self._buf += data
        pictures = []
        while True:
            start = self._buf.find(b"\xff\xd8\xff")
            if start < 0:
                del self._buf[:-2]
                break
            end = _jpeg_end(self._buf, start)
            if end is None:
                del self._buf[:start]
                break
            if end < 0:
                del self._buf[:start + 2]
                continue
            pictures.append(bytes(self._buf[start:end]))
            del self._buf[:end]
        if len(self._buf) > MAX_BUFFER:
            self._buf.clear()
        return pictures


class MjpegReader(threading.Thread):
    """Drains the camera stream into a LatestFrame, reconnecting until stopped."""

    def __init__(self, url, mailbox, clock, on_link):
        super().__init__(daemon=True)
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "http" or not parts.hostname or parts.username or parts.password:
            raise ValueError("camera_url must be a plain http:// address without a user name or password")
        self._host, self._port = parts.hostname, parts.port or 80
        self._path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        self._mailbox = mailbox
        self._clock = clock
        self._on_link = on_link
        self._halt = threading.Event()

    def stop(self):
        self._halt.set()

    def run(self):
        connected = None
        while not self._halt.is_set():
            conn = http.client.HTTPConnection(self._host, self._port, timeout=SOCKET_TIMEOUT_S)
            response = None
            why = "stream closed"
            try:
                conn.request("GET", self._path)
                response = conn.getresponse()
                if response.status != 200:
                    raise http.client.HTTPException("HTTP %d" % response.status)
                splitter = JpegSplitter()
                while not self._halt.is_set():
                    chunk = response.read1(65536)
                    if not chunk:
                        break
                    for jpeg in splitter.feed(chunk):
                        self._mailbox.put(jpeg, self._clock())
                        if connected is not True:
                            connected = True
                            self._on_link(True, "first frame")
            except (OSError, http.client.HTTPException) as error:
                why = type(error).__name__
            finally:
                # A response that ends with its connection takes over the socket, so conn.close()
                # alone leaves it open. The phone serves one viewer and would answer the
                # reconnect "busy" until that socket closes.
                if response is not None:
                    response.close()
                conn.close()
            if connected is not False and not self._halt.is_set():
                connected = False
                self._mailbox.drop()
                self._on_link(False, why)
            self._halt.wait(RECONNECT_S)


def load_recording(folder, fps):
    """[(seconds, jpeg), ...] from a folder of .jpg files.

    frames.csv (columns file, t_s) gives each frame's time, so a real gap stays a gap.
    Without it the files are taken in name order, `fps` per second.
    """
    folder = Path(folder)
    index = folder / "frames.csv"
    if index.exists():
        with open(index, newline="", encoding="utf-8") as handle:
            rows = [(float(row["t_s"]), row["file"]) for row in csv.DictReader(handle)]
    else:
        names = sorted(p.name for p in folder.iterdir() if p.suffix.lower() in (".jpg", ".jpeg"))
        rows = [(i / fps, name) for i, name in enumerate(names)]
    if not rows:
        raise ValueError("no frames in %s" % folder)
    if any(later[0] < earlier[0] for earlier, later in zip(rows, rows[1:])):
        raise ValueError("frames.csv times must not go backwards")
    return [(t, (folder / name).read_bytes()) for t, name in rows]
