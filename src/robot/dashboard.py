"""A page on this computer showing what the loop sees and decides, with Start and Stop buttons.

It reads the loop's own camera mailbox and event log and never opens a connection of
its own for them: the phone app serves one viewer at a time, and the robot's firmware one
client at a time. Its Start arms the loop for a fresh run, and is offered only while the loop is
disarmed; in live mode that drives the wheels, which the note beside it says. A live loop also
offers Watch beside Start: the same fresh run with nothing sent to the robot, until the next Stop
or fault. It sends
no LED request to the robot. A render thread, apart from the control thread, redraws
at most 10 times a second; page requests only copy what it last made.

Its main dashboard (/hub, and / when asked for by the name harvs.localhost) links to every other
page and is the one place to set the camera and robot addresses: its device form saves them
through phones.PhoneSwap, its Find robot asks the robot's GET /health on this computer's networks,
and its Restart ends the run so that the loop starts again from the profile as saved (run.py).
Its Swap a phone page (/phones) gives the steps for a new hotspot or camera phone and sends
nothing itself.

The live view (/ by address, and /live) also lists the policy's other `observed` values as
readings, and the latest decisions and loop events with how long each lasted.

Boxes come from the policy's `observed` dict: `observed["boxes"]` is a list of
{"label": text, "confidence": 0 to 1, "box": [left, top, right, bottom]}, with the box
in fractions (0 to 1) of the picture as shown here, after `rotate` is applied. A box with
"kind": "held" is an item the robot carries in its scooper, drawn orange and labeled
without a confidence; "kind": "obstacle" is one the robot is steering around, drawn red.
"""
import base64
import io
import json
import itertools
import threading
import urllib.parse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROTATIONS = (0, 90, 180, 270)
MAX_RENDERS_PER_SECOND = 10
MAX_BOXES = 50
FPS_WINDOW_S = 2.0
# Chromium-based browsers resolve every name under .localhost to this computer by themselves, so
# this name needs no hosts file and no administrator.
NAMED_HOST = "harvs.localhost"
LOCAL_NAMES = ("127.0.0.1", "localhost", NAMED_HOST)
PHONE_ACTIONS = ("test-camera", "save-camera", "test-robot", "find-robot", "save-robot", "save-devices")
RUNS = itertools.count(1)  # tells the page that a Restart has brought up a new run
MAX_BODY = 2048
RECENT = 40  # decisions and events kept for the page; consecutive identical decisions count as one
EVENTS_SHOWN = ("arm", "arm_refused", "stop", "fault", "fault_cleared", "resume", "camera_lost", "camera_up")
MAX_READINGS = 12


def upright(jpeg, rotate):
    """The picture as RGB, turned `rotate` degrees clockwise."""
    from PIL import Image  # imported here: the shared loop itself needs only the standard library
    with Image.open(io.BytesIO(jpeg)) as picture:
        picture = picture.convert("RGB")
    if rotate == 0:
        return picture
    # Pillow's ROTATE_90 is counterclockwise, so a clockwise quarter turn is ROTATE_270.
    method = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
              270: Image.Transpose.ROTATE_90}[rotate]
    return picture.transpose(method)


def turn(jpeg, rotate):
    """The picture turned `rotate` degrees clockwise, as JPEG bytes."""
    if rotate == 0:
        return jpeg
    out = io.BytesIO()
    upright(jpeg, rotate).save(out, "JPEG", quality=80)
    return out.getvalue()


def clean_boxes(observed):
    """Boxes safe to draw from whatever the policy put in `observed`; anything else is dropped."""
    boxes = []
    for item in (observed or {}).get("boxes", []) if isinstance(observed, dict) else []:
        try:
            left, top, right, bottom = (min(1.0, max(0.0, float(v))) for v in item["box"])
            box = {"label": str(item["label"])[:40], "confidence": round(float(item["confidence"]), 3),
                   "box": [left, top, right, bottom]}
            if item.get("kind") in ("held", "obstacle"):
                box["kind"] = item["kind"]
            boxes.append(box)
        except (TypeError, ValueError, KeyError):
            continue
        if len(boxes) == MAX_BOXES:
            break
    return boxes


