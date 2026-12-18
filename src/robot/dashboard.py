"""A page on this computer showing what the loop sees and decides, with a Stop button.

It reads the loop's own camera mailbox and event log and never opens a connection of
its own: the phone app serves one viewer at a time, and the robot's firmware one
client at a time. It has no arm control (arm stays typed in the console) and no LED or
status request to the robot. A render thread, apart from the control thread, redraws
at most 10 times a second; page requests only copy what it last made.

Boxes come from the policy's `observed` dict: `observed["boxes"]` is a list of
{"label": text, "confidence": 0 to 1, "box": [left, top, right, bottom]}, with the box
in fractions (0 to 1) of the picture as shown here, after `rotate` is applied.
"""
import io
import json
import threading
import urllib.parse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROTATIONS = (0, 90, 180, 270)
MAX_RENDERS_PER_SECOND = 10
MAX_BOXES = 50
FPS_WINDOW_S = 2.0
LOCAL_NAMES = ("127.0.0.1", "localhost")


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
            boxes.append({"label": str(item["label"])[:40], "confidence": round(float(item["confidence"]), 3),
                          "box": [left, top, right, bottom]})
        except (TypeError, ValueError, KeyError):
            continue
        if len(boxes) == MAX_BOXES:
            break
    return boxes


class PageServer(ThreadingHTTPServer):
    # On Windows, address reuse lets a second program bind a port already in use, and then the
    # page's Stop could reach the wrong loop. Off, a second start fails with "port in use".
    allow_reuse_address = False


