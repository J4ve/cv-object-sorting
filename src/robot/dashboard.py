"""A page on this computer showing what the loop sees and decides, with a Stop button.

It reads the loop's own camera mailbox and event log and never opens a connection of
its own for them: the phone app serves one viewer at a time, and the robot's firmware one
client at a time. It has no arm control (arm stays typed in the console) and no LED
request to the robot. A render thread, apart from the control thread, redraws
at most 10 times a second; page requests only copy what it last made.

Its Swap a phone page (/phones, see phones.py) connects only when a button there is
pressed: to a typed camera address, or to the robot's GET /health.

Boxes come from the policy's `observed` dict: `observed["boxes"]` is a list of
{"label": text, "confidence": 0 to 1, "box": [left, top, right, bottom]}, with the box
in fractions (0 to 1) of the picture as shown here, after `rotate` is applied. A box with
"kind": "held" is an item the robot carries in its scooper, drawn orange and labeled
without a confidence; "kind": "obstacle" is one the robot is steering around, drawn red.
"""
import base64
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
PHONE_ACTIONS = ("test-camera", "save-camera", "test-robot", "find-robot", "save-robot")
MAX_BODY = 2048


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


class PageServer(ThreadingHTTPServer):
    # On Windows, address reuse lets a second program bind a port already in use, and then the
    # page's Stop could reach the wrong loop. Off, a second start fails with "port in use".
    allow_reuse_address = False


