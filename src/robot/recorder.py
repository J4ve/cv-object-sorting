"""Saves each frame the loop decided from, as the camera's own JPEG bytes, so a run can be replayed.

A folder `<log stem>-frames` holds one `.jpg` per decided frame, `frames.csv` (file, t_s, frame_id,
n, segment) and `run.json` (what a replay needs to recreate the run's settings). `n` is the log
line of the command the frame produced; `segment` goes up at each arm, so a replay can arm again
where the run did. A frame several commands came from is saved once.

The control step only puts the frame on a bounded queue; a thread of the recorder's own writes.
When the queue is full the frame is dropped and counted, never waited for. Recording stops, and the
run goes on, after `cap_frames` frames (20 minutes of control ticks, so time spent disarmed or
faulted does not use it up) or when the disk has under MIN_FREE_BYTES free. Nothing is deleted.
"""
import csv
import json
import queue
import shutil
import threading
from pathlib import Path

CAP_FRAMES = 20 * 60 * 10  # 20 minutes of ticks at the default 100 ms; run.py scales it to the profile's tick
MIN_FREE_BYTES = 2 * 1024 ** 3
QUEUE_SIZE = 64
CSV_NAME, RUN_JSON = "frames.csv", "run.json"
COLUMNS = ("file", "t_s", "frame_id", "n", "segment")


def file_name(line):
    return "%06d.jpg" % line["n"]


def disk_free(folder):
    return shutil.disk_usage(folder).free


class FrameRecorder:
    def __init__(self, folder, description, cap_frames=CAP_FRAMES, min_free=MIN_FREE_BYTES,
                 queue_size=QUEUE_SIZE, free_space=disk_free, write=None):
        """`description` becomes run.json. `write(path, jpeg)` is the slot a test slows or breaks."""
        self.folder = Path(folder)
        self._description = description
        self._cap, self._min_free, self._free_space = cap_frames, min_free, free_space
        self._write = write or (lambda path, jpeg: path.write_bytes(jpeg))
        self._queue = queue.Queue(queue_size)
        self._lock = threading.Lock()
        self._segment = 0
        self._last_seq = None
        self._queued = 0  # frames accepted, written or not yet
        self.recorded = 0
        self.dropped = 0
        self.stopped_because = None  # why recording ended before the run did
        self.error = None
        self._low_disk = False
        self._halt = threading.Event()
        self._thread = threading.Thread(target=self._write_forever, daemon=True)

    def start(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        self._save_description()
        self._thread.start()

    def stop(self):
        """Writes what is queued, then ends the thread and completes run.json."""
        self._halt.set()
        self._thread.join(30)
        self._save_description()

    def on_event(self, line):
        if line["event"] == "arm":
            with self._lock:
                self._segment += 1

    def on_command(self, frame, line):
        try:
            with self._lock:
                if self.stopped_because or frame.seq == self._last_seq:
                    return
                self._last_seq = frame.seq
                if self._queued >= self._cap:
                    self.stopped_because = "frame cap of %d reached" % self._cap
                    return
                self._queued += 1
                row = (file_name(line), round(frame.t, 4), frame.seq, line["n"], self._segment)
                try:
                    self._queue.put_nowait((frame.jpeg, row))
                except queue.Full:
                    self.dropped += 1
        except Exception as error:  # recording must never end the run
            self.error = self.error or type(error).__name__
            self.stopped_because = self.stopped_because or "failed: %s" % type(error).__name__

    def summary(self):
        return {"folder": str(self.folder), "recorded": self.recorded, "dropped": self.dropped,
                "stopped_because": self.stopped_because, "error": self.error}

    def _save_description(self):
        text = json.dumps(dict(self._description, recording=self.summary()), indent=2) + "\n"
        (self.folder / RUN_JSON).write_text(text, encoding="utf-8")

    def _write_forever(self):
        try:
            with open(self.folder / CSV_NAME, "w", newline="", encoding="utf-8") as handle:
                index = csv.writer(handle)
                index.writerow(COLUMNS)
                handle.flush()
                while True:
                    try:
                        jpeg, row = self._queue.get(timeout=0.1)
                    except queue.Empty:
                        if self._halt.is_set():
                            return
                        continue
                    if self._low_disk:
                        continue  # what is left in the queue is not written; the cap, by contrast, lets it drain
                    if self._free_space(self.folder) < self._min_free:
                        self._low_disk = True
                        self.stopped_because = "under %d GB free on the disk" % (self._min_free // 1024 ** 3)
                        continue
                    self._write(self.folder / row[0], jpeg)
                    index.writerow(row)
                    handle.flush()
                    self.recorded += 1
        except Exception as error:  # a full or failing disk must not end the run; the summary names it
            self.error = self.error or type(error).__name__
            self.stopped_because = self.stopped_because or "failed: %s" % type(error).__name__
