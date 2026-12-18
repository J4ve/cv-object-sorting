"""What the dashboard's Swap a phone page and the main dashboard's device form do: check and save
the camera phone's address and the robot's address after a phone is replaced.

The Swap a phone page writes two profile settings, `camera_url` and `robot_address`; the main
dashboard's device form writes those two with `robot_port` and `rotate`, all at once. Nothing else
is ever written. It never asks for, shows or saves a Wi-Fi password: the new hotspot's password
is typed into the robot's own setup page. A press sends one of three things: a GET of the typed
camera address (never the robot's `/cmd` route or its hotspot address), a GET /health to a typed
robot address, or a GET /health to every address of this computer's private networks (Find).
/health moves no motor and leaves the firmware's watchdog alone. The running loop keeps the
settings it started with; a saved one is used from the loop's next start.
"""
import http.client
import ipaddress
import json
import os
import re
import socket
import tempfile
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from src.robot.camera import JpegSplitter

DROIDCAM_PORT = 4747
DROIDCAM_PATH = "/video"
ROBOT_HOTSPOT = "192.168.4.1"  # the robot board on its own HarveyRobot Wi-Fi
SAVED_KEYS = ("camera_url", "robot_address")  # what Swap a phone saves, one at a time
DEVICE_KEYS = SAVED_KEYS + ("robot_port", "rotate")  # what the main dashboard's device form saves together
ROTATIONS = (0, 90, 180, 270)
CAMERA_TIMEOUT_S = 5.0
# The robot's GET /health on a phone hotspot took 0.3 to 3.3 s from the laptop, and once timed
# out at 3 s while every address of the network was asked at once.
HEALTH_TIMEOUT_S = 6.0
MAX_NETWORKS = 4  # each is 254 addresses, all asked at once
STATUS = re.compile(r"mode=(client|ap) ip=(\d{1,3}(?:\.\d{1,3}){3}) joined=(yes|no)(?: rssi=(-?\d+))?"
                    r"(?: stations=(\d+))? uptime=(\d+)s")
HOST_NAME = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}[A-Za-z0-9])?)*")


def camera_url(typed):
    """The DroidCam stream URL for what a person copies from DroidCam's screen: an IP address,
    with or without its port, or a whole http:// address. Port 4747 and /video when left out."""
    text = (typed or "").strip()
    if not text:
        raise ValueError("Type the Wi-Fi IP address DroidCam shows, such as 10.131.59.191.")
    parts = urllib.parse.urlsplit(text if "://" in text else "http://" + text)
    try:
        port = parts.port or DROIDCAM_PORT
    except ValueError:
        raise ValueError("%s has a port that is not a number." % text) from None
    if parts.scheme != "http" or not parts.hostname or parts.username or parts.password:
        raise ValueError("%s is not a plain http:// camera address." % text)
    path = parts.path if parts.path not in ("", "/") else DROIDCAM_PATH
    # The robot board serves the motor route: a camera address must never reach it.
    if parts.hostname == ROBOT_HOTSPOT or path.lower().startswith("/cmd"):
        raise ValueError("%s is the robot board, not the camera." % text)
    return urllib.parse.urlunsplit(("http", "%s:%d" % (parts.hostname, port), path, parts.query, ""))


def robot_address(typed):
    """An IP address or a name such as harveyrobot.local, with no port or path."""
    text = (typed or "").strip()
    try:
        return str(ipaddress.IPv4Address(text))
    except ValueError:
        pass
    if len(text) > 253 or not HOST_NAME.fullmatch(text) or text.replace(".", "").isdigit():
        raise ValueError("Type the robot's IP address, such as 10.131.59.242, or its name, such as "
                         "harveyrobot.local, with no port or path.")
    return text.lower()


def read_status(body):
    """The robot's status line as a dict, or None for anything else."""
    found = STATUS.search(body or "")
    if not found:
        return None
    mode, ip, joined, rssi, stations, uptime = found.groups()
    return {"mode": mode, "ip": ip, "joined": joined == "yes", "rssi": int(rssi) if rssi else None,
            "stations": int(stations) if stations else None, "uptime_s": int(uptime)}


def ask_health(address, port, timeout=HEALTH_TIMEOUT_S):
    """(status dict or None, the reply's first line or the error's name). Only GET /health."""
    conn = http.client.HTTPConnection(address, port, timeout=timeout)
    try:
        conn.request("GET", "/health", headers={"Connection": "close"})
        response = conn.getresponse()
        body = response.read(256).decode("utf-8", "replace")
    except (OSError, http.client.HTTPException) as error:
        return None, type(error).__name__
    finally:
        conn.close()
    if response.status != 200:
        return None, "HTTP %d" % response.status
    return read_status(body), body.strip().splitlines()[0][:120] if body.strip() else ""