class Dashboard:
    def __init__(self, camera, controller, clock, rotate, port, mode, turner=turn):
        if rotate not in ROTATIONS:
            raise ValueError("rotate must be one of %s" % ", ".join(map(str, ROTATIONS)))
        if rotate:
            import PIL  # noqa: F401  (fail at start, not at the first frame)
        self._camera, self._controller, self._clock = camera, controller, clock
        self._rotate, self._mode, self._turn = rotate, mode, turner
        self._lock = threading.Lock()
        self._move = None      # the newest command line of the event log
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
            with self._lock:
                self._move = line

    def stop_robot(self):
        stopped = self._controller.stop("dashboard stop")
        # The page asks again at once: do not show "armed" until the next render.
        with self._lock:
            self._state = dict(self._state, state=self._controller.state, fault_reason=self._controller.fault_reason)
        return stopped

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
        state = {"mode": self._mode, "state": self._controller.state,
                 "fault_reason": self._controller.fault_reason,
                 "reply_misses": self._controller.reply_misses, "rotate": self._rotate,
                 "camera": frame is not None, "frame_seq": frame.seq if frame else None,
                 "frame_age_ms": round((now - frame.t) * 1000) if frame else None,
                 "fps": round(fps, 1), "move": None, "boxes": [], "boxes_frame": None, "render_error": None}
        if move:
            state["move"] = {"command": move["command"], "speed": move["speed"], "reason": move["reason"],
                             "sent": move["result"] == "sent", "frame_id": move["frame_id"],
                             "frame_age_ms": move["frame_age_ms"], "policy_ms": move.get("policy_ms"),
                             "reply_ms": move["latency_ms"] if move["result"] == "sent" else None,
                             "age_ms": round((now - move["t_s"]) * 1000)}
            state["boxes"] = clean_boxes(move.get("observed"))
            state["boxes_frame"] = move["frame_id"]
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
        if path == "/":
            return self._reply(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        picture, state = dashboard.snapshot()
        if path == "/state.json":
            return self._reply(200, json.dumps(state).encode("utf-8"), "application/json")
        if path == "/frame.jpg" and picture:
            return self._reply(200, picture[1], "image/jpeg")
        self._reply(404, b"not found", "text/plain")

    def do_POST(self):
        if not self._local() or urllib.parse.urlsplit(self.path).path != "/stop":
            return self._reply(403 if not self._local() else 404, b"refused", "text/plain")
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(min(length, 1024))
        stopped = self.server.dashboard.stop_robot()
        self._reply(200, json.dumps({"stopped": stopped}).encode("utf-8"), "application/json")


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>HarveyRobot loop</title>
<style>
body{margin:0;font:14px system-ui,sans-serif;background:#14161a;color:#e8e8e8;display:flex;gap:16px;padding:16px}
#view{position:relative;line-height:0;background:#000;width:fit-content;height:fit-content;min-height:120px}
#view img{max-height:86vh;max-width:60vw}
.box{position:absolute;border:2px solid #4ade80;box-sizing:border-box}
.box.old{border-style:dashed;opacity:.6}
.box span{position:absolute;left:0;top:0;background:#4ade80;color:#000;font:12px/1.3 monospace;padding:0 3px;white-space:nowrap}
#side{min-width:300px}
h1{font-size:15px;margin:0 0 8px}
#state{font-size:22px;font-weight:600;padding:6px 10px;border-radius:6px;display:inline-block;background:#333}
#state.armed{background:#14532d}#state.fault{background:#7f1d1d}
dl{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;margin:12px 0}
dt{color:#9aa0a6}dd{margin:0;font-family:monospace}
button{font-size:18px;padding:12px 28px;background:#b91c1c;color:#fff;border:0;border-radius:6px;cursor:pointer}
#rerr,#link{color:#fbbf24}
#note{color:#9aa0a6;margin-top:10px;max-width:320px}
</style></head><body>
<div id="view"><img id="pic" alt="newest camera frame, turned upright"></div>
<div id="side">
<h1>HarveyRobot loop <span id="mode"></span></h1>
<div id="state">...</div><div id="fault"></div><div id="link"></div><div id="rerr"></div>
<dl>
<dt>Move</dt><dd id="move">none yet</dd>
<dt>Reason</dt><dd id="reason">-</dd>
<dt>Frames per second</dt><dd id="fps">-</dd>
<dt>Frame age now</dt><dd id="age">-</dd>
<dt>Frame age at decision</dt><dd id="dage">-</dd>
<dt>Policy time</dt><dd id="pol">-</dd>
<dt>Robot reply time</dt><dd id="reply">-</dd>
<dt>Boxes</dt><dd id="boxes">-</dd>
</dl>
<button id="stop">Stop</button>
<div id="note">Arm is typed in the console, never here.</div>
</div>
<script>
const $=id=>document.getElementById(id);
const ms=v=>v==null?"-":v+" ms";
let seq=null;
async function tick(){
  try{
    const s=await (await fetch("/state.json",{cache:"no-store"})).json();
    $("mode").textContent=s.mode==="watch"?"(watch: nothing is sent to the robot)":"(live)";
    $("state").textContent=s.state||"...";$("state").className=s.state||"";
    $("fault").textContent=s.fault_reason?"Fault: "+s.fault_reason:"";
    $("link").textContent=s.reply_misses?"Robot link: "+s.reply_misses+" late or missing "+(s.reply_misses===1?"reply":"replies")+" in a row. The loop keeps sending the newest decision.":"";
    $("rerr").textContent=s.render_error?"Picture not updating ("+s.render_error+")":"";
    $("fps").textContent=s.fps;$("age").textContent=ms(s.frame_age_ms);
    if(s.frame_seq!==seq){seq=s.frame_seq;if(seq!=null)$("pic").src="/frame.jpg?n="+seq;else $("pic").removeAttribute("src");}
    const m=s.move;
    $("move").textContent=m?m.command+" at speed "+m.speed+(m.sent?" (sent, ":" (would send, ")+(m.age_ms/1000).toFixed(1)+" s ago)":"none yet";
    $("reason").textContent=m?m.reason:"-";
    $("dage").textContent=m?ms(m.frame_age_ms):"-";
    $("pol").textContent=m?ms(m.policy_ms):"-";
    $("reply").textContent=m?(m.sent?ms(m.reply_ms):"none (not sent)"):"-";
    const view=$("view");view.querySelectorAll(".box").forEach(e=>e.remove());
    const old=s.boxes_frame!==s.frame_seq;
    $("boxes").textContent=s.boxes.length?s.boxes.map(b=>b.label+" "+b.confidence).join(", ")+(old?" (from frame "+s.boxes_frame+")":""):"none";
    for(const b of s.boxes){
      const d=document.createElement("div");d.className="box"+(old?" old":"");
      d.style.left=b.box[0]*100+"%";d.style.top=b.box[1]*100+"%";
      d.style.width=(b.box[2]-b.box[0])*100+"%";d.style.height=(b.box[3]-b.box[1])*100+"%";
      const t=document.createElement("span");t.textContent=b.label+" "+b.confidence;d.appendChild(t);view.appendChild(d);
    }
  }catch(e){$("state").textContent="page lost the loop";$("state").className="fault";}
}
setInterval(tick,100);
$("stop").onclick=()=>fetch("/stop",{method:"POST"}).then(tick);
</script></body></html>
"""
