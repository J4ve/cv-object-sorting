"""Shows the waste classifier's top guess on a few frames from the robot's phone camera.

Reads the phone camera's MJPEG stream (a series of JPEG pictures over one HTTP connection, as
the DroidCam app serves it), keeps a few frames spaced over a few seconds, turns each from
landscape to portrait with a quarter turn clockwise, classifies each one with the five-class model
in models/, and writes a page showing every frame with its top guess and confidence, which it
then opens. On each frame it also boxes every item that stands out from the floor, picks the
largest, and shows the model's guess for that item alone.

It contacts only the camera address it is given and needs no Internet. It never talks to the
robot board: it refuses the board's hotspot address and the board's /cmd motor route.

Run: python tools/camera-guess/camera_guess.py [--ask | --url URL] [--frames N] [--every SECONDS]
"""
import argparse
import datetime
import html
import socket
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# DroidCam's address on the group's no-internet phone hotspot. The hotspot hands out addresses,
# so it can change; --ask lets a run type the new one.
DEFAULT_URL = "http://10.131.59.191:4747/video"
HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE / "results"
# The last camera address that gave pictures, offered again by --ask on the next run.
SAVED_URL = HERE / "camera-address.txt"
DROIDCAM_PORT = 4747
# The ESP32 robot board's own address on its HarveyRobot hotspot.
ROBOT_BOARD_HOST = "192.168.4.1"
CONNECT_TIMEOUT_S = 5.0  # also the longest silence tolerated mid-stream
FIRST_FRAME_TIMEOUT_S = 10.0
MAX_BUFFER_BYTES = 8 * 1024 * 1024  # a 1280x720 camera frame is about 20 to 70 KB

SOI = b"\xff\xd8\xff"
EOI = b"\xff\xd9"


class CameraError(Exception):
    """The camera could not be read; the message says what was seen."""