def describe(value):
    """One reading as short text: numbers as logged, a box by its label and confidence."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if value is None:
        return "none"
    if isinstance(value, (int, float)):
        return format(round(value, 4), "g")
    if isinstance(value, dict):
        if "label" in value:
            confidence = value.get("confidence")
            number = isinstance(confidence, (int, float)) and not isinstance(confidence, bool)
            return str(value["label"]) + (" %s" % format(round(confidence, 3), "g") if number else "")
        return ", ".join("%s %s" % (key, describe(item)) for key, item in value.items()
                         if not isinstance(item, (dict, list)))
    if isinstance(value, list):
        return "%d values" % len(value)
    return str(value)


def clean_readings(observed):
    """[name, text] for each value the policy put in `observed` beside its boxes."""
    readings = []
    for key, value in observed.items() if isinstance(observed, dict) else ():
        if key == "boxes":
            continue
        readings.append([str(key)[:24], describe(value)[:80]])
        if len(readings) == MAX_READINGS:
            break
    return readings


class PageServer(ThreadingHTTPServer):
    # On Windows, address reuse lets a second program bind a port already in use, and then the
    # page's Stop could reach the wrong loop. Off, a second start fails with "port in use".
    allow_reuse_address = False


class Dashboard:
    def __init__(self, camera, controller, clock, rotate, port, mode, turner=turn, phones=None, restart=None):
        """`restart`, when given, is what the main dashboard's Restart calls: it must end this run."""
        if rotate not in ROTATIONS:
            raise ValueError("rotate must be one of %s" % ", ".join(map(str, ROTATIONS)))
        if rotate:
            import PIL  # noqa: F401  (fail at start, not at the first frame)
        self._camera, self._controller, self._clock = camera, controller, clock
        self._rotate, self._mode, self._turn = rotate, mode, turner
        self.phones = phones   # a phones.PhoneSwap; None serves no Swap a phone page
        self.restart = restart
        self._run = next(RUNS)
        self._lock = threading.Lock()
        self._move = None      # the newest command line of the event log
        self._recent = deque(maxlen=RECENT)  # [kind, key, first t_s, last t_s, count], oldest first
        self._picture = None   # (frame seq, turned jpeg bytes)
        self._state = {}
        self._samples = deque()
        self._halt = threading.Event()
        self._http = PageServer(("127.0.0.1", port), _Handler)
        self._http.daemon_threads = True
        self._http.dashboard = self
        self.port = self._http.server_address[1]
        self._threads = [threading.Thread(target=self._http.serve_forever, args=(0.1,), daemon=True),
                         threading.Thread(target=self._draw_forever, daemon=True)]

    def start(self):
        self._draw()  # so the first page request already has a state
        for thread in self._threads:
            thread.start()

    def stop(self):
        self._halt.set()
        self._http.shutdown()
        self._http.server_close()
        for thread in self._threads:
            thread.join(5)

    def on_event(self, line):
        if line["event"] == "command":
            key = (line["command"], line["speed"], line["result"] == "sent", str(line["reason"]))
            with self._lock:
                self._move = line
                last = self._recent[-1] if self._recent else None
                if last and last[0] == "move" and last[1] == key:
                    last[3], last[4] = line["t_s"], last[4] + 1
                else:
                    self._recent.append(["move", key, line["t_s"], line["t_s"], 1])
        elif line["event"] in EVENTS_SHOWN:
            with self._lock:
                self._recent.append(["event", (line["event"], line.get("reason")), line["t_s"], line["t_s"], 1])

    def stop_robot(self):
        stopped = self._controller.stop("dashboard stop")
        # The page asks again at once: do not show "armed" until the next render.
        with self._lock:
            self._state = dict(self._state, state=self._controller.state, fault_reason=self._controller.fault_reason)
        return stopped

    def start_robot(self, watch=False):
        """Arms the loop for a fresh run: unlike arm in the console, the policy forgets the item it
        carried. In live mode Start drives the wheels; `watch` (the page's Watch, offered only by a
        loop that can switch) runs it with nothing sent to the robot."""
        can_switch = self._controller.watching is not None
        started, why = self._controller.arm(fresh=True, watch=watch if can_switch or watch else None)
        with self._lock:
            self._state = dict(self._state, state=self._controller.state, fault_reason=self._controller.fault_reason,
                               mode=self._mode_now())
        return {"started": started, "why": why}

    def _mode_now(self):
        # A live loop's run set to watch shows as watch until it stops; stopped, it shows live again,
        # since Start is the button that then drives the wheels.
        if self._controller.watching and self._controller.state != "disarmed":
            return "watch"
        return self._mode

    def phone_action(self, action, body):
        """The answer to one of PHONE_ACTIONS, as a dict for the page."""
        try:
            typed = str(json.loads(body or b"{}").get("address") or "")
        except (ValueError, AttributeError):
            typed = ""
        if action == "test-camera":
            answer = self.phones.test_camera(typed)
            jpeg = answer.pop("jpeg", None)
            if jpeg:
                try:
                    answer["picture"] = base64.b64encode(self._turn(jpeg, self._rotate)).decode("ascii")
                except Exception as error:  # a picture that cannot be turned still proves the address works
                    answer["message"] += " It could not be shown (%s)." % type(error).__name__
            return answer
        if action == "test-robot":
            return self.phones.test_robot(typed)
        if action == "find-robot":
            return self.phones.find_robot()
        if action == "save-devices":
            try:
                fields = json.loads(body or b"{}")
            except ValueError:
                fields = None
            return self.phones.save_devices(fields if isinstance(fields, dict) else {})
        return self.phones.save("camera_url" if action == "save-camera" else "robot_address", typed)

    def snapshot(self):
        with self._lock:
            return self._picture, self._state

    def _draw_forever(self):
        interval = 1.0 / MAX_RENDERS_PER_SECOND
        while not self._halt.wait(interval):
            try:
                self._draw()
            except Exception as error:  # a drawing bug must leave the page up and the loop untouched
                with self._lock:
                    self._state = dict(self._state, render_error=type(error).__name__)

    def _draw(self):
        frame = self._camera.latest()
        now = self._clock()
        self._samples.append((now, frame.seq if frame else None))
        while self._samples and now - self._samples[0][0] > FPS_WINDOW_S:
            self._samples.popleft()
        seqs = [(t, s) for t, s in self._samples if s is not None]
        fps = 0.0
        if len(seqs) >= 2 and seqs[-1][0] > seqs[0][0]:
            fps = (seqs[-1][1] - seqs[0][1]) / (seqs[-1][0] - seqs[0][0])
        with self._lock:
            move = self._move
            recent = [list(entry) for entry in self._recent]
        state = {"mode": self._mode_now(), "can_watch": self._controller.watching is not None,
                 "run": self._run, "can_restart": self.restart is not None,
                 "state": self._controller.state,
                 "fault_reason": self._controller.fault_reason,
                 "reply_misses": self._controller.reply_misses, "rotate": self._rotate,
                 "camera": frame is not None, "frame_seq": frame.seq if frame else None,
                 "frame_age_ms": round((now - frame.t) * 1000) if frame else None,
                 "fps": round(fps, 1), "move": None, "boxes": [], "boxes_frame": None, "render_error": None,
                 "readings": [], "recent": self._recent_for_page(recent, now)}
        if move:
            state["move"] = {"command": move["command"], "speed": move["speed"], "reason": move["reason"],
                             "sent": move["result"] == "sent", "frame_id": move["frame_id"],
                             "frame_age_ms": move["frame_age_ms"], "policy_ms": move.get("policy_ms"),
                             "reply_ms": move["latency_ms"] if move["result"] == "sent" else None,
                             "age_ms": round((now - move["t_s"]) * 1000)}
            state["boxes"] = clean_boxes(move.get("observed"))
            state["boxes_frame"] = move["frame_id"]
            state["readings"] = clean_readings(move.get("observed"))
        picture = self._picture
        if frame is None:
            picture = None
        elif picture is None or picture[0] != frame.seq:
            # The state is complete before this: a picture that cannot be turned must not
            # freeze the state, move and fault beside it. The last good picture stays.
            try:
                picture = (frame.seq, self._turn(frame.jpeg, self._rotate))
            except Exception as error:
                state["render_error"] = type(error).__name__
        with self._lock:
            self._picture, self._state = picture, state

    @staticmethod
    def _recent_for_page(recent, now):
        """Newest first. A decision lasts until the next entry; the newest one until it was last made."""
        shown = []
        for i, (kind, key, first, last, count) in enumerate(recent):
            if kind == "move":
                command, speed, sent, reason = key
                until = recent[i + 1][2] if i + 1 < len(recent) else last
                shown.append({"kind": "move", "command": command, "speed": speed, "sent": sent,
                              "reason": reason[:160], "count": count, "ago_s": round(now - first, 2),
                              "lasted_s": round(until - first, 2)})
            else:
                event, reason = key
                shown.append({"kind": "event", "event": event, "reason": str(reason)[:160] if reason else None,
                              "ago_s": round(now - first, 2)})
        return shown[::-1]


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _reply(self, status, body, kind):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _local(self):
        # A web page elsewhere could aim at this address; only a request that names it counts.
        host = urllib.parse.urlsplit("//" + (self.headers.get("Host") or "")).hostname
        origin = self.headers.get("Origin")
        if host not in LOCAL_NAMES:
            return False
        return origin is None or urllib.parse.urlsplit(origin).hostname in LOCAL_NAMES

    def do_GET(self):
        dashboard = self.server.dashboard
        path = urllib.parse.urlsplit(self.path).path
        if not self._local():
            return self._reply(403, b"local requests only", "text/plain")
        named = urllib.parse.urlsplit("//" + (self.headers.get("Host") or "")).hostname == NAMED_HOST
        if path == "/hub" or (path == "/" and named):
            return self._reply(200, HUB_PAGE.encode("utf-8"), "text/html; charset=utf-8")
        if path in ("/", "/live"):
            return self._reply(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        if dashboard.phones and path == "/phones":
            return self._reply(200, PHONES_PAGE.encode("utf-8"), "text/html; charset=utf-8")
        if dashboard.phones and path == "/phones/state.json":
            return self._reply(200, json.dumps(dashboard.phones.state()).encode("utf-8"), "application/json")
        picture, state = dashboard.snapshot()
        if path == "/state.json":
            return self._reply(200, json.dumps(state).encode("utf-8"), "application/json")
        if path == "/frame.jpg" and picture:
            return self._reply(200, picture[1], "image/jpeg")
        self._reply(404, b"not found", "text/plain")

    def do_POST(self):
        dashboard = self.server.dashboard
        path = urllib.parse.urlsplit(self.path).path
        action = path[len("/phones/"):] if path.startswith("/phones/") else None
        length = int(self.headers.get("Content-Length") or 0)
        # Read before any answer, refusals included: on Windows a socket closed with unread bytes
        # is reset, and the client can lose the answer already sent.
        body = self.rfile.read(min(length, MAX_BODY)) if length else b""
        if not self._local():
            return self._reply(403, b"refused", "text/plain")
        if path not in ("/stop", "/start", "/watch") and not (dashboard.phones and action in PHONE_ACTIONS) \
                and not (path == "/restart" and dashboard.restart):
            return self._reply(404, b"refused", "text/plain")
        if path == "/restart":
            # Answered first: the restart closes this server, and the page waits for the next run.
            self._reply(200, json.dumps({"restarting": True}).encode("utf-8"), "application/json")
            return dashboard.restart()
        if path == "/stop":
            answer = {"stopped": dashboard.stop_robot()}
        elif path in ("/start", "/watch"):
            answer = dashboard.start_robot(watch=path == "/watch")
        else:
            answer = dashboard.phone_action(action, body)
        self._reply(200, json.dumps(answer).encode("utf-8"), "application/json")


def _icon(svg):
    return "data:image/svg+xml," + urllib.parse.quote(svg)


# Each page's tab icon, drawn here so no page needs a file of its own, and told apart by shape and
# color: the live view a green lens, Swap a phone an amber phone, the main dashboard a blue grid.
_TILE = '<rect width="32" height="32" rx="7" fill="#0e1116"/>'
LIVE_ICON = _icon('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">' + _TILE +
                  '<circle cx="16" cy="16" r="9.5" fill="none" stroke="#4ade80" stroke-width="3.5"/>'
                  '<circle cx="16" cy="16" r="3.8" fill="#4ade80"/></svg>')
PHONES_ICON = _icon('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">' + _TILE +
                    '<rect x="9.5" y="4.5" width="13" height="23" rx="3" fill="none" stroke="#f5a524" stroke-width="3"/>'
                    '<circle cx="16" cy="22.5" r="1.8" fill="#f5a524"/></svg>')
HUB_ICON = _icon('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">' + _TILE + '<g fill="#7cc4ff">'
                 '<rect x="6" y="6" width="8.6" height="8.6" rx="2"/><rect x="17.4" y="6" width="8.6" height="8.6" rx="2"/>'
                 '<rect x="6" y="17.4" width="8.6" height="8.6" rx="2"/><rect x="17.4" y="17.4" width="8.6" height="8.6" rx="2"/>'
                 '</g></svg>')

BASE_CSS = """:root{color-scheme:dark;--bg-0:#0e1116;--bg-1:#141922;--bg-2:#1c2430;--line:#252e3b;--fg-1:#e6eaf0;--fg-2:#a7b1bf;
--fg-3:#7f8a9a;--accent:#7cc4ff;--ok:#4ade80;--ok-dim:#123a24;--danger:#ef4444;--danger-dim:#3f1518;--stop:#d42a2a;
--stop-hover:#b51f1f;--pad:16px;--gap:20px;--sans:"Segoe UI Variable Text","Segoe UI",system-ui,-apple-system,sans-serif;
--mono:"Cascadia Mono",ui-monospace,Consolas,monospace}
*{box-sizing:border-box;scrollbar-color:#334155 transparent}
html{background:var(--bg-0)}
body{margin:0;font:14px/1.45 var(--sans);color:var(--fg-1);background:var(--bg-0);font-variant-numeric:tabular-nums}
a{color:var(--accent);text-underline-offset:3px}a:hover{color:#a9d8ff}
::selection{background:#28507a;color:#fff}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}"""

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Live view: HarveyRobot loop</title>
<link rel="icon" href="%LIVE_ICON%">
<style>
%BASE_CSS%
#app{display:grid;gap:var(--gap);padding:var(--pad);grid-template-columns:minmax(0,1fr);grid-template-areas:"bar" "view" "now" "detail";align-items:start}
#bar{grid-area:bar;min-width:0;container-type:inline-size}#view-area{grid-area:view;min-width:0}#now{grid-area:now;min-width:0}#detail{grid-area:detail;min-width:0;container-type:inline-size}
#app[data-layout="narrow"] #bar{position:sticky;top:0;z-index:5;margin:calc(-1 * var(--pad)) calc(-1 * var(--pad)) 0;padding:12px var(--pad);background:var(--bg-0);border-bottom:1px solid var(--line)}
#app[data-layout="narrow"] #view-area{justify-self:center}
#app[data-layout="medium"]{grid-template-columns:var(--view-w) minmax(0,1fr);grid-template-rows:auto 1fr auto;grid-template-areas:"view bar" "view now" "detail detail"}
#app[data-layout="medium"] #view-area{grid-row:1 / span 2}
#app[data-layout="wide"]{height:100dvh;grid-template-columns:var(--view-w) 340px minmax(0,1fr);grid-template-rows:auto minmax(0,1fr);grid-template-areas:"view bar detail" "view now detail"}
#app[data-layout="wide"] #view-area{grid-row:1 / span 2}
#app[data-layout="wide"] #now,#app[data-layout="wide"] #detail{align-self:stretch;overflow:auto;min-height:0}
#app[data-layout="wide"] #detail{border-left:1px solid var(--line);padding-left:var(--gap)}
#view{position:relative;line-height:0;background:#000;width:var(--view-w,360px);height:calc(var(--view-w,360px) / var(--ar,.75));border-radius:6px;overflow:hidden}
#view img{width:100%;height:100%;display:block}
#view img:not([src]){visibility:hidden}
#nopic{position:absolute;inset:0;display:none;place-items:center;font:14px/1.4 var(--sans);color:var(--fg-3)}
#view.empty #nopic{display:grid}
.box{position:absolute;border:2px solid #4ade80;box-sizing:border-box}
.box.old{border-style:dashed;opacity:.6}
.box span{position:absolute;left:0;top:0;background:#4ade80;color:#000;font:12px/1.3 monospace;padding:0 3px;white-space:nowrap}
.box.held{border:3px solid #f59e0b}
.box.held span{background:#f59e0b;top:auto;bottom:100%}
.box.obstacle{border:3px solid #ef4444}
.box.obstacle span{background:#ef4444;color:#fff}
.title{display:flex;align-items:baseline;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:12px}
h1{font-size:15px;font-weight:600;margin:0}
.mode{font-size:12.5px;color:var(--fg-2)}
.mode.watch{color:var(--accent)}
.stateline{display:flex;gap:12px;align-items:stretch}
#state{flex:1;font-size:26px;font-weight:600;line-height:1;padding:14px 14px;border-radius:6px;background:var(--bg-2);color:var(--fg-1);display:flex;align-items:center;gap:10px}
#state::before{content:"";width:10px;height:10px;border-radius:50%;background:var(--fg-3);flex:none}
#state.armed{background:var(--ok-dim);color:#bbf7d0}#state.armed::before{background:var(--ok)}
#state.fault{background:var(--danger-dim);color:#fecaca}#state.fault::before{background:var(--danger)}
#stop{flex:none;min-width:118px;font:600 18px var(--sans);padding:0 22px;background:var(--stop);color:#fff;border:0;border-radius:6px;cursor:pointer;transition:background-color .15s ease-out}
#stop:hover{background:var(--stop-hover)}#stop:active{transform:translateY(1px)}
#start{flex:none;min-width:96px;font:600 18px var(--sans);padding:0 18px;background:#1f7a3d;color:#fff;border:0;border-radius:6px;cursor:pointer}
#start:hover{background:#25904a}#start:active{transform:translateY(1px)}#start:disabled{opacity:.4;cursor:default}
#watch{flex:none;min-width:96px;font:600 18px var(--sans);padding:0 18px;background:var(--bg-2);color:var(--accent);border:1px solid var(--accent);border-radius:6px;cursor:pointer}
#watch:hover{background:#243042}#watch:active{transform:translateY(1px)}#watch:disabled{opacity:.4;cursor:default}#watch[hidden]{display:none}
/* With Watch, the state and three buttons need about 540px in one row; a narrower bar puts the
   state above the buttons. */
@container (max-width:560px){.stateline:has(#watch:not([hidden])){display:grid;grid-template-columns:repeat(3,minmax(0,1fr))}.stateline:has(#watch:not([hidden])) #state{grid-column:1 / -1}.stateline:has(#watch:not([hidden])) button{min-width:0;min-height:52px}}
.alert{font-size:13px;margin-top:8px}.alert:empty{display:none}
#fault{color:#fca5a5}#link,#rerr{color:#fbbf24}
#note{color:var(--fg-3);font-size:12.5px;margin:8px 0 0}#note.warn{color:#b3261e;font-weight:600}
#now{display:flex;flex-direction:column;gap:16px}
.decision{display:grid;grid-template-columns:auto 1fr;gap:6px 14px;margin:0}
.decision dt{color:var(--fg-3);font-size:12.5px;padding-top:2px}
.decision dd{margin:0}
#move{font-weight:600}
.timing{display:grid;grid-template-columns:1fr 1fr;gap:1px;margin:0;background:var(--line);border:1px solid var(--line);border-radius:6px;overflow:hidden}
.timing div{background:var(--bg-1);padding:8px 10px}
.timing div:last-child:nth-child(odd){grid-column:1 / -1}
.timing dt{font-size:12px;color:var(--fg-3)}
.timing dd{margin:2px 0 0;font-size:16px;font-weight:600}
.links{display:flex;flex-wrap:wrap;gap:6px 18px}
.where{margin:0;font-size:12.5px;color:var(--fg-3)}.where:empty{display:none}
.where b{font:12.5px var(--mono);color:var(--fg-2);font-weight:400}
.cols{display:grid;gap:22px;grid-template-columns:minmax(0,1fr);grid-template-areas:"seen" "read" "hist"}
@container (min-width:600px){.cols{grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);grid-template-rows:auto 1fr;grid-template-areas:"seen hist" "read hist";align-items:start}}
@container (min-width:1050px){.cols{grid-template-columns:minmax(0,1fr) minmax(0,.8fr) minmax(0,1.5fr);grid-template-areas:"seen read hist"}}
#seen-panel{grid-area:seen}#read-panel{grid-area:read}#hist-panel{grid-area:hist}
h2{font-size:13px;font-weight:600;color:var(--fg-2);margin:0 0 8px}
h2 .muted{font-weight:400;color:var(--fg-3)}
table{border-collapse:collapse;width:100%}
#boxes td{padding:5px 8px 5px 0;border-top:1px solid var(--line);vertical-align:baseline}
#boxes td.conf{text-align:right;color:var(--fg-2);white-space:nowrap}
#boxes td.kind{color:var(--fg-3);font-size:12.5px;white-space:nowrap}
.sw{display:inline-block;width:10px;height:10px;border-radius:2px;background:#4ade80;margin-right:8px;vertical-align:-1px}
.sw.held{background:#f59e0b}.sw.obstacle{background:#ef4444}
.empty-note{color:var(--fg-3);margin:0;font-size:13px}
#readings{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;margin:0}
#readings dt{color:var(--fg-3);font:12.5px var(--mono)}#readings dd{margin:0;overflow-wrap:anywhere}
#ribbon{position:relative;height:28px;background:var(--bg-2);border-radius:4px;overflow:hidden}
.seg{position:absolute;top:0;bottom:0;box-shadow:inset -1px 0 0 var(--bg-0);display:flex;align-items:center;justify-content:center;font:600 11px var(--sans);color:#0b0f14;overflow:hidden}
.seg.S{background:#334155;color:var(--fg-2)}.seg.F{background:#7cc4ff}.seg.B{background:#c4b5fd}.seg.L{background:#5eead4}.seg.R{background:#f9a8d4}
.seg.unsent{background-image:repeating-linear-gradient(135deg,transparent 0 5px,rgba(14,17,22,.35) 5px 7px)}
.tick{position:absolute;top:0;bottom:0;width:2px;background:var(--fg-2)}
.tick.bad{background:var(--danger)}.tick.good{background:var(--ok)}
.axis{display:flex;justify-content:space-between;font-size:11px;color:var(--fg-3);margin:4px 0 10px}
#history{list-style:none;margin:0;padding:0}
#history li{display:grid;grid-template-columns:4.2em 4.6em 4.4em minmax(0,1fr);gap:10px;padding:5px 0;border-top:1px solid var(--line);font-size:13px;align-items:baseline}
#history .ago{color:var(--fg-3);text-align:right}
#history .cmd{font-weight:600}
#history .cmd i{font-style:normal;display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:6px}
#history .lasted{color:var(--fg-2)}
#history .why{color:var(--fg-1);overflow-wrap:anywhere}
#history li.event .cmd{grid-column:span 2}
#history li.bad .cmd{color:#fca5a5}#history li.good .cmd{color:#86efac}#history li.plain .cmd{color:var(--fg-2)}
.keyline{font-size:11.5px;color:var(--fg-3);margin:8px 0 0}
.keyline i{font-style:normal;display:inline-block;width:8px;height:8px;border-radius:2px;margin:0 4px 0 10px}
.keyline i:first-child{margin-left:0}
</style></head><body>
<main id="app" data-layout="narrow">
<section id="bar" aria-label="Loop state and Stop">
<div class="title"><h1>HarveyRobot loop</h1><span id="mode" class="mode"></span></div>
<div class="stateline"><div id="state">...</div><button id="watch" hidden>Watch</button><button id="start">Start</button><button id="stop">Stop</button></div>
<div id="fault" class="alert"></div><div id="link" class="alert"></div><div id="rerr" class="alert"></div>
<p id="note"></p>
</section>
<section id="view-area" aria-label="Camera">
<div id="view"><img id="pic" alt="newest camera frame, turned upright"><div id="nopic">Waiting for the camera</div></div>
</section>
<section id="now" aria-label="Newest decision">
<dl class="decision">
<dt>Move</dt><dd id="move">none yet</dd>
<dt>Reason</dt><dd id="reason">-</dd>
</dl>
<dl class="timing">
<div><dt>Frames per second</dt><dd id="fps">-</dd></div>
<div><dt>Frame age now</dt><dd id="age">-</dd></div>
<div><dt>Frame age at decision</dt><dd id="dage">-</dd></div>
<div><dt>Policy time</dt><dd id="pol">-</dd></div>
<div><dt>Robot reply time</dt><dd id="reply">-</dd></div>
</dl>
<nav class="links" aria-label="Other pages"><a id="swap" href="/phones" target="_blank">Swap a phone (camera or hotspot)</a><a id="hub" href="/hub">Main dashboard</a></nav>
<p id="where" class="where"></p>
</section>
<section id="detail" aria-label="What the loop sees and did">
<div class="cols">
<section id="seen-panel"><h2>Boxes <span id="boxes-note" class="muted"></span></h2>
<table><tbody id="boxes"></tbody></table><p id="no-boxes" class="empty-note">No boxes in the newest decision.</p>
<p class="keyline"><i style="background:#4ade80"></i>seen <i style="background:#f59e0b"></i>in the scooper <i style="background:#ef4444"></i>in the way</p>
</section>
<section id="read-panel"><h2>Policy readings</h2><dl id="readings"></dl><p id="no-readings" class="empty-note">The newest decision has no readings besides its boxes.</p></section>
<section id="hist-panel"><h2>Recent decisions <span class="muted">newest first</span></h2>
<div id="ribbon" role="img" aria-label="Decisions over the last 30 seconds"></div>
<div class="axis"><span>30 s ago</span><span>now</span></div>
<ol id="history"></ol><p id="no-history" class="empty-note">No decision yet.</p>
<p class="keyline"><i style="background:#7cc4ff"></i>F forward <i style="background:#c4b5fd"></i>B back <i style="background:#5eead4"></i>L left <i style="background:#f9a8d4"></i>R right <i style="background:#334155"></i>S stop. Striped: not sent.</p>
</section>
</div>
</section>
</main>
<script>
const $=id=>document.getElementById(id);
const ms=v=>v==null?"-":v+" ms";
let seq=null;
const app=$("app"),pic=$("pic");
let ar=.75;
// Widths in CSS pixels: the state column, the narrowest useful detail and side columns, page padding and gaps.
const CONTROL=340,DETAIL=300,SIDE=320,PAD=16,GAP=20;
function fit(){
  const W=document.documentElement.clientWidth,H=innerHeight,full=(H-2*PAD)*ar;
  let mode,w;
  if(W>=full+CONTROL+DETAIL+2*PAD+2*GAP){mode="wide";w=full;}
  else if(W>=720){mode="medium";w=Math.min(full,W-2*PAD-GAP-SIDE);}
  else{mode="narrow";w=Math.min(W-2*PAD,(H-210)*ar);}
  app.dataset.layout=mode;app.style.setProperty("--view-w",Math.max(160,Math.floor(w))+"px");app.style.setProperty("--ar",ar);
}
pic.addEventListener("load",()=>{const a=pic.naturalWidth/pic.naturalHeight;if(a&&Math.abs(a-ar)>.01){ar=a;fit();}});
addEventListener("resize",fit);fit();
const NAMES={F:"forward",B:"back",L:"left",R:"right",S:"stop"};
const EVENTS={arm:["Armed","good"],arm_refused:["Arm refused","bad"],stop:["Stopped","plain"],fault:["Fault","bad"],
  fault_cleared:["Fault cleared","good"],resume:["Resumed","good"],camera_lost:["Camera lost","bad"],camera_up:["Camera back","good"]};
const COLORS={F:"#7cc4ff",B:"#c4b5fd",L:"#5eead4",R:"#f9a8d4",S:"#334155"};
const WINDOW_S=30;
const ago=s=>s<10?s.toFixed(1)+" s":s<60?Math.round(s)+" s":Math.floor(s/60)+" min";
const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;};
let drawnHistory=0;
function history(recent){
  const now=performance.now();
  if(now-drawnHistory<250)return;
  drawnHistory=now;
  const list=$("history"),ribbon=$("ribbon");list.replaceChildren();ribbon.replaceChildren();
  $("no-history").hidden=recent.length>0;
  recent.forEach((r,i)=>{
    const li=el("li",r.kind);li.appendChild(el("span","ago",ago(r.ago_s)));
    if(r.kind==="move"){
      const c=el("span","cmd");const sw=el("i");sw.style.background=COLORS[r.command]||"#888";c.append(sw,r.command+(r.speed?" "+r.speed:""));
      c.title=(NAMES[r.command]||r.command)+(r.sent?", sent":", not sent");li.appendChild(c);
      li.appendChild(el("span","lasted",r.lasted_s<.05?"1 tick":r.lasted_s.toFixed(1)+" s"));
      li.lastChild.title=r.count+(r.count===1?" decision":" decisions in a row");
      const newer=i>0?recent[i-1].ago_s:0,x0=Math.max(0,WINDOW_S-r.ago_s),x1=Math.min(WINDOW_S,WINDOW_S-newer);
      if(x1>x0){const s=el("span","seg "+r.command+(r.sent?"":" unsent"),(x1-x0)/WINDOW_S*ribbon.clientWidth>=14?r.command:"");
        s.style.left=x0/WINDOW_S*100+"%";s.style.width=(x1-x0)/WINDOW_S*100+"%";ribbon.appendChild(s);}
    }else{
      const [label,tone]=EVENTS[r.event]||[r.event,"plain"];li.classList.add(tone);li.appendChild(el("span","cmd",label));
      if(r.ago_s<=WINDOW_S){const t=el("span","tick "+tone);t.style.left="calc("+(WINDOW_S-r.ago_s)/WINDOW_S*100+"% - 1px)";t.title=label;ribbon.appendChild(t);}
    }
    li.appendChild(el("span","why",r.kind==="move"?r.reason:(r.reason||"")));
    list.appendChild(li);
  });
}
async function where(){
  try{
    const r=await fetch("/phones/state.json",{cache:"no-store"});if(!r.ok)return;
    const run=(await r.json()).running,cam=(run.camera_url||"").replace("http://","").replace("/video","");
    const p=$("where");p.replaceChildren("Camera ",el("b",null,cam||"none")," · Robot ",el("b",null,run.robot_address?run.robot_address+(run.robot_port&&run.robot_port!==80?":"+run.robot_port:""):"none"));
  }catch(e){}
}
async function tick(){
  try{
    const s=await (await fetch("/state.json",{cache:"no-store"})).json();
    $("mode").textContent=s.mode==="watch"?"Watch: nothing is sent to the robot":"Live";$("mode").className="mode "+s.mode;
    $("state").textContent=s.state||"...";$("state").className=s.state||"";
    $("start").disabled=s.state!=="disarmed";
    $("watch").hidden=!s.can_watch;$("watch").disabled=s.state!=="disarmed";
    const warn=s.mode!=="watch"&&!startWhy;
    $("note").textContent=startWhy||(s.can_watch&&s.state==="disarmed"
      ?"Motor warning: Start drives the wheels. Clear the floor and the cable first. Watch runs on the camera alone: nothing is sent to the robot. Stop always stops either."
      :s.can_watch&&s.mode==="watch"?"Watching: nothing is sent to the robot. Stop always stops it."
      :s.mode==="watch"?"Start runs the loop on the camera alone: nothing is sent to the robot. Stop always stops it."
      :"Motor warning: Start drives the wheels. Clear the floor and the cable first. Stop always stops it.");
    $("note").className=warn?"warn":"";
    $("fault").textContent=s.fault_reason?"Fault: "+s.fault_reason:"";
    $("link").textContent=s.reply_misses?"Robot link: "+s.reply_misses+" late or missing "+(s.reply_misses===1?"reply":"replies")+" in a row. The loop keeps sending the newest decision.":"";
    $("rerr").textContent=s.render_error?"Picture not updating ("+s.render_error+")":"";
    $("fps").textContent=s.fps;$("age").textContent=ms(s.frame_age_ms);
    $("view").classList.toggle("empty",!s.camera);
    if(s.frame_seq!==seq){seq=s.frame_seq;if(seq!=null)$("pic").src="/frame.jpg?n="+seq;else $("pic").removeAttribute("src");}
    const m=s.move;
    $("move").textContent=m?m.command+" at speed "+m.speed+(m.sent?" (sent, ":" (would send, ")+(m.age_ms/1000).toFixed(1)+" s ago)":"none yet";
    $("reason").textContent=m?m.reason:"-";
    $("dage").textContent=m?ms(m.frame_age_ms):"-";
    $("pol").textContent=m?ms(m.policy_ms):"-";
    $("reply").textContent=m?(m.sent?ms(m.reply_ms):"none (not sent)"):"-";
    const view=$("view");view.querySelectorAll(".box").forEach(e=>e.remove());
    const old=s.boxes_frame!==s.frame_seq;
    const name=b=>b.kind==="held"?b.label:b.label+" "+b.confidence;
    $("boxes-note").textContent=s.boxes.length&&old?"from frame "+s.boxes_frame:"";
    const rows=$("boxes");rows.replaceChildren();$("no-boxes").hidden=s.boxes.length>0;
    for(const b of s.boxes){
      const tr=el("tr"),lab=el("td");lab.append(el("i","sw"+(b.kind?" "+b.kind:"")),b.label);
      tr.append(lab,el("td","kind",b.kind==="held"?"in the scooper":b.kind==="obstacle"?"in the way":"seen"),el("td","conf",b.kind==="held"?"":b.confidence));rows.appendChild(tr);
    }
    for(const b of s.boxes){
      const d=document.createElement("div");d.className="box"+(b.kind?" "+b.kind:"")+(old?" old":"");
      d.style.left=b.box[0]*100+"%";d.style.top=b.box[1]*100+"%";
      d.style.width=(b.box[2]-b.box[0])*100+"%";d.style.height=(b.box[3]-b.box[1])*100+"%";
      const t=document.createElement("span");t.textContent=name(b);d.appendChild(t);view.appendChild(d);
    }
    const dl=$("readings");dl.replaceChildren();$("no-readings").hidden=s.readings.length>0;
    for(const [k,v] of s.readings){dl.append(el("dt",null,k),el("dd",null,v));}
    history(s.recent);
  }catch(e){$("state").textContent="page lost the loop";$("state").className="fault";}
}
setInterval(tick,100);
where();
$("stop").onclick=()=>fetch("/stop",{method:"POST"}).then(tick);
let startWhy="";
const begin=path=>()=>fetch(path,{method:"POST"}).then(r=>r.json()).then(a=>{startWhy=a.started?"":"Not started: "+a.why;setTimeout(()=>{startWhy="";},5000);}).then(tick);
$("start").onclick=begin("/start");
$("watch").onclick=begin("/watch");
</script></body></html>
""".replace("%BASE_CSS%", BASE_CSS).replace("%LIVE_ICON%", LIVE_ICON)

HUB_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Main dashboard: HarveyRobot</title>
<link rel="icon" href="%HUB_ICON%">
<style>
%BASE_CSS%
.hub{max-width:1180px;margin:0 auto;padding:28px var(--pad) 40px}
.head{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-start;gap:16px 40px;padding-bottom:20px;border-bottom:1px solid var(--line)}
h1{font-size:24px;font-weight:600;margin:0 0 4px;letter-spacing:-.01em}
.sub{margin:0;color:var(--fg-2);max-width:56ch}
.sub b{font:13px var(--mono);color:var(--fg-1);font-weight:400}
.status{display:grid;grid-template-columns:auto auto;gap:4px 14px;margin:0;font-size:13.5px}
.status dt{color:var(--fg-3)}.status dd{margin:0;font-weight:600}
.status dd.good{color:#86efac}.status dd.bad{color:#fca5a5}
.grid{display:grid;gap:36px;grid-template-columns:minmax(0,1fr);margin-top:24px}
@media (min-width:900px){.grid{grid-template-columns:minmax(0,1.25fr) minmax(0,1fr)}}
h2{font-size:15px;font-weight:600;margin:0 0 4px}
section+section{margin-top:28px}
.hint{color:var(--fg-3);font-size:13px;margin:0 0 6px;max-width:62ch}
.links{list-style:none;margin:0;padding:0}
.links li{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 12px;padding:10px 0;border-top:1px solid var(--line)}
.links li:first-child{border-top:0}
.links a{font-weight:600;font-size:15px}
.links code{grid-column:1;font:12.5px var(--mono);color:var(--fg-3);overflow-wrap:anywhere}
.links .what{grid-column:1;font-size:13px;color:var(--fg-2)}
.links .what.warn{color:#fbbf24}
.links .run{grid-column:2;grid-row:1 / span 2;align-self:center;font-size:12px;color:var(--fg-3);white-space:nowrap}
.links .run::before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--fg-3);margin-right:6px}
.links .run.up{color:#86efac}.links .run.up::before{background:var(--ok)}
.links .run.down::before{background:transparent;box-shadow:inset 0 0 0 1.5px var(--fg-3)}
.device{align-self:start;background:var(--bg-1);border:1px solid var(--line);border-radius:8px;padding:20px}
form{display:grid;grid-template-columns:minmax(0,1fr) 8.5em;gap:12px 12px;margin-top:14px}
label{display:grid;gap:5px;font-size:13px;color:var(--fg-2)}
input,select{font:15px var(--mono);padding:9px 10px;background:var(--bg-0);color:var(--fg-1);border:1px solid #334155;border-radius:6px;width:100%}
input:hover,select:hover{border-color:#475569}
input:focus-visible,select:focus-visible{outline:2px solid var(--accent);outline-offset:0;border-color:transparent}
select{font-family:var(--sans)}
form .rot{grid-column:1}
form button{font:600 15px var(--sans);padding:11px 16px;background:var(--accent);color:#06121f;border:1px solid var(--accent);border-radius:6px;cursor:pointer;transition:background-color .15s ease-out}
form button:hover{background:#a9d8ff}form button:disabled{opacity:.55;cursor:wait}
form button.second{background:transparent;color:var(--accent)}form button.second:hover{background:#16283a}
form #find{grid-column:2;align-self:end;padding:9px 10px}
form .actions{grid-column:1 / -1;display:grid;grid-template-columns:1fr 1fr;gap:12px}
.result{grid-column:1 / -1;margin:0;min-height:1.4em;font-size:13.5px}
.result.ok{color:#86efac}.result.bad{color:#fca5a5}
.now{width:100%;border-collapse:collapse;margin-top:6px;font-size:13px}
.now th{color:var(--fg-3);font-weight:400;text-align:left;padding:5px 12px 5px 0;white-space:nowrap}
.now td{font:12.5px var(--mono);padding:5px 12px 5px 0;border-top:1px solid var(--line);overflow-wrap:anywhere}
.now thead th{border:0}
.now tbody th{border-top:1px solid var(--line)}
.restart{margin:14px 0 0;font-size:13px;color:var(--fg-3)}
.restart code{font:12.5px var(--mono);color:var(--fg-1)}
</style></head><body>
<main class="hub">
<header class="head">
<div><h1>HarveyRobot</h1>
<p class="sub">Main dashboard at <b id="named">http://harvs.localhost:8765/</b>. Bookmark it: these links stay the same when a phone or the hotspot changes.</p></div>
<dl class="status" aria-label="Loop status">
<dt>Loop</dt><dd id="loop">...</dd>
<dt>Camera</dt><dd id="cam">...</dd>
<dt>Robot</dt><dd id="bot">...</dd>
</dl>
</header>
<div class="grid">
<div>
<section><h2>This loop</h2>
<ul class="links">
<li><a href="/live">Live view</a><code data-path="/live">/live</code><span class="what">The camera with its boxes, the newest decision, recent decisions and Stop.</span></li>
<li><a href="/phones">Swap a phone</a><code data-path="/phones">/phones</code><span class="what">Numbered steps for replacing the hotspot phone or the camera phone. The addresses are set here.</span></li>
<li><a href="/frame.jpg">Newest camera frame</a><code data-path="/frame.jpg">/frame.jpg</code><span class="what">One still picture, turned upright, with no boxes.</span></li>
</ul></section>
<section><h2>Robot</h2>
<p class="hint" id="robot-where">Robot address unknown.</p>
<ul class="links">
<li id="drive-row"><a id="drive" href="#">Drive page</a><code id="drive-url">unknown</code><span class="what warn">Its buttons move the motors.</span></li>
<li><a href="http://192.168.4.1/wifi" target="_blank">Wi-Fi setup page</a><code>http://192.168.4.1/wifi</code><span class="what">Opens only while this laptop is on the robot's own HarveyRobot Wi-Fi. Swap a phone, step 4.</span></li>
</ul></section>
<section><h2>Other tools on this laptop</h2>
<p class="hint">Separate programs. Each link works only while its tool runs.</p>
<ul class="links" id="tools">
<li><a href="http://127.0.0.1:8767/" target="_blank">Collect training photos</a><code>http://127.0.0.1:8767/</code><span class="run" data-check="http://127.0.0.1:8767/">checking</span></li>
<li><a href="http://127.0.0.1:8766/" target="_blank">Sorting dashboard</a><code>http://127.0.0.1:8766/</code><span class="run" data-check="http://127.0.0.1:8766/">checking</span></li>
<li><a href="http://127.0.0.1:8768/" target="_blank">Container tracking test</a><code>http://127.0.0.1:8768/</code><span class="run" data-check="http://127.0.0.1:8768/">checking</span></li>
<li><a href="http://127.0.0.1:8769/signs.pdf" target="_blank">All five station signs (PDF)</a><code>http://127.0.0.1:8769/signs.pdf</code><span class="run" data-check="http://127.0.0.1:8769/signs.pdf">checking</span></li>
<li><a href="http://127.0.0.1:8769/tools.pdf" target="_blank">Tools marker 22 (PDF)</a><code>http://127.0.0.1:8769/tools.pdf</code><span class="run" data-check="http://127.0.0.1:8769/tools.pdf">checking</span></li>
</ul></section>
</div>
<section class="device" aria-labelledby="device-title">
<h2 id="device-title">When a device changes</h2>
<p class="hint">Set the camera and robot addresses here. Join the laptop, the camera phone and the robot to the same hotspot. Copy the Wi-Fi IP and port from DroidCam. Find robot fills in the robot's address. Then press Save, and Restart to use them.</p>
<form id="devices">
<label>Camera IPv4<input name="camera" required spellcheck="false" autocomplete="off" placeholder="10.131.59.191"></label>
<label>DroidCam port<input name="camera_port" inputmode="numeric" spellcheck="false" autocomplete="off" placeholder="4747"></label>
<label>Robot IPv4<input name="robot" required spellcheck="false" autocomplete="off" placeholder="10.131.59.242"></label>
<label>HTTP port<input name="robot_port" required inputmode="numeric" spellcheck="false" autocomplete="off" placeholder="80"></label>
<label class="rot">Clockwise rotation<select name="rotate"><option value="0">0°</option><option value="90">90°</option><option value="180">180°</option><option value="270">270°</option></select></label>
<button id="find" type="button" class="second">Find robot</button>
<div class="actions"><button id="save" type="submit">Save</button><button id="restart" type="button" class="second">Restart</button></div>
<p id="result" class="result" role="status"></p>
</form>
<table class="now">
<thead><tr><th></th><th>This loop uses</th><th>Saved for the next start</th></tr></thead>
<tbody>
<tr><th>Camera</th><td id="run-cam">-</td><td id="saved-cam">-</td></tr>
<tr><th>Robot</th><td id="run-bot">-</td><td id="saved-bot">-</td></tr>
<tr><th>Rotation</th><td id="run-rot">-</td><td id="saved-rot">-</td></tr>
</tbody></table>
<p class="restart">The loop keeps what it started with until Restart. Restart stops the robot and starts the loop again in its window, stopped, with the saved settings.</p>
</section>
</div>
</main>
<script>
const $=id=>document.getElementById(id);
const form=$("devices");
for(const c of document.querySelectorAll("code[data-path]"))c.textContent=location.origin+c.dataset.path;
$("named").textContent="http://harvs.localhost:"+(location.port||"80")+"/";
const cam=u=>(u||"").replace("http://","").replace("/video","");
const bot=(a,p)=>a?a+(p&&p!==80?":"+p:""):"none";
const deg=r=>r==null?"-":r+"° clockwise";
async function devices(fill){
  const r=await fetch("/phones/state.json",{cache:"no-store"});
  if(!r.ok){$("result").textContent="This loop has no device settings to show.";form.querySelectorAll("input,select,button").forEach(e=>e.disabled=true);return;}
  const s=await r.json(),run=s.running,saved=s.saved;
  $("run-cam").textContent=cam(run.camera_url)||"none";$("saved-cam").textContent=cam(saved.camera_url)||"none";
  $("run-bot").textContent=bot(run.robot_address,run.robot_port);$("saved-bot").textContent=bot(saved.robot_address,saved.robot_port);
  $("run-rot").textContent=deg(run.rotate);$("saved-rot").textContent=deg(saved.rotate);
  if(s.problem){$("result").textContent=s.problem;$("result").className="result bad";}
  const address=run.robot_address||saved.robot_address,port=run.robot_address?run.robot_port:saved.robot_port;
  if(address){
    const url="http://"+address+(port&&port!==80?":"+port:"")+"/";
    $("drive").href=url;$("drive").target="_blank";$("drive-url").textContent=url;
    $("robot-where").textContent=run.robot_address?"This loop was started with the robot at "+bot(run.robot_address,run.robot_port)+".":"From the saved settings: the loop was started without a robot address.";
  }else{
    $("drive").removeAttribute("href");$("robot-where").textContent="Robot address unknown. Press Find robot under When a device changes.";
  }
  if(fill){
    let host="",port="4747";
    try{const u=new URL(saved.camera_url||run.camera_url);host=u.hostname;port=u.port||"80";}catch(err){}
    form.camera.value=host;form.camera_port.value=port;
    form.robot.value=saved.robot_address||run.robot_address||"";form.robot_port.value=saved.robot_port||run.robot_port||80;
    form.rotate.value=String(saved.rotate??run.rotate??90);
  }
}
async function status(){
  try{
    const s=await (await fetch("/state.json",{cache:"no-store"})).json();
    $("loop").textContent=(s.mode==="watch"?"Watch, ":"Live, ")+(s.state||"...");$("loop").className=s.state==="fault"?"bad":"";
    $("cam").textContent=s.camera?"Live, "+s.fps+" fps":"Waiting for camera";$("cam").className=s.camera?"good":"bad";
    const m=s.move;
    $("bot").textContent=s.mode==="watch"?"Watch: nothing is sent":s.reply_misses?s.reply_misses+" late replies in a row":m&&m.sent?"Reply "+m.reply_ms+" ms":"No move sent yet";
    $("bot").className=s.reply_misses?"bad":"";
  }catch(e){$("loop").textContent="page lost the loop";$("loop").className="bad";}
}
async function check(span){
  try{await fetch(span.dataset.check,{method:"HEAD",mode:"no-cors",cache:"no-store",signal:AbortSignal.timeout(2500)});span.textContent="running";span.className="run up";}
  catch(e){span.textContent="not running";span.className="run down";}
}
const buttons=on=>form.querySelectorAll("button").forEach(b=>b.disabled=!on);
const say=(text,kind)=>{$("result").textContent=text;$("result").className="result"+(kind?" "+kind:"");};
const lost="The loop's page did not answer. Is the loop still running?";
form.addEventListener("submit",async e=>{
  e.preventDefault();
  buttons(false);say("Saving...");
  try{
    const body=Object.fromEntries(new FormData(form));
    const a=await (await fetch("/phones/save-devices",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})).json();
    say(a.ok?"Saved. Press Restart to use them now.":a.message,a.ok?"ok":"bad");await devices(false);
  }catch(err){say(lost,"bad");}
  buttons(true);
});
$("find").onclick=async()=>{
  buttons(false);say("Searching for the robot, about 6 s...");
  try{
    const a=await (await fetch("/phones/find-robot",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"})).json();
    if(a.found&&a.found.length)form.robot.value=a.found[0].address;
    say(a.message,a.ok?"ok":"bad");
  }catch(err){say(lost,"bad");}
  buttons(true);
};
$("restart").onclick=async()=>{
  buttons(false);say("Restarting: the robot stops and the loop starts again with the saved settings...");
  let before=null;
  try{before=(await (await fetch("/state.json",{cache:"no-store"})).json()).run;
    const r=await fetch("/restart",{method:"POST"});if(!r.ok)throw new Error("refused");}
  catch(err){say("This loop cannot restart from the page. Type quit in its window and start it again.","bad");buttons(true);return;}
  for(let i=0;i<60;i++){
    await new Promise(r=>setTimeout(r,500));
    try{const s=await (await fetch("/state.json",{cache:"no-store"})).json();
      if(s.run!==before){await devices(false);say("Restarted, stopped. The loop now uses camera "+$("run-cam").textContent+" and robot "+$("run-bot").textContent+".","ok");buttons(true);return;}}
    catch(err){}
  }
  say("The loop did not come back within 30 s. Look at its window for an error.","bad");buttons(true);
};
devices(true);status();setInterval(status,1000);
document.querySelectorAll("[data-check]").forEach(check);
</script></body></html>
""".replace("%BASE_CSS%", BASE_CSS).replace("%HUB_ICON%", HUB_ICON)

PHONES_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Swap a phone: HarveyRobot loop</title>
<link rel="icon" href="%PHONES_ICON%">
<style>
body{margin:0;font:14px/1.5 system-ui,sans-serif;background:#14161a;color:#e8e8e8;padding:16px 24px;max-width:820px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:26px 0 6px;border-top:1px solid #333;padding-top:16px}
a{color:#93c5fd}code{font-family:monospace;color:#fde68a}
.muted{color:#9aa0a6}.bad{color:#fca5a5}
ol{padding-left:22px}li{margin:6px 0}
table{border-collapse:collapse;margin:8px 0}td,th{padding:3px 12px 3px 0;text-align:left;vertical-align:top}
th{color:#9aa0a6;font-weight:400}td{font-family:monospace}
svg text{fill:#e8e8e8;font:13px system-ui,sans-serif}
</style></head><body>
<h1>Swap a phone</h1>
<div class="muted">Every device joins one Wi-Fi: the hotspot phone's. This page never asks for or shows a Wi-Fi password.</div>
<svg viewBox="0 0 560 120" width="560" role="img" aria-label="The robot, this laptop and the camera phone each join the hotspot phone's Wi-Fi">
<g fill="none" stroke="#6b7280" stroke-width="2"><line x1="140" y1="30" x2="215" y2="60"/><line x1="420" y1="30" x2="345" y2="60"/><line x1="280" y1="80" x2="280" y2="92"/></g>
<rect x="215" y="42" width="130" height="38" rx="6" fill="#14532d" stroke="#4ade80"/><text x="280" y="66" text-anchor="middle">Hotspot phone</text>
<rect x="10" y="10" width="130" height="34" rx="6" fill="#1f2937" stroke="#6b7280"/><text x="75" y="32" text-anchor="middle">HarveyRobot</text>
<rect x="420" y="10" width="130" height="34" rx="6" fill="#1f2937" stroke="#6b7280"/><text x="485" y="32" text-anchor="middle">Camera phone</text>
<rect x="215" y="92" width="130" height="26" rx="6" fill="#1f2937" stroke="#6b7280"/><text x="280" y="110" text-anchor="middle">This laptop</text>
</svg>
<table>
<tr><th></th><th>Camera</th><th>Robot</th></tr>
<tr><th>This loop uses</th><td id="run-cam">-</td><td id="run-bot">-</td></tr>
<tr><th>Saved for the next start</th><td id="saved-cam">-</td><td id="saved-bot">-</td></tr>
</table>
<div id="problem" class="bad"></div>

<h2>Replace the hotspot phone</h2>
<div class="muted">The robot keeps the hotspot's name and password on its own board. You change them on the robot's setup page, which opens only while the robot runs its own HarveyRobot Wi-Fi. If the loop is live, press Stop on the loop page first.</div>
<ol>
<li><b>Turn on the new phone's hotspot.</b> Set it to 2.4 GHz (the robot has no 5 GHz radio; on an iPhone, turn on Maximize Compatibility) and turn mobile data off. Note its Wi-Fi name and password.</li>
<li><b>Make the robot open its own Wi-Fi.</b> Turn the old phone's hotspot off, then switch the robot off and on. After about 20 s, HarveyRobot appears in this laptop's Wi-Fi list (taskbar, bottom right) and the robot's green LED blinks.
<div class="bad">Wrong: no HarveyRobot after a minute means the robot joined the old hotspot again. Check that it is off, then restart the robot.</div></li>
<li><b>Join this laptop to HarveyRobot.</b> Its password is the robot hotspot password set in the firmware's <code>secrets.h</code> when it was flashed. Windows may say "No internet": stay on it. The green LED turns solid. The camera picture stops until step 7.</li>
<li><b>Save the new hotspot on the robot.</b> Open <a href="http://192.168.4.1/wifi" target="_blank">http://192.168.4.1/wifi</a>, type the new hotspot's name and password, and press Save and restart. Right: "Saved. The robot restarts and joins" and the name. The robot keeps both on its board and never shows the password.
<div class="bad">Wrong: "Setup is on the HarveyRobot hotspot." means the robot is on another network: go back to step 2. A page that does not load means this laptop is not on HarveyRobot.</div></li>
<li><b>Join this laptop to the new hotspot.</b> The robot restarts and joins it within about 15 s, and its green LED turns solid.
<div class="bad">Wrong: HarveyRobot appears in the Wi-Fi list again. The name or password was wrong, or the hotspot was off: repeat from step 3.</div></li>
<li><b>Find the robot's new address</b> on the <a href="/hub">main dashboard</a>: press Find robot under When a device changes. It asks every address on this laptop's networks for the robot's status (GET /health, which moves nothing) and takes about 6 s.</li>
<li><b>Move the camera phone to the new hotspot</b>, then type its new address on the <a href="/hub">main dashboard</a>. Its address changes with the hotspot.</li>
<li><b>Press Save, then Restart</b> on the <a href="/hub">main dashboard</a>.</li>
</ol>

<h2>Replace the camera phone</h2>
<ol>
<li>Join the camera phone to the same Wi-Fi as this laptop and open DroidCam on it.</li>
<li>On the <a href="/hub">main dashboard</a>, type the Wi-Fi IP and port DroidCam shows, such as <code>10.131.59.191</code> and <code>4747</code>, under When a device changes.</li>
<li>Press Save, then Restart. Right: the live view shows this phone's picture a few seconds later.
<div class="bad">Wrong: the live view stays on "Waiting for the camera". The phone is on another Wi-Fi, DroidCam is closed, or another viewer has DroidCam open.</div></li>
</ol>

<h2>Restart the loop</h2>
<div>The loop keeps the addresses it started with until Restart on the <a href="/hub">main dashboard</a>. Restart stops the robot and starts the loop again in its window, stopped, with the saved addresses.</div>
<script>
const $=id=>document.getElementById(id);
async function load(){
  const s=await (await fetch("/phones/state.json",{cache:"no-store"})).json();
  $("run-cam").textContent=s.running.camera_url||"none";$("run-bot").textContent=s.running.robot_address||"none";
  $("saved-cam").textContent=s.saved.camera_url||"none";$("saved-bot").textContent=s.saved.robot_address||"none";
  $("problem").textContent=s.problem||"";
}
load();
</script></body></html>
""".replace("%PHONES_ICON%", PHONES_ICON)
