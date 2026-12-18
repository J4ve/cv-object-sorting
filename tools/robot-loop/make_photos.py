"""Makes a documentation folder for one robot loop run: a video of what the camera saw, with the
loop's boxes and moves drawn on it, and a picture of each key moment of the run.

    python tools/robot-loop/make_photos.py src/robot/logs/<test id>.jsonl [--out FOLDER]
    python tools/robot-loop/make_photos.py --latest [--root FOLDER] [--out FOLDER]

It reads the run's log and its `<log stem>-frames` folder (every frame the loop decided from, which
run.py records unless started with --no-record) and writes `<out>/<test id> <start time>/`:

    video.mp4        every recorded frame at the pace it came, upright and drawn like the run's
                     pictures; a pause longer than MAX_GAP_S (camera off, loop disarmed) is cut short
    NN <moment>.jpg  the frame of each key moment the run reached (MOMENTS), in run order
    moments.csv      each moment's picture, log line and time

`--latest` takes the newest log in `src/robot/logs` under the root. The out folder defaults to
"HarveyRobot test photos" on this computer's desktop. Nothing here copies the folder anywhere:
camera frames stay on this computer.
"""
import argparse
import csv
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.robot.pictures import draw  # noqa: E402

LOGS = Path("src") / "robot" / "logs"
FPS = 10
MAX_GAP_S = 1.0
# Every video frame gets the same size, so the camera picture sits at the bottom and the text strip,
# whose height changes with the number of lines, has room above it.
VIDEO_SIZE = (360, 840)


# The sorting mission tags each reason with its leg; the go-to-item and go-to-sign policies run alone
# do not, so their run's policy names the leg of every line.
UNTAGGED = {"src.robot.goto_item:policy": "item", "src.robot.goto_sign:policy": "container"}


def _leg(line, untagged):
    for leg in ("item", "container"):
        if line["reason"].endswith("[%s]" % leg):
            return leg
    return untagged


def _target(line):
    return bool((line.get("observed") or {}).get("target"))


def _kind(line, kind):
    return any(box.get("kind") == kind for box in (line.get("observed") or {}).get("boxes", []))


MOMENTS = (
    ("item found", lambda line, leg: leg == "item" and _target(line)),
    ("item reached", lambda line, leg: leg == "item" and line["reason"].startswith("arrived")),
    ("item in the scooper", lambda line, leg: _kind(line, "held")),
    ("sign found", lambda line, leg: leg == "container" and _target(line)),
    ("sign reached", lambda line, leg: leg == "container" and line["reason"].startswith("arrived")),
    ("item taken out", lambda line, leg: line["reason"].startswith("done:")),
)


def key_moments(lines, policy=None):
    """(name, line) for the first command line of each moment the run reached, in run order. Moments
    first reached on one line share it, named together, such as an item found already close enough.
    Each object the robot steers around is a moment of its own, named by its red box's label, such as
    "bottle in the way" or "bottle hiding sign 20"."""
    found = {}
    for line in lines:
        if line.get("event") != "command":
            continue
        leg = _leg(line, UNTAGGED.get(policy))
        for name, test in MOMENTS:
            if name not in found and test(line, leg):
                found[name] = line
        for box in (line.get("observed") or {}).get("boxes", []):
            if box.get("kind") == "obstacle" and str(box.get("label")) not in found:
                found[str(box.get("label"))] = line
    shared = {}
    for name, line in found.items():
        shared.setdefault(line["n"], (line, []))[1].append(name)
    return [(" + ".join(names), line) for _, (line, names) in sorted(shared.items())]


def read_run(log):
    log = Path(log)
    lines = [json.loads(text) for text in log.read_text(encoding="utf-8").splitlines() if text.strip()]
    frames = log.with_name(log.stem + "-frames")
    if not (frames / "frames.csv").exists():
        raise SystemExit("No recorded frames for this run: %s is missing" % (frames / "frames.csv"))
    with open(frames / "frames.csv", encoding="utf-8") as source:
        rows = list(csv.DictReader(source))
    description = json.loads((frames / "run.json").read_text(encoding="utf-8"))
    return lines, frames, rows, description


def start_time(lines):
    for line in lines:
        if line.get("utc"):
            return datetime.datetime.fromisoformat(line["utc"]).astimezone()
    return datetime.datetime.now().astimezone()


