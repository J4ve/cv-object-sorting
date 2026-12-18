"""Sends a few short timed drive pulses to HarveyRobot and logs what the camera saw before and after.

    python tools/robot-loop/floor_pulses.py --test-id floor-1 --plan F:100:0.30,L:105:0.25,R:105:0.25

A floor test before any camera-driven approach: how far one short pulse at a low speed moves the
robot, and which way and how far a pivot turns it, measured by the target's shift in the picture.
It needs a running watch (`run.py watch`, page on 127.0.0.1) for the camera, and stops at once
when that page's Stop is pressed: the watch then reads disarmed, and nothing more is sent.

The log goes to src/robot/logs beside the run logs, so copy_runs.py copies it off this computer.
The camera snapshots go to a `-frames` folder that copy_runs.py never copies.
"""
import argparse
import datetime
import http.client
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.robot.drive import Esp32Drive, DriveError  # noqa: E402

HEALTH_LIMIT_MS = 180     # a slower health reply means the link is too slow to trust a stop
FRAME_LIMIT_MS = 300      # an older picture means the watch is not seeing what the robot faces
POLL_S = 0.05             # how often a pulse looks for the page's Stop
MAX_PULSE_S = 0.5         # below the firmware's 600 ms watchdog, so one command never outlives it
MAX_SPEED = 160


def get(host, port, path, timeout):
    began = time.monotonic()
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"Connection": "close"})
        reply = conn.getresponse()
        body = reply.read(1 << 20)
        if reply.status != 200:
            raise OSError("HTTP %d from %s" % (reply.status, path))
        return body, round(1000 * (time.monotonic() - began))
    finally:
        conn.close()


def parse_plan(text):
    plan = []
    for part in text.split(","):
        command, speed, seconds = part.split(":")
        speed, seconds = int(speed), float(seconds)
        if command not in ("F", "B", "L", "R") or not 0 < speed <= MAX_SPEED or not 0 < seconds <= MAX_PULSE_S:
            raise argparse.ArgumentTypeError("each pulse is F|B|L|R:speed 1-%d:seconds up to %s"
                                             % (MAX_SPEED, MAX_PULSE_S))
        plan.append((command, speed, seconds))
    return plan


