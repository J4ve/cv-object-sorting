# Project agent memory

This file is the project's committed home for project-intrinsic agent knowledge: build, test, release, architecture, and sharp-edge notes that should travel with the code.

- Add durable project-specific notes here as they are discovered through real work.

## Captain framing rule: Final submission, Midterm kept as earlier work

This repo is the group's Final submission for a Visual Object Sorting 4WD robot project
(Group Specialization 8). The README and every sub-README present the Final work (the
five-class dataset and EfficientNet-B0 model, and the robot with its SEE -> DECIDE -> ACT loop)
as done, each robot result traced to the Final report, and the Midterm's RealWaste classifier
as the group's earlier work. What has not run on the robot (Test 1, the complete sort from a
loose item) is said to be unrun.

The Midterm report keeps the Midterm framing: its Computer Vision work is completed work, and
the robot is described as planned for the Final project, never as done.

In the Midterm report (`docs/Midterm - *.docx`, `.pdf`) the Computer Vision Project Report Format
template overrides this: sections marked "Final Project only" in the template (2.5, 5.4, 5.5,
6.6, 6.7, 7.4, 7.5) are removed from the Midterm report entirely, not filled in and not
described as planned. The robot is named Harvs Rover in the report (the code calls it
HarveyRobot) and appears only in 1.1, 1.4 (its "Robot work for the Final project" list), 1.5,
2.3 (Table 2's last two rows), 9.2 and Appendix G, each claim traced to the code, the dataset
manifest or a robot run log, with anything not yet run on the robot worded as planned or
untried. That text lives in step 14b of `scripts/restyle_report.py`; Appendix G's table is
built in step 18 from `dataset/five-classes/kinds_top5.csv`. The report frames the project as
plain object sorting: step 14c rewords the waste and landfill wording around the RealWaste
classifier, and RealWaste's landfill origin is stated once, in 3.1.

The Final report (`docs/Final - *.docx`, `.pdf`) is the exception: it describes the five-class
dataset (Boards, Power, Tools, Devices, Cables) and its EfficientNet-B0 model as the project's
work, mentions the Midterm's earlier dataset once (1.1) without naming it, and fills the seven
Final-only sections with the robot work, following Laboratory Activity 7. Every robot claim
cites code, a run log or a results file; what has not run on the robot (Test 1, naming in a live
run) is said to be unrun.

## Writing style

No em dashes in any prose (README files, report text, this file). Use a period, comma, colon,
or parentheses instead. US English spelling.

## FastRTC (experimental WebRTC demo, src/vision/webrtc_app.py)

- `fastrtc` pins `gradio<6.0`; it cannot share a venv with `app.py`'s `gradio==6.30.0`.
  Pin `tensorflow`/`numpy` to the versions in `requirements.txt` when installing fastrtc so
  pip resolves a compatible `gradio` (5.50.0 as of this writing) without re-downloading TF.
- The `WebRTC` gradio component's `VideoCallback.recv()` blocks forever on
  `wait_for_channel()` until the client opens an `RTCDataChannel`. FastRTC's own JS frontend
  always does this; a raw client (e.g. `aiortc` for headless testing, see
  `scripts/webrtc_client_test.py`) must call `pc.createDataChannel(...)` before `createOffer()`
  or no video frame is ever processed.
- Signaling for the gradio `WebRTC` component goes through gradio's generic
  `/gradio_api/component_server` RPC (`fn_name: "offer"`), not a dedicated `/webrtc/offer`
  route; that route only exists when using `fastrtc.Stream.mount()` directly, not inside
  `gr.Blocks`.
- A VPS `caddy reload` is not disruption-free: it briefly cuts long-held
  `/gradio_api/stream/...` long-polls (observed ~10-15s of 502s on the primary demo during an
  unrelated reload). Gradio's client reconnects on its own, but avoid reloading Caddy while a
  real demo session may be live.

## HarveyRobot USB serial (tools/harveyrobot-test)

- With the robot's CP2102 bridge on Silicon Labs driver 11.6.0.420, opening the port can replay the
  last USB packet received while it was closed, at USB speed, until the robot prints again. The
  tool's `UsbLines` drops bursts faster than the baud rate; any new reader of that port needs the
  same guard. It was seen only on the first open after the port sat unopened a long while; closing
  it for 12 s across a status print did not bring it back, so a quick reopen does not reproduce it.
- .NET `SerialPort.ReadExisting` sizes its result from the driver's queue count and ignores how
  many bytes the read returned, so its length can include zero padding. Count bytes from `Read`.

## Report docx and PDF (docs/Midterm and docs/Final - Computer Vision Project Report.*)

- The committed Midterm docx is produced by `scripts/restyle_report.py`, which reads the pre-restyle
  Google Docs export and rewrites its paragraph and table properties. It is a one-shot
  migration, not a formatter: it renumbers tables and figures from their original numbers,
  so it must run against the docx as it stood before the restyle (commit a65b549) and it
  refuses to run on its own output.
- The Final docx is produced by `scripts/final_report.py --in "docs/Midterm - ...docx" --out
  "docs/Final - ...docx"`. It keeps the Midterm's cover, styles and paragraph formats, deletes
  the body and writes it again from the constants at its top, each one naming its source file.
  Captions use `Table [label]` and `Figure [label]` placeholders, numbered in document order
  at the end. Its figures are the group's Laboratory Activity 7 architecture diagram, the
  phases diagram drawn by `docs/images/make_phases_figure.py` from the Laboratory Activity 7
  one, pictures the robot loop saved in its floor trials (`docs/images/runs/<log>/`, copied
  unaltered) and stills from the demonstration's two videos, cut with ffmpeg: the screen
  recording (`docs/images/demo/screen-recording/`, at times read from the run log) and the
  real-life video (`docs/images/demo/real-life/`, at times the group chose, since its file keeps
  no recording time); the videos are not in the repo. Every measured
  result is a table. Table rows never split, and a table of up to eight rows stays on
  one page.
- Regenerate the PDF with
  `soffice -env:UserInstallation=file://<scratch>/lo_profile --headless --convert-to pdf`.
  Without the private profile a desktop LibreOffice session makes the headless convert
  silently do nothing.
- Every figure that carries data must come from an executed notebook cell (captain rule).
  The dataset distribution chart is a Step 3 cell of
  `src/training/Midterm_Object_Sorting_RealWaste.ipynb`, and
  `results/training_curves_colab_run.png` is the image output of the training-curves cell
  of the group's original Colab notebook, decoded unaltered; only the architecture block
  diagram is drawn outside a notebook, by `docs/images/make_architecture_figure.py`.
- Page fill is a captain requirement, measured against the two reference reports: they
  fill every page to 80 to 95%, with only the last page partial. The script keeps a page break after the cover and before
  REFERENCES and nowhere else, caps each figure in `FIGURE_SIZES`, sets body text to 1.15
  line spacing, keeps figure-to-caption but not caption-to-explanation (and the Appendix A
  intro with its tables), and lets a table over six rows break with its header repeated.
  Changing a figure's size moves every page after it, so re-measure before and after: render
  each page with `pdftoppm -r 40 -gray` and find the last row holding ink. While a unit still
  opens its page (Figure 1, Figure 3, the REFERENCES break), text added before it moves only
  the pages up to it. Fix the earliest short page first; a short page is
  caused by whatever unit starts the next one.
- OOXML gotchas this document hit: `w:ind` values are twips, while python-docx reports them
  as EMU, so reading a value and writing it back silently indents by inches; the Google Docs
  export carried an invalid non-integer `w:line` spacing value, which is what made the first
  section heading render clipped in Word; and `w:sectPr` must stay the last child of the
  body, so appended content goes in with `sectPr.addprevious(...)`.

## Maintaining this file

Keep this file for knowledge useful to almost every future agent session in this project.
Do not repeat what the codebase already shows; point to the authoritative file or command instead.
Prefer rewriting or pruning existing entries over appending new ones.
When updating this file, preserve this bar for all agents and keep entries concise.