def _video_frame(picture):
    """The drawn picture on a canvas of VIDEO_SIZE, camera picture at the bottom, as a BGR array."""
    import cv2
    import numpy
    canvas = numpy.zeros((VIDEO_SIZE[1], VIDEO_SIZE[0], 3), numpy.uint8)
    image = cv2.imdecode(numpy.frombuffer(picture, numpy.uint8), cv2.IMREAD_COLOR)
    height, width = image.shape[:2]
    image = image[max(0, height - VIDEO_SIZE[1]):, :VIDEO_SIZE[0]]
    canvas[VIDEO_SIZE[1] - image.shape[0]:, :image.shape[1]] = image
    return canvas


def _writer(path):
    import cv2
    # H.264 plays in a browser and on most phones. The pip OpenCV's own FFmpeg cannot write it (it lacks
    # the OpenH264 library), but Windows Media Foundation can; elsewhere MPEG-4 part 2 is the fallback.
    for backend, codec in ((cv2.CAP_MSMF, "avc1"), (cv2.CAP_FFMPEG, "mp4v")):
        writer = cv2.VideoWriter(str(path), backend, cv2.VideoWriter_fourcc(*codec), FPS, VIDEO_SIZE)
        if writer.isOpened():
            return writer, codec
        writer.release()
    raise SystemExit("OpenCV could not open a video writer for %s" % path)


def make_folder(log, out):
    lines, frames, rows, description = read_run(log)
    rotate = description["profile"]["rotate"]
    by_n = {line["n"]: line for line in lines if line.get("event") == "command"}
    rows = [row for row in rows if int(row["n"]) in by_n]
    test_id = description.get("test_id") or Path(log).stem
    folder = Path(out) / ("%s %s" % (test_id, start_time(lines).strftime("%Y-%m-%d %H%M")))
    folder.mkdir(parents=True, exist_ok=True)

    moments = []
    by_frame = {int(row["n"]): row for row in rows}
    for index, (name, line) in enumerate((pair for pair in key_moments(lines, description.get("policy")) if pair[1]["n"] in by_frame), 1):
        row = by_frame[line["n"]]
        file = "%02d %s.jpg" % (index, name)
        (folder / file).write_bytes(draw((frames / row["file"]).read_bytes(), line, rotate))
        moments.append({"moment": name, "picture": file, "log_line": line["n"],
                        "time": datetime.datetime.fromisoformat(line["utc"]).astimezone().strftime("%H:%M:%S")})
    with open(folder / "moments.csv", "w", newline="", encoding="utf-8") as sink:
        writer = csv.DictWriter(sink, ["moment", "picture", "log_line", "time"])
        writer.writeheader()
        writer.writerows(moments)

    video, codec = _writer(folder / "video.mp4")
    written, elapsed = 0, 0.0
    for index, row in enumerate(rows):
        t = float(row["t_s"])
        following = float(rows[index + 1]["t_s"]) if index + 1 < len(rows) else t + 1.0 / FPS
        # Each frame shows until the next one came, but a pause shows for at most MAX_GAP_S; a frame
        # shorter than one video frame may show not at all, so the video keeps real time.
        elapsed += min(max(following - t, 0.0), MAX_GAP_S)
        if written >= round(elapsed * FPS):
            continue
        image = _video_frame(draw((frames / row["file"]).read_bytes(), by_n[int(row["n"])], rotate))
        while written < round(elapsed * FPS):
            video.write(image)
            written += 1
    video.release()
    return folder, moments, written, codec


def newest_log(root):
    logs = sorted((Path(root) / LOGS).glob("*.jsonl"), key=lambda path: path.stat().st_mtime)
    if not logs:
        raise SystemExit("No run logs in %s" % (Path(root) / LOGS))
    return logs[-1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("log", nargs="?", help="a run's .jsonl log")
    parser.add_argument("--latest", action="store_true", help="the newest log under the root")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--out", default=str(Path.home() / "Desktop" / "HarveyRobot test photos"))
    args = parser.parse_args(argv)
    if bool(args.log) == args.latest:
        parser.error("give a log or --latest")
    log = newest_log(args.root) if args.latest else Path(args.log)
    folder, moments, written, codec = make_folder(log, args.out)
    print("Test photos for %s: %s" % (log.stem, folder))
    print("  video.mp4: %d frames at %d a second (%s)" % (written, FPS, codec))
    for moment in moments:
        print("  %s  %s, log line %d" % (moment["picture"], moment["time"], moment["log_line"]))
    if not moments:
        print("  no key moment was reached in this run")


if __name__ == "__main__":
    main()