def check_camera_url(url: str) -> None:
    """Raises ValueError for anything other than a plain http camera address, and for the
    robot board's address or motor route, so a mistyped URL can never move the robot."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "http" or not parts.hostname:
        raise ValueError(f"{url} is not an http:// camera address.")
    if parts.hostname == ROBOT_BOARD_HOST or parts.path.lower().startswith("/cmd"):
        raise ValueError(
            f"{url} is the robot board, not the camera. This tool only reads the camera."
        )


def camera_url_from_address(typed: str) -> str:
    """Turns what a person copies from DroidCam's screen (an IP address, with or without its
    port, or a whole http:// address) into the camera's stream URL. DroidCam serves its video
    at /video, on port 4747 unless its settings say otherwise. Raises ValueError for text that
    is not an address."""
    text = typed.strip()
    if not text.lower().startswith("http://"):
        text = "http://" + text
    parts = urllib.parse.urlsplit(text)
    if not parts.hostname:
        raise ValueError(f"{typed.strip()!r} is not an IP address.")
    port = parts.port or DROIDCAM_PORT  # .port raises ValueError for a port that is not a number
    path = parts.path if parts.path not in ("", "/") else "/video"
    return urllib.parse.urlunsplit(("http", f"{parts.hostname}:{port}", path, parts.query, ""))


def _jpeg_end(buf: bytearray, start: int) -> int:
    """Index just past the end of the JPEG whose start marker is at `start`; -1 when `buf`
    does not hold all of it yet, -2 when the bytes there are not a JPEG.

    Walks the marker segments by their stated lengths instead of searching for the first
    end marker, because an EXIF thumbnail is a whole JPEG inside a segment and would end the
    frame early. After the start-of-scan header, FF D9 can only be the real end: the
    compressed data stuffs every FF byte with a 00."""
    p = start + 2
    while p + 4 <= len(buf):
        if buf[p] != 0xFF:
            return -2
        marker = buf[p + 1]
        if marker == 0xFF:  # fill byte before a marker
            p += 1
            continue
        if marker == 0xD9:
            return p + 2
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:  # markers without a length
            p += 2
            continue
        length = (buf[p + 2] << 8) | buf[p + 3]
        if marker == 0xDA:
            end = buf.find(EOI, p + 2 + length)
            return -1 if end < 0 else end + 2
        p += 2 + length
    return -1


def _what_came(content_type: str, head: bytes) -> str:
    text = head.decode("latin-1")
    printable = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    shown = f"Content-Type {content_type or 'none'}"
    return f"{shown}, first bytes: {printable[:160]!r}" if printable else shown


def grab_frames(url: str, count: int = 5, every_s: float = 1.0, log=print) -> list:
    """Reads `count` JPEG frames from an MJPEG stream, the first as soon as it arrives and
    each next one `every_s` seconds after the previous one. Reads the stream without pause
    in between, so each kept frame is the camera's newest, not one left waiting in a buffer.
    Returns a list of (seconds after the first frame, JPEG bytes)."""
    check_camera_url(url)
    parts = urllib.parse.urlsplit(url)
    where = f"{parts.hostname}:{parts.port or 80}"
    # An empty proxy table: a system proxy would send a local camera request somewhere else.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, headers={"User-Agent": "HarveyRobotCameraGuess"})
    try:
        response = opener.open(request, timeout=CONNECT_TIMEOUT_S)
    except urllib.error.HTTPError as e:
        raise CameraError(f"The camera at {where} answered HTTP {e.code} {e.reason}, not video.")
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise CameraError(f"Could not reach the camera at {where} ({reason}).")

    frames = []
    with response:
        content_type = response.headers.get("Content-Type", "")
        buf = bytearray()
        head = b""
        started = time.monotonic()
        first_at = None
        while len(frames) < count:
            try:
                chunk = response.read1(65536)
            except (TimeoutError, socket.timeout):
                raise CameraError(
                    f"The camera at {where} sent nothing for {CONNECT_TIMEOUT_S:.0f} s."
                )
            except OSError as e:
                raise CameraError(f"The camera at {where} broke the connection ({e}).")
            if not chunk:
                if first_at is None:
                    raise CameraError(
                        f"The camera at {where} closed the connection without sending a "
                        f"picture. {_what_came(content_type, head)}"
                    )
                raise CameraError(f"The camera at {where} closed the connection.")
            if len(head) < 512:
                head += chunk[: 512 - len(head)]
            buf += chunk
            while len(frames) < count:
                soi = buf.find(SOI)
                if soi < 0:
                    del buf[:-2]  # an SOI may be split across two reads
                    break
                end = _jpeg_end(buf, soi)
                if end == -1:
                    del buf[:soi]
                    break
                if end == -2:
                    del buf[: soi + 2]
                    continue
                jpeg = bytes(buf[soi:end])
                del buf[:end]
                now = time.monotonic()
                if first_at is None:
                    first_at = now
                if now >= first_at + len(frames) * every_s:
                    frames.append((now - first_at, jpeg))
                    log(f"  Got frame {len(frames)} of {count}.")
            if first_at is None and time.monotonic() - started > FIRST_FRAME_TIMEOUT_S:
                raise CameraError(
                    f"The camera at {where} answered but sent no picture in "
                    f"{FIRST_FRAME_TIMEOUT_S:.0f} s. {_what_came(content_type, head)}"
                )
            if len(buf) > MAX_BUFFER_BYTES:
                raise CameraError(f"The camera at {where} sent data that holds no whole picture.")
    return frames


def load_classifier():
    sys.path.insert(0, str(ROOT))
    from src.vision.classifier import WasteClassifier

    return WasteClassifier()


def pick_item(boxes: list):
    """The index of the box with the largest area, or None when there is no box."""
    if not boxes:
        return None
    return max(range(len(boxes)), key=lambda i: (boxes[i][2] - boxes[i][0]) * (boxes[i][3] - boxes[i][1]))


def classify(frames: list, classifier) -> list:
    import cv2
    from PIL import Image

    sys.path.insert(0, str(HERE))
    from item_finder import crop, decode, find_items

    results = []
    for seconds, jpeg in frames:
        # DroidCam sends landscape pictures and the group wants portrait. The turn comes first, so
        # the item finder, the model and the saved frame all use the same portrait picture.
        image = cv2.rotate(decode(jpeg), cv2.ROTATE_90_CLOCKWISE)
        jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()
        guess = classifier.predict(Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB)))
        boxes = find_items(image)
        guesses = []
        for box in boxes:
            item = classifier.predict(Image.fromarray(crop(image, box)))
            guesses.append((item["raw_label"], item["confidence"]))
        results.append(
            {
                "seconds": seconds,
                "jpeg": jpeg,
                "label": guess["raw_label"],
                "confidence": guess["confidence"],
                "boxes": boxes,
                "guesses": guesses,  # (class, confidence) for each box, in the same order
                "picked": pick_item(boxes),
            }
        )
    return results


PICKED_COLOR = "#ff1fa8"  # magenta: stands out on light floor tiles and in the dark
OTHER_COLOR = "#00e5ff"


def _box_style(box) -> str:
    x0, y0, x1, y1 = box
    return f"left:{x0 * 100:.2f}%;top:{y0 * 100:.2f}%;width:{(x1 - x0) * 100:.2f}%;height:{(y1 - y0) * 100:.2f}%"


def _tag(box, text: str) -> str:
    # A tag is up to about a third of a 340-pixel-wide frame, so one on a box that starts in the
    # right third would run past the picture's edge and be cut off; it hangs from the right instead.
    side = " right" if box[0] > 0.65 else ""
    return f'<span class="tag{side}">{text}</span>'


def write_page(results: list, url: str, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    cards = []
    for i, r in enumerate(results, start=1):
        name = f"frame-{i}.jpg"
        (out_dir / name).write_bytes(r["jpeg"])
        tags = [f"{html.escape(cls)} {conf * 100:.1f}%" for cls, conf in r["guesses"]]
        boxes = [
            f'<div class="box other" style="{_box_style(box)}">{_tag(box, tags[j])}</div>'
            for j, box in enumerate(r["boxes"])
            if j != r["picked"]
        ]
        whole = f"Whole frame: {html.escape(r['label'])}, {r['confidence'] * 100:.1f}%"
        if r["picked"] is None:
            label, detail = "No item found", whole
        else:
            label = tags[r["picked"]]
            # Last, so the picked box and its tag sit on top where boxes overlap.
            box = r["boxes"][r["picked"]]
            boxes.append(f'<div class="box picked" style="{_box_style(box)}">{_tag(box, label)}</div>')
            count = len(r["boxes"])
            found = "1 item found" if count == 1 else f"{count} items found, picked the largest"
            detail = f"{found}. {whole}"
        cards.append(
            f"""<figure>
  <div class="frame"><img src="{name}" alt="Camera frame {i}">{''.join(boxes)}</div>
  <figcaption>
    <div class="n">Frame {i}, at {r['seconds']:.1f} s</div>
    <div class="label">{label}</div>
    <div class="conf">{detail}</div>
  </figcaption>