def check_camera(url, timeout=CAMERA_TIMEOUT_S):
    """{"ok", "message", "jpeg"}: the first whole picture the address sends, or why there is none."""
    parts = urllib.parse.urlsplit(url)
    path = parts.path + ("?" + parts.query if parts.query else "")
    where = "%s:%d" % (parts.hostname, parts.port)
    began = time.monotonic()
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=timeout)
    response = None
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        if response.status != 200:
            return {"ok": False, "message": "%s answered HTTP %d, not video. Check the port DroidCam shows."
                    % (where, response.status)}
        kind = (response.getheader("Content-Type") or "").lower()
        if not kind.startswith(("multipart/", "image/")):
            page = response.read(4096).lower()
            if b"busy" in page:
                return {"ok": False, "busy": True, "message": (
                    "DroidCam at %s answered that it is busy: it sends its picture to one viewer at a time. "
                    "If this loop already shows this phone, the address is right. Otherwise close DroidCam "
                    "on the computer or browser that has it open and press Test again." % where)}
            return {"ok": False, "message": "%s answered, but not with video. Check the address and port "
                                            "DroidCam shows." % where}
        splitter = JpegSplitter()
        while time.monotonic() - began < timeout:
            chunk = response.read1(65536)
            if not chunk:
                break
            pictures = splitter.feed(chunk)
            if pictures:
                return {"ok": True, "jpeg": pictures[0], "message": "DroidCam at %s sent a picture in %.1f s."
                        % (where, time.monotonic() - began)}
        return {"ok": False, "message": "%s answered but sent no picture in %d s." % (where, timeout)}
    except (OSError, http.client.HTTPException) as error:
        return {"ok": False, "message": (
            "No answer from %s (%s). Check that the phone is on the same Wi-Fi as this laptop and "
            "DroidCam is open on it." % (where, type(error).__name__))}
    finally:
        # A response that ends with its connection holds the socket, and DroidCam stays busy until
        # it closes, so close both.
        if response is not None:
            response.close()
        conn.close()


def own_addresses():
    """This computer's IPv4 addresses."""
    found = set()
    try:
        found.update(info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET))
    except OSError:
        pass
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 9))  # sends nothing: it only picks the default route's address
        found.add(probe.getsockname()[0])
    except OSError:
        pass
    finally:
        probe.close()
    return sorted(found)


def networks_to_search(addresses=None):
    """The /24 networks of this computer's private addresses. Phone hotspots hand out a /24 or
    smaller. Link-local addresses are left out, and so is a VPN's shared range (100.64.0.0/10),
    which Python does not count as private."""
    networks = []
    for text in own_addresses() if addresses is None else addresses:
        address = ipaddress.IPv4Address(text)
        if not address.is_private or address.is_loopback or address.is_link_local:
            continue
        network = ipaddress.IPv4Network("%s/24" % address, strict=False)
        if network not in networks:
            networks.append(network)
    return networks[:MAX_NETWORKS]


def find_robots(port, addresses, timeout=HEALTH_TIMEOUT_S):
    """[{"address", "status"}] for each address whose GET /health is the robot's joined status line."""
    addresses = list(addresses)
    if not addresses:
        return []
    with ThreadPoolExecutor(max_workers=min(len(addresses), 256 * MAX_NETWORKS)) as pool:
        answers = list(pool.map(lambda address: (address, ask_health(address, port, timeout)[0]), addresses))
    return [{"address": address, "status": status} for address, status in answers
            if status and status["mode"] == "client" and status["joined"]]


def robot_port(typed):
    """The robot's HTTP port as a whole number from 1 to 65535."""
    text = str(typed if typed is not None else "").strip()
    if not text.isdigit() or not 1 <= int(text) <= 65535:
        raise ValueError("The robot's HTTP port is a whole number from 1 to 65535, such as 80.")
    return int(text)


def rotation(typed):
    """A clockwise turn of the picture: 0, 90, 180 or 270."""
    text = str(typed if typed is not None else "").strip()
    if not text.isdigit() or int(text) not in ROTATIONS:
        raise ValueError("The clockwise rotation is one of %s." % ", ".join(map(str, ROTATIONS)))
    return int(text)


def save_settings(path, values):
    """Writes DEVICE_KEYS settings into the profile file, keeping every other setting as it was."""
    if not values or not set(values) <= set(DEVICE_KEYS):
        raise ValueError("only %s can be saved from the page" % ", ".join(DEVICE_KEYS))
    path = Path(path)
    profile = json.loads(path.read_text(encoding="utf-8-sig"))
    profile.update(values)
    # Written beside it and renamed over it, so a failed write never leaves half a profile.
    handle, temporary = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(json.dumps(profile, indent=2) + "\n")
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