class Run:
    def __init__(self, args):
        self.args = args
        self.began = time.monotonic()
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        logs = Path(args.logs)
        logs.mkdir(parents=True, exist_ok=True)
        self.log_path = logs / ("pulses-%s-%s.jsonl" % (stamp, args.test_id))
        self.frames = logs / ("pulses-%s-%s-frames" % (stamp, args.test_id))
        self.frames.mkdir()
        self.log = self.log_path.open("w", encoding="utf-8")
        self.drive = Esp32Drive(args.robot, args.robot_port, args.timeout_ms / 1000)
        self.n = 0

    def write(self, event, **fields):
        self.n += 1
        line = dict(n=self.n, t_s=round(time.monotonic() - self.began, 3), event=event, **fields)
        self.log.write(json.dumps(line) + "\n")
        self.log.flush()
        print(json.dumps(line), flush=True)
        return line

    def watch_state(self):
        body, ms = get("127.0.0.1", self.args.watch_port, "/state.json", 0.3)
        return json.loads(body), ms

    def armed(self):
        try:
            state, _ = self.watch_state()
        except (OSError, ValueError):
            return False, "watch page did not answer"
        if state.get("state") != "armed":
            return False, "watch is %s (Stop pressed or camera lost)" % state.get("state")
        return True, None

    def look(self, label):
        """The watch's newest decided boxes and a snapshot, once its picture is fresh."""
        state, _ = self.watch_state()
        picture, _ = get("127.0.0.1", self.args.watch_port, "/frame.jpg", 0.5)
        name = "%03d-%s.jpg" % (self.n + 1, label)
        (self.frames / name).write_bytes(picture)
        targets = [b for b in state.get("boxes") or [] if b["label"] == self.args.target]
        target = max(targets, key=lambda b: (b["box"][2] - b["box"][0]) * (b["box"][3] - b["box"][1]),
                     default=None)
        center = None if target is None else round((target["box"][0] + target["box"][2]) / 2, 4)
        return dict(frame=name, frame_seq=state.get("frame_seq"), boxes_frame=state.get("boxes_frame"),
                    frame_age_ms=state.get("frame_age_ms"), target=target, target_center_x=center)

    def preflight(self):
        body, ms = get(self.args.robot, self.args.robot_port, "/health", 0.5)
        if ms > HEALTH_LIMIT_MS or b"joined=yes" not in body:
            return "robot health %d ms: %s" % (ms, body[:80].decode("ascii", "replace"))
        state, _ = self.watch_state()
        age = state.get("frame_age_ms")
        if state.get("state") != "armed" or not state.get("camera") or age is None or age > FRAME_LIMIT_MS:
            return "watch not ready: state=%s camera=%s frame_age_ms=%s" % (
                state.get("state"), state.get("camera"), state.get("frame_age_ms"))
        self.write("health", health_ms=ms, health=body[:120].decode("ascii", "replace"))
        return None

    def stop(self, why, **extra):
        for attempt in range(3):
            began = time.monotonic()
            try:
                self.drive.send("S", 0)
                return self.write("stop", reason=why, reply_ms=round(1000 * (time.monotonic() - began)),
                                  attempt=attempt + 1, **extra)
            except DriveError as error:
                self.write("stop_missed", reason=str(error), attempt=attempt + 1)
        return None

    def pulse(self, command, speed, seconds):
        began = time.monotonic()
        try:
            self.drive.send(command, speed)
            sent = self.write("pulse", command=command, speed=speed, seconds=seconds,
                              reply_ms=round(1000 * (time.monotonic() - began)))
        except DriveError as error:
            self.write("pulse_missed", command=command, speed=speed, reason=str(error))
            self.stop("pulse reply missing")
            return "no reply to the pulse"
        # The stop is sent whatever happens here: a Stop on the page only makes it sooner.
        why = None
        try:
            while time.monotonic() - began < seconds:
                ok, why = self.armed()
                if not ok:
                    break
                time.sleep(min(POLL_S, max(0.0, seconds - (time.monotonic() - began))))
        finally:
            line = self.stop(why or "pulse ended", after_pulse_ms=round(1000 * (time.monotonic() - began)))
        return why if line is not None else "no reply to stop"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--plan", type=parse_plan, required=True,
                        help="comma-separated pulses, each command:speed:seconds, such as F:100:0.30")
    parser.add_argument("--test-id", required=True)
    parser.add_argument("--pause", type=float, default=3.0, help="seconds between pulses")
    parser.add_argument("--settle", type=float, default=1.2,
                        help="seconds after a stop before the after picture, for the robot to come to rest")
    parser.add_argument("--target", default="cup", help="detector label whose shift is measured")
    parser.add_argument("--robot", default="10.131.59.242")
    parser.add_argument("--robot-port", type=int, default=80)
    parser.add_argument("--timeout-ms", type=int, default=200)
    parser.add_argument("--watch-port", type=int, default=8765)
    parser.add_argument("--logs", default=str(ROOT / "src" / "robot" / "logs"))
    args = parser.parse_args(argv)

    run = Run(args)
    run.write("session", mode="floor-pulses", test_id=args.test_id, plan=args.plan, pause_s=args.pause,
              target=args.target, frames=str(run.frames),
              started_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"))
    outcome = "pass"
    try:
        for index, (command, speed, seconds) in enumerate(args.plan):
            if index:
                time.sleep(args.pause)
            ok, why = run.armed()
            problem = why if not ok else run.preflight()
            if problem:
                run.write("no_motion", reason=problem)
                outcome = "aborted"
                break
            run.write("before", pulse=index + 1, **run.look("%d%s-before" % (index + 1, command)))
            problem = run.pulse(command, speed, seconds)
            time.sleep(args.settle)
            run.write("after", pulse=index + 1, **run.look("%d%s-after" % (index + 1, command)))
            if problem:
                run.write("aborted", reason=problem)
                outcome = "aborted"
                break
    except KeyboardInterrupt:
        outcome = "aborted"
    finally:
        run.stop("leaving")
        run.write("outcome", outcome=outcome)
        run.log.close()
    print("Log: %s" % run.log_path)
    return 0 if outcome == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