</figure>"""
        )
    taken = out_dir.name
    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Camera guesses {html.escape(taken)}</title>
<style>
body {{ font-family: Segoe UI, Arial, sans-serif; margin: 24px; background: #f4f4f5; color: #18181b; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }}
p {{ margin: 4px 0 16px; color: #52525b; max-width: 1100px; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 16px; }}
figure {{ margin: 0; background: #fff; border-radius: 10px; overflow: hidden; box-shadow: 0 1px 3px #0002; }}
.frame {{ position: relative; }}
img {{ width: 100%; display: block; }}
.box {{ position: absolute; box-sizing: border-box; }}
.other {{ border: 2px solid {OTHER_COLOR}; }}
.picked {{ border: 4px solid {PICKED_COLOR}; }}
.tag {{ position: absolute; left: -4px; top: -4px; font-weight: 600; font-size: 14px;
  padding: 1px 6px; white-space: nowrap; }}
.other .tag {{ left: -2px; top: -2px; background: {OTHER_COLOR}; color: #000; font-size: 12px; }}
.picked .tag {{ background: {PICKED_COLOR}; color: #fff; }}
.box .tag.right {{ left: auto; right: -2px; }}
.key {{ display: inline-block; width: 12px; height: 12px; vertical-align: -1px; margin-right: 4px; }}
figcaption {{ padding: 10px 14px 14px; }}
.n {{ color: #71717a; font-size: 14px; }}
.label {{ font-size: 28px; font-weight: 600; }}
.conf {{ font-size: 15px; color: #3f3f46; }}
</style></head><body>
<h1>Five-class model on each camera frame</h1>
<p>Read from {html.escape(url)} ({html.escape(taken)}).
<span class="key" style="background:{OTHER_COLOR}"></span>Boxes mark each item that stands out
from the floor's color; the bottom middle, where the robot's scoop shows, is not searched. Each
box is labeled with the model's guess for a square cut around that item alone.
<span class="key" style="background:{PICKED_COLOR}"></span>The largest box is the picked item.
The model always answers with
one of its five classes (Cardboard, Glass, Metal, Paper, Plastic), even when the picture shows
none of them.</p>
<div class="grid">
{chr(10).join(cards)}
</div>
</body></html>
"""
    page_path = out_dir / "guesses.html"
    page_path.write_text(page, encoding="utf-8")
    return page_path