class PhoneSwap:
    """What the Swap a phone page and the device form do. `search` gives the addresses Find asks
    (default: this computer's networks)."""

    def __init__(self, profile, path, search=None):
        self._running = {key: profile.get(key) for key in DEVICE_KEYS}
        self._port = profile["robot_port"]
        self._path = Path(path).resolve() if path else None
        self._search = search

    def state(self):
        saved, problem = {}, None
        if self._path is None:
            problem = "This loop was started without a profile file, so nothing can be saved."
        else:
            try:
                profile = json.loads(self._path.read_text(encoding="utf-8-sig"))
                saved = {key: profile.get(key) for key in DEVICE_KEYS}
            except (OSError, ValueError) as error:
                problem = "The profile could not be read (%s)." % type(error).__name__
        return {"running": self._running, "saved": saved, "profile": str(self._path) if self._path else None,
                "problem": problem}

    def test_camera(self, typed):
        try:
            url = camera_url(typed)
        except ValueError as error:
            return {"ok": False, "message": str(error)}
        return dict(check_camera(url), url=url)

    def test_robot(self, typed):
        try:
            address = robot_address(typed)
        except ValueError as error:
            return {"ok": False, "message": str(error)}
        status, said = ask_health(address, self._port)
        if status is None:
            return {"ok": False, "address": address, "message": (
                "No robot status from %s (%s). Check that the robot's green LED is solid and this laptop is "
                "on the same Wi-Fi." % (address, said))}
        if status["mode"] == "ap":
            return {"ok": False, "address": address, "status": status, "message": (
                "The robot answered from its own HarveyRobot Wi-Fi, so it has not joined a hotspot yet. "
                "Save the hotspot on its setup page first (step 4).")}
        return {"ok": True, "address": address, "status": status, "message": (
            "HarveyRobot answered at %s: joined, signal %s dBm, on for %d min." % (
                address, status["rssi"], status["uptime_s"] // 60))}

    def find_robot(self):
        if self._search is not None:
            networks, addresses = [], list(self._search())
        else:
            networks = networks_to_search()
            mine = set(own_addresses())
            addresses = [str(host) for network in networks for host in network.hosts() if str(host) not in mine]
        began = time.monotonic()
        found = find_robots(self._port, addresses)
        seconds = round(time.monotonic() - began, 1)
        searched = ", ".join(str(network) for network in networks) or "%d addresses" % len(addresses)
        if not found:
            return {"ok": False, "found": [], "searched": searched, "message": (
                "No robot answered on %s in %.0f s. Check that the robot's green LED is solid (it has joined) "
                "and that this laptop is on the same hotspot, then press Find robot again." % (searched, seconds))}
        return {"ok": True, "found": found, "searched": searched, "message": (
            "Found HarveyRobot at %s (searched %s in %.0f s). Press Save to keep it." % (
                ", ".join(robot["address"] for robot in found), searched, seconds))}

    def save(self, key, typed):
        if key not in SAVED_KEYS:
            raise ValueError("only %s can be saved from the page" % " and ".join(SAVED_KEYS))
        try:
            value = camera_url(typed) if key == "camera_url" else robot_address(typed)
        except ValueError as error:
            return {"ok": False, "message": str(error)}
        if self._path is None:
            return {"ok": False, "message": self.state()["problem"]}
        try:
            save_settings(self._path, {key: value})
        except (OSError, ValueError) as error:
            return {"ok": False, "message": "Not saved: %s (%s)." % (self._path, type(error).__name__)}
        return {"ok": True, "value": value, "message": (
            "Saved %s in %s. This loop still uses %s. To use the new one, restart the loop (last section)."
            % (value, self._path.name, self._running[key] or "nothing"))}

    def save_devices(self, fields):
        """The main dashboard's device form, saved whole or not at all. `fields` holds what was typed:
        camera (its IPv4, or an address with its port), camera_port, robot, robot_port and rotate."""
        try:
            camera = str(fields.get("camera") or "").strip()
            port = str(fields.get("camera_port") or "").strip()
            values = {"camera_url": camera_url("%s:%s" % (camera, port) if camera and port and ":" not in camera
                                               else camera),
                      "robot_address": robot_address(fields.get("robot")),
                      "robot_port": robot_port(fields.get("robot_port")),
                      "rotate": rotation(fields.get("rotate"))}
        except ValueError as error:
            return {"ok": False, "message": str(error)}
        if self._path is None:
            return {"ok": False, "message": self.state()["problem"]}
        try:
            save_settings(self._path, values)
        except (OSError, ValueError) as error:
            return {"ok": False, "message": "Not saved: %s (%s)." % (self._path, type(error).__name__)}
        return {"ok": True, "saved": values, "message": (
            "Saved in %s for the loop's next start: camera %s, robot %s port %d, turned %d degrees clockwise. "
            "This loop keeps what it started with until you restart it." % (
                self._path.name, values["camera_url"], values["robot_address"], values["robot_port"],
                values["rotate"]))}
