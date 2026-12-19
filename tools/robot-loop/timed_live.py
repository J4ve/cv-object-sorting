"""Runs one time-limited live run of the loop: arms once, stops and leaves after --max-s.

    python tools/robot-loop/timed_live.py --max-s 20 --beep-on-arrival -- \
        --profile profile-floor.json --policy src.robot.goto_item:policy --test-id floor-2

Everything after `--` goes to `run.py live`. This wrapper types `arm` once the loop is ready, and
`stop` then `quit` when the time is up, so a floor test cannot run on unattended. It never types
arm again: after a Stop on the page, or a fault, the run stays stopped until the time is up, except
that the loop resumes by itself after a camera pause shorter than the profile's resume_ms. With
--beep-on-arrival it asks the robot to beep once, the first time the policy reports arrival.
"""
import argparse
import datetime
import http.client
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "src" / "robot" / "run.py"


def beep(address, port):
    conn = http.client.HTTPConnection(address, port, timeout=1.0)
    try:
        conn.request("GET", "/beep", headers={"Connection": "close"})
        return conn.getresponse().status
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--max-s", type=float, required=True, help="seconds from arm to stop")
    parser.add_argument("--beep-on-arrival", action="store_true")
    parser.add_argument("--logs", default=str(ROOT / "src" / "robot" / "logs"))
    parser.add_argument("live", nargs=argparse.REMAINDER, help="-- then the arguments of run.py live")
    args = parser.parse_args(argv)
    passed = args.live[1:] if args.live[:1] == ["--"] else args.live
    if not 0 < args.max_s <= 120:
        parser.error("--max-s is 1 to 120")
    if "--log" in passed or "--profile" not in passed:
        parser.error("give --profile and leave --log to this wrapper")
    profile = json.loads(Path(passed[passed.index("--profile") + 1]).read_text(encoding="utf-8-sig"))
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    log = Path(args.logs) / ("live-%s.jsonl" % stamp)
    log.parent.mkdir(parents=True, exist_ok=True)

    child = subprocess.Popen([sys.executable, str(RUN), "live", "--log", str(log)] + passed,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, bufsize=1, cwd=str(ROOT))
    prompt, picture, answered = threading.Event(), threading.Event(), threading.Event()
    arm_result = []

    def relay():
        for line in child.stdout:
            print(line, end="", flush=True)
            if line.startswith("Disarmed."):
                prompt.set()
            elif line.startswith("camera_up "):
                picture.set()
            elif line.startswith(("arm ", "arm_refused ")):
                arm_result.append(line.split(" ", 1)[0])
                answered.set()
        for event in (prompt, picture, answered):
            event.set()

    threading.Thread(target=relay, daemon=True).start()

    def say(word):
        if child.poll() is None:
            child.stdin.write(word + "\n")
            child.stdin.flush()

    try:
        # Loading the detector can take a while on a cold start, and the loop refuses to arm
        # before its first picture, so both are waited for.
        if not (prompt.wait(120) and picture.wait(30)) or child.poll() is not None:
            print("timed_live: the loop did not get ready; nothing armed", flush=True)
            return 2
        say("arm")
        if not answered.wait(5) or arm_result[:1] != ["arm"]:
            print("timed_live: arm was not accepted; leaving", flush=True)
            return 2
        armed_at = time.monotonic()
        print("timed_live: armed, stopping in %.0f s" % args.max_s, flush=True)
        beeped = not args.beep_on_arrival
        seen = 0
        while time.monotonic() - armed_at < args.max_s and child.poll() is None:
            time.sleep(0.1)
            if beeped or not log.exists():
                continue
            lines = log.read_text(encoding="utf-8").splitlines()
            for text in lines[seen:]:
                try:
                    line = json.loads(text)
                except ValueError:
                    break  # a line still being written; read it again next time
                seen += 1
                if line.get("event") == "command" and str(line.get("reason", "")).startswith("arrived"):
                    try:
                        status = beep(profile["robot_address"], profile.get("robot_port", 80))
                        print("timed_live: arrived, beep answered HTTP %s" % status, flush=True)
                    except OSError as error:
                        print("timed_live: arrived, beep failed: %s" % type(error).__name__, flush=True)
                    beeped = True
                    break
    finally:
        say("stop")
        say("quit")
        try:
            child.wait(30)
        except subprocess.TimeoutExpired:
            child.kill()
    print("timed_live: log %s" % log, flush=True)
    return child.returncode


if __name__ == "__main__":
    sys.exit(main())