class RunLog:
    """Prints each line and keeps it, so a run's screen text can be read after the window is
    closed."""

    def __init__(self):
        self.lines = []

    def say(self, text: str = "") -> None:
        print(text, flush=True)
        self.lines.append(text)

    def keep(self, text: str) -> None:
        self.lines.append(text)


def ask_for_url(default_url: str, log: RunLog) -> str:
    shown = urllib.parse.urlsplit(default_url).netloc
    log.say("Type the IP address DroidCam shows on the phone, then press Enter.")
    prompt = f"Press Enter alone to use {shown}: "
    # Not input(prompt): in a console window input() writes its prompt to stderr, which the
    # launcher sends to a file, so the prompt would never show.
    print(prompt, end="", flush=True)
    typed = sys.stdin.readline().strip()
    log.keep(prompt + typed)
    return camera_url_from_address(typed) if typed else default_url


def run(args, run_dir: Path, log: RunLog) -> int:
    url = args.url
    try:
        if args.ask:
            saved = SAVED_URL.read_text(encoding="utf-8").strip() if SAVED_URL.exists() else ""
            url = ask_for_url(saved or args.url, log)
        check_camera_url(url)
    except ValueError as e:
        log.say(f"STOPPED: {e}")
        return 2

    log.say("Loading the five-class model. This takes up to half a minute...")
    classifier = load_classifier()
    log.say(f"Model ready: {', '.join(classifier.class_names)}.")

    log.say(f"Reading {args.frames} frames from {url}, one every {args.every:g} s...")
    try:
        frames = grab_frames(url, args.frames, args.every, log=log.say)
    except CameraError as e:
        log.say()
        log.say(f"PROBLEM: {e}")
        log.say("Check that the laptop and the camera phone are on the same Wi-Fi, that DroidCam")
        log.say("is open on the phone and shows that address, and that no other window (a")
        log.say("browser tab, the HarveyRobotTest live view) is showing the camera.")
        log.say("No pictures were saved. Run this again once that is fixed.")
        return 1
    if args.ask:
        SAVED_URL.write_text(url + "\n", encoding="utf-8")

    results = classify(frames, classifier)
    log.say()
    log.say("Picked item per frame (the largest of the items found):")
    for i, r in enumerate(results, start=1):
        whole = f"whole frame {r['label']} {r['confidence'] * 100:.1f}%"
        if r["picked"] is None:
            item = "no item found"
        else:
            name, conf = r["guesses"][r["picked"]]
            item = f"{name:<9} {conf * 100:5.1f}%  ({len(r['boxes'])} found)"
        log.say(f"  Frame {i} at {r['seconds']:4.1f} s:  {item:<28}  {whole}")

    page = write_page(results, url, run_dir)
    log.say()
    log.say(f"Saved the frames and this list to {run_dir}")
    if not args.no_open:
        webbrowser.open(page.as_uri())
        log.say("Opened the result page in the browser.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", default=DEFAULT_URL, help=f"camera MJPEG stream (default {DEFAULT_URL})")
    parser.add_argument("--ask", action="store_true",
                        help="ask for the camera's IP address first, offering the last one that worked")
    parser.add_argument("--frames", type=int, default=5, help="how many frames to keep (default 5)")
    parser.add_argument("--every", type=float, default=1.0, help="seconds between kept frames (default 1)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="folder for the result folders")
    parser.add_argument("--no-open", action="store_true", help="write the page without opening it")
    args = parser.parse_args(argv)

    run_dir = args.out / datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    log = RunLog()
    try:
        return run(args, run_dir, log)
    except Exception as e:
        log.say()
        log.say(f"PROBLEM: The program failed: {type(e).__name__}: {e}")
        log.say("No pictures were saved. The details are in run-log.txt in the folder below.")
        log.say(str(run_dir))
        log.keep(traceback.format_exc())
        return 3
    finally:
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "run-log.txt").write_text("\n".join(log.lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
