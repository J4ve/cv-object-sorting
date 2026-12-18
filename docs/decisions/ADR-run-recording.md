# ADR: Record each decided frame of a robot run and replay it as a simulation

This is Final project tooling for the robot loop. The Midterm submission is the Computer Vision work;
nothing here is part of it.

## Status

Accepted. Built for the Final project's tuning runs.

## Context

The loop decides a move from each camera frame. Its log keeps the decision and the numbers behind it,
and the picture saver keeps an annotated picture about once a second. Neither can answer "what would
this policy have done with the frames the run really saw?", which is the question behind every
diagnosis and quick fix after a drive: a changed threshold cannot be tried on the frames that
mattered, and a bad run cannot be looked at again once the robot has moved.

Measured on the project laptop (LAPTOP-H9J5Q64A, a watch run of 15 minutes): 8.9 unique decided frames
a second over 643 active seconds, 14.8 camera frames a second, policy time 62 ms median and 94 ms at
the 95th percentile. Raw phone frames are 19 to 74 KB each (ten real frames), so a run records
roughly 10 to 40 MB a minute, about 200 to 800 MB for a full 20 minutes. That size is an estimate from
those frames, not a measurement of a long run.

Two constraints decide the design. A command must never wait for a disk, and the laptop's free space
is unknown and shared with other work.

## Decision

Watch and live runs save every frame the loop decided from, as the camera's own JPEG bytes, in a
folder named after the log with `-frames` added.

<table>
  <tr><th>File</th><th>Holds</th></tr>
  <tr><td><code>NNNNNN.jpg</code></td><td>The frame, byte for byte as the camera sent it, named by the log line of the command it produced</td></tr>
  <tr><td><code>frames.csv</code></td><td>file, t_s, frame_id, n, segment. A frame several ticks decided from is written once. The segment goes up at each arm.</td></tr>
  <tr><td><code>run.json</code></td><td>The profile without the camera and robot addresses, the policy name, the policy's effective settings, the versions, and how recording ended</td></tr>
</table>

The control step puts the frame on a bounded queue and returns. A thread of the recorder's own writes.
When the queue is full the frame is dropped and counted; a command never waits. Recording stops
after 20 minutes of frames a run (12,000 at the 100 ms tick; disarmed and faulted time does not count),
or when the disk has under 2 GB free, and the run goes on. Nothing is deleted.
The log's `recording` line says how many frames were written, dropped and why recording stopped.
Measured on the development computer (Jave, Windows 11, AMD64, 600 frames of 51 KB mean, written as
fast as a thread allows), the hand-over cost the control step a median of 59 microseconds a frame.
It has not been timed on LAPTOP-H9J5Q64A.

`run.py replay <frames folder>` runs the folder again as a SIMULATION. The log name, the session line
and the console all say so, and nothing is sent to a robot. Policy, profile and settings come from
`run.json` unless `--policy` or `--profile` is given. The replay stops and arms again at each segment,
so the policy forgets as it did live, and decides every recorded frame once, at the time it was recorded
(a fixed tick grid would merge two frames that fall between ticks). It writes `<replay log>-compare.csv`: for every frame, the move
recorded and the move replayed, and `after_first_change` for the rows of a segment after its first
difference. A replay drives nothing, so once its moves differ the camera no longer follows the path
the robot took; later rows are shown but should not be judged as closed-loop results (Dauner et al.,
CoRL 2023, on open-loop replay disagreeing with closed-loop results).

The session line also carries `test_id` (`--test-id`), and `versions` for the model (weights name,
a 12-character SHA-256 prefix, the Ultralytics and PyTorch versions), the firmware (the version
declared when the loop was installed, and in a live run the `fw=` token the robot reports on
`/health`, never its address) and the code the loop was installed from. After the run the console
asks for an outcome (pass, fail or aborted) and a note, and the log's `outcome` line adds the counts
of arms, operator stops, faults, whether the policy reported arrival, and frames recorded.

Frames never leave the laptop: `copy_runs.py` copies only logs and annotated pictures, and a test
owns that. Raw frames go to no AI service.

## Alternatives considered

<table>
  <tr><th>Option</th><th>Why not</th></tr>
  <tr><td>Annotated pictures only (as before)</td><td>They are drawn on and scaled to 640 pixels, so a policy cannot be run on them again</td></tr>
  <tr><td>MCAP or ROS bags</td><td>A new format and tools to learn for a loop with one camera; a folder of JPEGs and a CSV opens anywhere</td></tr>
  <tr><td>A video file</td><td>Re-encoding changes the pixels the policy saw, and a frame cannot be matched to its log line by name</td></tr>
  <tr><td>Record only when asked</td><td>The run that needs diagnosing is rarely the one someone remembered to record</td></tr>
</table>

## Consequences

<ul>
  <li>Any run can be tried again with a changed policy or setting before the next drive, which is the point.</li>
  <li>Disk use grows by about 10 to 40 MB a minute on the laptop; nothing is deleted, so the operator clears old folders.</li>
  <li>The recorder keeps what the loop decided from, not what the camera sent in between, so a replay sees about 9 frames a second where the camera sent about 15. A replay that faults on a stale frame may be showing this gap.</li>
  <li>A drop under load loses frames from the record, never a command; the count is in the log.</li>
  <li>Rollback: <code>--no-record</code> turns recording off with no other change.</li>
  <li>Revisit this decision if the loop slows with recording on, if a disk fills in practice, or if diagnosis needs motion data (wheel speeds or a pose) that a frame cannot give.</li>
</ul>
