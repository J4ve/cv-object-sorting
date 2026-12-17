"""Timestamped decision and event log, one JSON object per line.

Every line has: schema, n (line number), event, t_s, clock, state. `clock` names the
time base of t_s and frame_t_s: "laptop_monotonic" for a live run, "recording" for a
replay. The two cannot be compared. Live lines also carry `utc`.
"""
import datetime
import json
import threading

SCHEMA_VERSION = 1


class EventLog:
    def __init__(self, stream, clock, clock_name, on_event=None):
        self._stream = stream
        self._clock = clock
        self._clock_name = clock_name
        self._on_event = on_event
        self._lock = threading.Lock()
        self._count = 0

    def write(self, event, state, **fields):
        """Writes one line and returns it as the dict that was written."""
        with self._lock:
            self._count += 1
            line = {"schema": SCHEMA_VERSION, "n": self._count, "event": event,
                    "t_s": round(self._clock(), 4), "clock": self._clock_name, "state": state}
            if self._clock_name != "recording":
                line["utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")
            line.update(fields)
            self._stream.write(json.dumps(line) + "\n")
            self._stream.flush()
        if self._on_event:
            self._on_event(line)
        return line