class Dashboard:
    def __init__(self, camera, controller, clock, rotate, port, mode, turner=turn, phones=None):
        if rotate not in ROTATIONS:
            raise ValueError("rotate must be one of %s" % ", ".join(map(str, ROTATIONS)))
        if rotate:
            import PIL  # noqa: F401  (fail at start, not at the first frame)
        self._camera, self._controller, self._clock = camera, controller, clock
        self._rotate, self._mode, self._turn = rotate, mode, turner
        self.phones = phones   # a phones.PhoneSwap; None serves no Swap a phone page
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
        if path != "/stop" and not (dashboard.phones and action in PHONE_ACTIONS):
            return self._reply(404, b"refused", "text/plain")
        if path == "/stop":
            answer = {"stopped": dashboard.stop_robot()}
        else:
            answer = dashboard.phone_action(action, body)
        self._reply(200, json.dumps(answer).encode("utf-8"), "application/json")


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>HarveyRobot loop</title>
<style>
body{margin:0;font:14px system-ui,sans-serif;background:#14161a;color:#e8e8e8;display:flex;gap:16px;padding:16px}
#view{position:relative;line-height:0;background:#000;width:fit-content;height:fit-content;min-height:120px}
#view img{max-height:86vh;max-width:60vw}
.box{position:absolute;border:2px solid #4ade80;box-sizing:border-box}
.box.old{border-style:dashed;opacity:.6}
.box span{position:absolute;left:0;top:0;background:#4ade80;color:#000;font:12px/1.3 monospace;padding:0 3px;white-space:nowrap}
.box.held{border:3px solid #f59e0b}
.box.held span{background:#f59e0b;top:auto;bottom:100%}
.box.obstacle{border:3px solid #ef4444}
.box.obstacle span{background:#ef4444;color:#fff}
#side{min-width:300px}
h1{font-size:15px;margin:0 0 8px}
#state{font-size:22px;font-weight:600;padding:6px 10px;border-radius:6px;display:inline-block;background:#333}
#state.armed{background:#14532d}#state.fault{background:#7f1d1d}
dl{display:grid;grid-template-columns:auto 1fr;gap:4px 12px;margin:12px 0}
dt{color:#9aa0a6}dd{margin:0;font-family:monospace}
button{font-size:18px;padding:12px 28px;background:#b91c1c;color:#fff;border:0;border-radius:6px;cursor:pointer}
#rerr,#link{color:#fbbf24}
#note{color:#9aa0a6;margin-top:10px;max-width:320px}
#swap{display:inline-block;margin-top:14px;color:#93c5fd}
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
<a id="swap" href="/phones" target="_blank">Swap a phone (camera or hotspot)</a>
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
    const name=b=>b.kind==="held"?b.label:b.label+" "+b.confidence;
    $("boxes").textContent=s.boxes.length?s.boxes.map(name).join(", ")+(old?" (from frame "+s.boxes_frame+")":""):"none";
    for(const b of s.boxes){
      const d=document.createElement("div");d.className="box"+(b.kind?" "+b.kind:"")+(old?" old":"");
      d.style.left=b.box[0]*100+"%";d.style.top=b.box[1]*100+"%";
      d.style.width=(b.box[2]-b.box[0])*100+"%";d.style.height=(b.box[3]-b.box[1])*100+"%";
      const t=document.createElement("span");t.textContent=name(b);d.appendChild(t);view.appendChild(d);
    }
  }catch(e){$("state").textContent="page lost the loop";$("state").className="fault";}
}
setInterval(tick,100);
$("stop").onclick=()=>fetch("/stop",{method:"POST"}).then(tick);
</script></body></html>
"""

PHONES_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Swap a phone: HarveyRobot loop</title>
<style>
body{margin:0;font:14px/1.5 system-ui,sans-serif;background:#14161a;color:#e8e8e8;padding:16px 24px;max-width:820px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:26px 0 6px;border-top:1px solid #333;padding-top:16px}
a{color:#93c5fd}code{font-family:monospace;color:#fde68a}
.muted{color:#9aa0a6}.bad{color:#fca5a5}
ol{padding-left:22px}li{margin:6px 0}
table{border-collapse:collapse;margin:8px 0}td,th{padding:3px 12px 3px 0;text-align:left;vertical-align:top}
th{color:#9aa0a6;font-weight:400}td{font-family:monospace}
.form{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0}
input{font:15px monospace;padding:7px 9px;width:300px;background:#0b0c0e;color:#e8e8e8;border:1px solid #555;border-radius:5px}
button{font-size:14px;padding:8px 16px;background:#2b3442;color:#fff;border:1px solid #4b5563;border-radius:5px;cursor:pointer}
button.save{background:#14532d;border-color:#166534}button:disabled{opacity:.5;cursor:wait}
.result{margin:4px 0;min-height:1.5em}.result.ok{color:#86efac}.result.bad{color:#fca5a5}
#cam-pic{max-width:240px;max-height:240px;display:block;margin-top:6px}#cam-pic[hidden]{display:none}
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
<li><b>Find and save the robot's new address.</b> Press Find robot: it asks every address on this laptop's networks for the robot's status (GET /health, which moves nothing) and takes about 6 s. Then press Save.
<div class="form"><input id="bot" placeholder="10.131.59.242" aria-label="Robot address" spellcheck="false">
<button id="bot-find">Find robot</button><button id="bot-test">Test</button><button id="bot-save" class="save">Save</button></div>
<div id="bot-result" class="result"></div></li>
<li><b>Move the camera phone to the new hotspot</b>, then set its new address below. Its address changes with the hotspot.</li>
<li><b>Restart the loop</b> (last section).</li>
</ol>

<h2>Replace the camera phone</h2>
<ol>
<li>Join the camera phone to the same Wi-Fi as this laptop and open DroidCam on it.</li>
<li>Type the Wi-Fi IP address DroidCam shows, such as <code>10.131.59.191</code>. Port 4747 is added when you leave it out.</li>
<li>Press Test. A picture from that phone appears below.
<div class="bad">Wrong: "busy" means another viewer has DroidCam open; if this loop already shows this phone, the address is right. "No answer" means the phone is on another Wi-Fi or DroidCam is closed.</div></li>
<li>Press Save, then restart the loop.</li>
</ol>
<div class="form"><input id="cam" placeholder="10.131.59.191" aria-label="Camera address" spellcheck="false">
<button id="cam-test">Test</button><button id="cam-save" class="save">Save</button></div>
<div id="cam-result" class="result"></div><img id="cam-pic" alt="picture from the tested camera address" hidden>

<h2>Restart the loop</h2>
<div>The loop keeps the addresses it started with. In its console window, type <code>quit</code> and press Enter, answer the outcome questions (Enter skips), then open the HarveyRobot-watch or HarveyRobot-live launcher on the Desktop again.</div>
<script>
const $=id=>document.getElementById(id);
async function post(action,address){
  const r=await fetch("/phones/"+action,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({address})});
  return r.json();
}
function show(id,answer){$(id).textContent=answer.message;$(id).className="result"+(answer.ok===true?" ok":answer.ok===false?" bad":"");}
async function load(first){
  const s=await (await fetch("/phones/state.json",{cache:"no-store"})).json();
  $("run-cam").textContent=s.running.camera_url||"none";$("run-bot").textContent=s.running.robot_address||"none";
  $("saved-cam").textContent=s.saved.camera_url||"none";$("saved-bot").textContent=s.saved.robot_address||"none";
  $("problem").textContent=s.problem||"";
  if(first){$("cam").value=s.saved.camera_url||"";$("bot").value=s.saved.robot_address||"";}
}
function act(button,result,busy,work){
  $(button).onclick=async()=>{
    document.querySelectorAll("button").forEach(b=>b.disabled=true);
    show(result,{message:busy});
    try{await work();}catch(e){show(result,{ok:false,message:"The loop's page did not answer. Is the loop still running?"});}
    document.querySelectorAll("button").forEach(b=>b.disabled=false);
  };
}
act("cam-test","cam-result","Testing...",async()=>{
  const a=await post("test-camera",$("cam").value);show("cam-result",a);
  if(a.picture){$("cam-pic").src="data:image/jpeg;base64,"+a.picture;$("cam-pic").hidden=false;}else $("cam-pic").hidden=true;
});
act("cam-save","cam-result","Saving...",async()=>{show("cam-result",await post("save-camera",$("cam").value));await load(false);});
act("bot-find","bot-result","Searching, about 6 s...",async()=>{
  const a=await post("find-robot","");show("bot-result",a);if(a.found&&a.found.length)$("bot").value=a.found[0].address;
});
act("bot-test","bot-result","Asking the robot...",async()=>show("bot-result",await post("test-robot",$("bot").value)));
act("bot-save","bot-result","Saving...",async()=>{show("bot-result",await post("save-robot",$("bot").value));await load(false);});
load(true);
</script></body></html>
"""
