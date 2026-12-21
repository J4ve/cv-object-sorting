#!/usr/bin/env python3
"""Build the Final report docx, using the committed Midterm report docx as its template.

The Final report describes Harvs Rover as built for the Final: the five-category
dataset (Boards, Power, Tools, Devices, Cables), the EfficientNet-B0 model trained
on it, the robot's SEE, DECIDE and ACT loop (the prediction and inference workflow
of the group's Laboratory Activity 7), its control and safety, and its floor
trials. The Midterm docx supplies the cover, the page setup and the formatting of
every kind of paragraph, table and caption; the body after the cover is written
here. Tables and figures are numbered in document order at the end.

It reads the Midterm docx that scripts/restyle_report.py produces and refuses to
run on its own output.

    python scripts/final_report.py \\
        --in  "docs/Midterm - Computer Vision Project Report.docx" \\
        --out "docs/Final - Computer Vision Project Report.docx"

Sources of the numbers below:
- dataset and five-class model: results/five_class/results.json, split.csv and
  test_predictions.csv, and models/five_class/README.md, written by
  src/training/train_five_class.py on an AMD Ryzen 5 PRO 5650U laptop (processor
  only, 6 threads); the sources per category are counted from split.csv by folder;
- robot rules: src/robot/mission.py, goto_sign.py, sort_mission.py, item_class.py
  and firmware/HarveyRobot/;
- floor trials: the robot loop's own decision logs, one line per decision, named in
  TRIALS and SORT_TRIALS. Response times are the loop's latency_ms, policy_ms and
  frame_age_ms fields, measured on the same laptop. The item in each of SORT_TRIALS is
  the one in the scoop in that run's saved pictures;
- pictures of the robot's view: the annotated pictures the robot loop saved in those runs,
  copied unaltered into docs/images/runs/ and named in OUTPUT_PICTURES, TRIAL8_PICTURES and
  FAILURE_PICTURES.
"""

from __future__ import annotations

import argparse
import copy
import re
import sys
from pathlib import Path

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

sys.path.insert(0, str(Path(__file__).resolve().parent))
from restyle_report import (  # noqa: E402
    BODY_SIZE, CAPTION_SIZE, H1_SIZE, H2_SIZE, ROOT, TABLE_SIZE, TEXT_WIDTH_EMU,
    add_picture_paragraph, body, el, normalize, paragraph_text, replace_in_text,
    set_ppr, set_run_props, set_text, style_table,
)

IMAGES = ROOT / "docs" / "images"
TEXT_WIDTH_TWIPS = 9360   # 6.5 inch text width

CLASSES = ["Boards", "Power", "Tools", "Devices", "Cables"]
# results/five_class/results.json, "counts": (training, validation, testing)
SPLIT = {"Boards": (856, 184, 184), "Power": (1016, 218, 218), "Tools": (562, 121, 121),
         "Devices": (1607, 345, 345), "Cables": (134, 29, 29)}
# results/five_class/results.json, "test" and "validation" confusion matrices,
# rows the true category, columns the predicted one
TEST_CM = [[178, 4, 1, 0, 1],
           [1, 212, 0, 5, 0],
           [0, 0, 118, 1, 2],
           [0, 1, 1, 341, 2],
           [0, 0, 0, 3, 26]]
VALIDATION_CM = [[183, 0, 0, 0, 1],
                 [2, 212, 1, 2, 1],
                 [0, 0, 119, 2, 0],
                 [0, 10, 1, 332, 2],
                 [0, 1, 0, 1, 27]]
# results/five_class/results.json, "weight_decays_tried"
WEIGHT_DECAYS = [("1e-4", "0.9755", "0.9605"), ("3e-4", "0.9766", "0.9622"),
                 ("1e-3", "0.9788", "0.9647"), ("3e-3", "0.9777", "0.9656"),
                 ("1e-2", "0.9732", "0.9688")]
# results/five_class/test_predictions.csv: every test image the model named wrong,
# as (true category, named category, confidence, source folder)
MISREAD = [
    ("Power", "Devices", 0.9248, "E-Tadweer Battery"),
    ("Tools", "Cables", 0.8571, "Open Images"),
    ("Boards", "Cables", 0.7068, "Wikimedia Commons"),
    ("Devices", "Cables", 0.6961, "E-Tadweer Mouse"),
    ("Boards", "Power", 0.6810, "E-Tadweer PCB"),
    ("Devices", "Cables", 0.6780, "E-Tadweer Mouse"),
    ("Tools", "Cables", 0.6498, "Open Images"),
    ("Cables", "Devices", 0.6223, "E-Tadweer Cable"),
    ("Boards", "Power", 0.6162, "E-Tadweer PCB"),
    ("Power", "Devices", 0.5980, "E-Tadweer Battery"),
    ("Cables", "Devices", 0.5404, "E-Tadweer Cable"),
    ("Boards", "Tools", 0.5366, "Wikimedia Commons"),
    ("Cables", "Devices", 0.5156, "Wikimedia Commons"),
    ("Boards", "Power", 0.5133, "E-Tadweer PCB"),
    ("Power", "Boards", 0.4921, "E-Tadweer Battery"),
    ("Power", "Devices", 0.4878, "E-Tadweer Battery"),
    ("Devices", "Tools", 0.4844, "E-Tadweer Mobile"),
    ("Boards", "Power", 0.4810, "E-Tadweer PCB"),
    ("Tools", "Devices", 0.4765, "Open Images"),
    ("Devices", "Power", 0.4631, "E-Tadweer Mobile"),
    ("Power", "Devices", 0.4287, "E-Tadweer Battery"),
    ("Power", "Devices", 0.4002, "E-Tadweer Battery"),
]

# results/five_class/test_predictions.csv, per category: test images, median confidence of
# the right answers, and the answers below the robot's 0.6 acceptance level (right, wrong)
CONFIDENCE = {"Boards": (184, 0.9953, 7, 3), "Power": (218, 0.9908, 3, 5),
              "Tools": (121, 0.9765, 2, 1), "Devices": (345, 0.9908, 6, 2),
              "Cables": (29, 0.9890, 1, 2)}
RIGHT_MEDIAN = 0.9899   # median confidence of all 875 right test answers

# The floor trials: log name (laptop clock, UTC+8), code version, what was tried,
# what happened, time from the start to the arrival. Each fact is read from the log.
TRIALS = [
    ("live-20261218-230528-506549", "4077743",
     "Drive to the Boards sign (marker 20)",
     "Arrived after 11 steps when the sign filled 0.36 of the picture width. "
     "The video then went stale and the robot stopped.", "9.7 s"),
    ("live-20261218-234738-648690", "cfdd417",
     "Drive to the Boards sign, scanning left to find it",
     "Arrived at width 0.41. A blurred picture hid the sign during the scan, so the "
     "robot first turned a full circle.", "38.4 s"),
    ("live-20261218-235942-266471", "a979c66",
     "Drive to the Power sign (21), with the Tools and Boards signs beside it",
     "Passed the other two signs and arrived at width 0.43, after about 24 s of scanning.",
     "37.9 s"),
    ("live-20261219-000551-478512", "33fd849",
     "Drive to the Boards sign",
     "Arrived at width 0.40. After the arrival the Wi-Fi link dropped: 113 of its 289 "
     "commands got no reply.", "13.1 s"),
    ("live-20261219-053540-654239", "3f00891",
     "Whole run, started with an Arduino board already in the scoop",
     "Failed: the robot approached a storage bin on the floor as the item.", "2.1 s"),
    ("live-20261219-054401-288136", "3f00891",
     "The same",
     "Failed: the robot approached a bottle as the item.", "3.7 s"),
    ("live-20261219-062651-472081", "9a307f7",
     "Loaded start, a bottle in the path to the Boards sign",
     "Turned away from the bottle, drove past it and arrived at width 0.36, after "
     "eight turn steps from side to side. The video went stale before the unloading "
     "was confirmed.", "12.0 s"),
    ("live-20261219-065755-477164", "9cc107d",
     "The same, after the detector stopped running during moves",
     "Passed: turned away from the bottle, drove past it, arrived at width 0.46 and "
     "confirmed the unloading at 21.2 s.", "9.9 s"),
]

# The sort trials of December 19: log name, start of the trial on the laptop clock (UTC+8;
# several trials share a log), code version, the item in the scoop at Start, the category
# the robot named and when, what happened, and the time from Start to the arrival. Trial 9's
# log holds a second start, cut after 2 s when the live session was closed; it is not a trial.
SORT_TRIALS = [
    ("live-20261219-131031-039486", "2026-12-19 13:10", "888e116 to 2f7a1b6", "Arduino board",
     "Boards (0.62), 0.9 s",
     "Drove toward sign 20 until it filled 0.26 of the picture width, then turned away from "
     "an object the detector called a refrigerator. A video stall stopped the run at 14.2 s.",
     "No"),
    ("live-20261219-131642-663514", "2026-12-19 13:17", "2f7a1b6", "Scissors",
     "Tools (1.00), 0.9 s",
     "Sign 22 out of view: 2 scan steps found it at 3.2 s. Beeped at the sign until the "
     "operator's Stop, with the item still in the scoop.", "13.7 s"),
    ("live-20261219-131642-663514", "2026-12-19 13:19", "2f7a1b6", "Computer mouse",
     "Devices (1.00), 0.7 s",
     "Sign 23 out of view: 25 scan steps found it at 41.5 s. Named the item again 3 times on "
     "the way, Devices each time. The video stalled 4 times, and the run went on each time.",
     "63.9 s"),
    ("live-20261219-131642-663514", "2026-12-19 13:20", "2f7a1b6", "Computer mouse",
     "Devices (0.95), 1.4 s",
     "6 scan steps found sign 23 at 8.3 s. 17 commands got no reply, and neither did the "
     "operator's Stop at 54.0 s, after the robot had stopped at the sign.", "15.3 s"),
    ("live-20261219-131642-663514", "2026-12-19 13:23", "2f7a1b6", "Computer mouse",
     "Devices (0.99), 1.0 s",
     "Turned right away from an object the detector called a suitcase, at 0.30 of the width, "
     "and drove past it. At the sign it beeped for 60 s, then stopped beeping.", "13.3 s"),
    ("live-20261219-131642-663514", "2026-12-19 13:28", "2f7a1b6", "Computer mouse",
     "Devices (0.97), 0.8 s",
     "3 scan steps found sign 23. At 15.5 s it turned right away from a bottle at 0.17 of the "
     "width, drove past it and found the sign again. Named the item again once on the way.",
     "22.4 s"),
    ("live-20261219-134852-647901", "2026-12-19 13:49", "2f7a1b6", "Cable",
     "Cables (0.66), 1.2 s",
     "Sign 24 lay flat on the floor. 38 scan steps in 45 s did not find it, and the operator "
     "stopped the run.", "No"),
    ("live-20261219-134852-647901", "2026-12-19 13:52", "2f7a1b6", "Cable",
     "Tools (0.84), 13.7 s: wrong",
     "Named while a hand was still over the scoop. 18 scan steps found sign 22. The beeping "
     "stopped 1.2 s after the item was lifted out, then started again 3 times while "
     "something was in front of the scoop.", "54.1 s"),
]

# Pictures the robot loop saved in the runs above: its boxes drawn on the upright camera
# picture, under a strip naming the command, its reason and its timing (clock in UTC). Each
# is copied unaltered to docs/images/runs/<log>/<name>, where the name's number is the log
# line it belongs to; each label is read from that line, and a time counts from the run's
# Start. A label's "\n" starts its second line.
RUN_PICTURES = IMAGES / "runs"
OUTPUT_PICTURES = [
    ("live-20261218-235942-266471", "000248-F.jpg",
     "Trial 3: the target sign 21 (Power) in yellow, sign 20 (Boards) in green"),
    ("live-20261219-065755-477164", "000014-R.jpg",
     "Trial 8: a bottle in the way in red, the Arduino board in the scoop in orange"),
]
TRIAL8_PICTURES = [
    ("live-20261219-065755-477164", "000006-F.jpg", "(a) 0.5 s\nsign 20 centered: forward"),
    ("live-20261219-065755-477164", "000014-R.jpg", "(b) 1.5 s\nbottle in the way: turn right"),
    ("live-20261219-065755-477164", "000020-F.jpg", "(c) 2.8 s\npath clear: forward past it"),
    ("live-20261219-065755-477164", "000063-F.jpg", "(d) 8.9 s\nsign 20 centered: forward"),
    ("live-20261219-065755-477164", "000077-S.jpg", "(e) 10.3 s\nat the sign: beeping"),
    ("live-20261219-065755-477164", "000169-S.jpg", "(f) 21.9 s\nitem out of the scoop: done"),
]
# Stills from the group's screen recording of the laptop's live view during the demonstration
# run (log live-20261219-161256-533509), cut with ffmpeg and scaled to 1280 pixels wide, nothing
# else changed. The recording's file starts 7.4 to 8.4 s before the run's Start (its start time is
# kept to the second), so each still sits at least 2 s inside a stretch where the log holds one
# move, and its label gives that move. From the forward step at 7.75 s to 24.97 s the log holds
# only commands the robot did not answer, the first missed at 7.98 s, which (b) gives instead.
# Times count from Start.
DEMO_PICTURES = [
    ("screen-recording", "022s.jpg", "(a) about 14 s\npath clear: forward past a person"),
    ("screen-recording", "030s.jpg", "(b) about 22 s\nno reply from the robot since 8 s"),
    ("screen-recording", "068s.jpg", "(c) about 60 s\nsign 23 not in view: scanning"),
    ("screen-recording", "100s.jpg", "(d) about 92 s\nat sign 23: beeping"),
]
# Stills from the group's real-life video of the demonstration, filmed on the floor, cut with
# ffmpeg at the video's 1280 by 720 pixels, nothing else changed. The video's file keeps no
# recording time, so these stills are not matched to the run's log: each label gives only its
# time in the video, which is also its file name in seconds. The group chose the times.
REAL_LIFE_PICTURES = [
    ("real-life", "000.0s.jpg", "(a) 0:00"),
    ("real-life", "070.0s.jpg", "(b) 1:10"),
    ("real-life", "130.8s.jpg", "(c) 2:10.8"),
    ("real-life", "140.0s.jpg", "(d) 2:20"),
]
FAILURE_PICTURES = [
    ("live-20261219-054401-288136", "000019-R.jpg", "(a) Trial 6\na bottle boxed as the item"),
    ("watch-20261219-test2-items", "000391-S.jpg", "(b) Camera-only check\nthe first naming region"),
    ("watch-20261219-test2-items", "000398-R.jpg", "(c) The same check\nthe board named Tools"),
]

# References kept from the Midterm report (the paragraphs are copied with their links)
KEPT_REFERENCES = ["Bradski, G.", "Deng, J.", "Garrido-Jurado, S.", "Geifman, Y.", "Kuznetsova, A.",
                   "Python Software Foundation", "Sayed, A."]


def per_class_metrics(cm):
    rows = []
    for i, name in enumerate(CLASSES):
        tp = cm[i][i]
        predicted = sum(row[i] for row in cm)
        actual = sum(cm[i])
        precision, recall = tp / predicted, tp / actual
        rows.append((name, precision, recall, 2 * precision * recall / (precision + recall),
                     actual))
    return rows


def build(src: Path, dst: Path) -> None:
    doc = Document(str(src))
    body_el = doc.element.body
    section = body_el.find(qn("w:sectPr"))

    def paragraphs():
        return [Paragraph(c, doc) for c in body_el.iterchildren() if c.tag == qn("w:p")]

    def find(prefix):
        hits = [p for p in paragraphs() if paragraph_text(p).strip().startswith(prefix)]
        if len(hits) != 1:
            raise SystemExit(f"Expected one paragraph starting {prefix!r}, found {len(hits)}")
        return hits[0]

    if any(paragraph_text(p).strip() == "FINAL PROJECT REPORT" for p in paragraphs()):
        raise SystemExit("The input is already the Final report; give the Midterm docx.")

    # -- templates: every new paragraph copies the properties of its Midterm counterpart
    def template(prefix):
        return copy.deepcopy(find(prefix)._p)

    t_h1_first = template("1. INTRODUCTION")
    t_h1 = template("2. SYSTEM DESIGN AND ARCHITECTURE")
    t_h2 = template("2.1 Overall System Architecture")
    t_caption = template("Table 1. ")
    t_label = template("Objects/targets.")
    t_limit = template("The system can only output one of the five trained classes")
    t_objective = template("To prepare a dataset of five object classes")
    t_workflow = template("Dataset preparation.")
    t_general_lead = template("General objective:")
    t_general = template("To design, train and evaluate a computer vision system")
    t_list_lead = template("Specific objectives:")
    t_recommend = template("Close the generalization gap")
    t_reference = template("Kuznetsova, A.")
    t_references = template("REFERENCES")
    t_appendices = template("APPENDICES")
    t_appendix = template("Appendix G.")
    t_repository = template("GitHub repository:")
    kept_references = {prefix: template(prefix) for prefix in KEPT_REFERENCES}
    kinds_table = None
    for tbl_el in body_el.iter(qn("w:tbl")):
        first = paragraph_text(Paragraph(tbl_el.find(".//" + qn("w:p")), doc)).strip()
        if first == "Category (images)":
            kinds_table = copy.deepcopy(tbl_el)
    kinds_note = template("Counts marked ≈ are estimates")
    if kinds_table is None:
        raise SystemExit("Appendix G's table of kinds of photo was not found")

    # -- cover, then an empty body after it ----------------------------------------
    for node in find("MIDTERM PROJECT REPORT")._p.iter(qn("w:t")):
        node.text = (node.text or "").replace("MIDTERM", "FINAL")
    node = find("1. INTRODUCTION")._p
    while node is not section:
        following = node.getnext()
        body_el.remove(node)
        node = following

    def emit(*elements):
        for element in elements:
            section.addprevious(element._p if hasattr(element, "_p") else element)

    # -- builders ------------------------------------------------------------------
    def from_template(tpl, parts, **run_props):
        p = Paragraph(copy.deepcopy(tpl), doc)
        set_text(p, parts)
        set_run_props(p, **run_props)
        return p

    def h1(text, first=False):
        return from_template(t_h1_first if first else t_h1, [(text, True, False)],
                             size=H1_SIZE, bold=True)

    def h2(text):
        return from_template(t_h2, [text], size=H2_SIZE, bold=False)

    def para(*parts, keep_next=False):
        parts = [part if isinstance(part, tuple) else (part, False, False) for part in parts]
        p = body(doc, parts, after=140, keep_next=keep_next)
        set_run_props(p, size=BODY_SIZE)
        return p

    def labeled(label, text, tpl=None):
        return from_template(tpl if tpl is not None else t_label,
                             [(label, True, False), (" " + text, False, False)],
                             size=BODY_SIZE)

    def bullet(text):
        return from_template(t_limit, [text], size=BODY_SIZE)

    def numbered(text, tpl):
        return from_template(tpl, [text], size=BODY_SIZE)

    def step(label, text):
        return from_template(t_workflow, [(label, True, False), (" " + text, False, False)],
                             size=BODY_SIZE)

    def caption(text):
        return from_template(t_caption, [(text, True, False)], size=CAPTION_SIZE, bold=True)

    def figure(name):
        from PIL import Image

        path = IMAGES / name
        with Image.open(path) as img:
            aspect = img.width / img.height
        width = min(TEXT_WIDTH_EMU, int(3.0 * 914400 * aspect))   # at most 3 in tall
        return add_picture_paragraph(doc, path, width)

    def pictures(entries, width_in, root=RUN_PICTURES, per_row=3):
        """Run pictures side by side, up to per_row to a row, each label under its picture, in a
        table without borders that moves with its caption as one block."""
        from docx.shared import Emu

        per_row = min(per_row, len(entries))
        cell_twips = int(width_in * 1440) + 144
        groups = [entries[i:i + per_row] for i in range(0, len(entries), per_row)]
        tbl = doc.add_table(rows=2 * len(groups), cols=per_row)
        tbl_pr = tbl._tbl.tblPr
        for tag in ("w:tblStyle", "w:tblW", "w:jc", "w:tblBorders", "w:tblLayout",
                    "w:tblCellMar", "w:tblLook"):
            for node in tbl_pr.findall(qn(tag)):
                tbl_pr.remove(node)
        tbl_pr.append(el("w:tblW", w=cell_twips * per_row, type="dxa"))
        tbl_pr.append(el("w:jc", val="center"))
        borders = el("w:tblBorders")
        for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
            borders.append(el(f"w:{side}", val="nil"))
        tbl_pr.append(borders)
        tbl_pr.append(el("w:tblLayout", type="fixed"))
        margins = el("w:tblCellMar")
        for side, value in (("top", 0), ("left", 72), ("bottom", 0), ("right", 72)):
            margins.append(el(f"w:{side}", w=value, type="dxa"))
        tbl_pr.append(margins)
        for col in tbl._tbl.tblGrid.findall(qn("w:gridCol")):
            col.set(qn("w:w"), str(cell_twips))
        for g, group in enumerate(groups):
            for kind, row in (("picture", tbl.rows[2 * g]), ("label", tbl.rows[2 * g + 1])):
                row._tr.get_or_add_trPr().append(el("w:cantSplit"))
                for c, cell in enumerate(row.cells):
                    tc_pr = cell._tc.get_or_add_tcPr()
                    for old in tc_pr.findall(qn("w:tcW")):
                        tc_pr.remove(old)
                    tc_pr.append(el("w:tcW", w=cell_twips, type="dxa"))
                    # The strips above the camera views differ in height, so the pictures
                    # sit on the bottom of their cells and the views line up.
                    tc_pr.append(el("w:vAlign", val="bottom" if kind == "picture" else "top"))
                    p = cell.paragraphs[0]
                    if c < len(group):
                        log, name, label = group[c]
                        if kind == "picture":
                            p.add_run().add_picture(str(root / log / name),
                                                    width=Emu(int(width_in * 914400)))
                        else:
                            run = p.add_run()
                            for i, line in enumerate(label.split("\n")):
                                if i:
                                    run.add_break()
                                run.add_text(line)
                    set_ppr(p, align="center", before=120 if kind == "picture" else 40,
                            after=0 if kind == "picture" else 60, keep_next=True,
                            keep_lines=True)
                    set_run_props(p, size=CAPTION_SIZE)
        return tbl._tbl

    def table(rows, widths):
        """A table in the report's style; widths in twips, summing to the text width."""
        if sum(widths) != TEXT_WIDTH_TWIPS:
            raise ValueError("column widths must sum to the text width")
        tbl = doc.add_table(rows=len(rows), cols=len(rows[0]))
        for col, width in zip(tbl._tbl.tblGrid.findall(qn("w:gridCol")), widths):
            col.set(qn("w:w"), str(width))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                cell = tbl.cell(r, c)
                tc_pr = cell._tc.get_or_add_tcPr()
                for old in tc_pr.findall(qn("w:tcW")):
                    tc_pr.remove(old)
                tc_pr.append(el("w:tcW", w=widths[c], type="dxa"))
                set_text(cell.paragraphs[0], [str(value)])
        style_table(tbl)
        # Rows never split across pages, a table of up to eight rows moves as one block, and
        # the last row keeps with the caption below it. normalize() puts keepNext in order.
        for r, row in enumerate(tbl.rows):
            row._tr.get_or_add_trPr().insert(0, el("w:cantSplit"))   # schema order: before tblHeader
            if len(rows) <= 8 or r == len(rows) - 1:
                for cell in row.cells:
                    for p in cell.paragraphs:
                        p._p.get_or_add_pPr().append(el("w:keepNext"))
        return tbl._tbl

    def run_el(text, italic=False, link=False):
        run = el("w:r")
        rpr = el("w:rPr")
        if italic:
            rpr.append(el("w:i", val="1"))
            rpr.append(el("w:iCs", val="1"))
        if link:
            rpr.append(el("w:color", val="0563C1"))
        rpr.append(el("w:sz", val=BODY_SIZE))
        rpr.append(el("w:szCs", val=BODY_SIZE))
        if link:
            rpr.append(el("w:u", val="single"))
        run.append(rpr)
        t = el("w:t")
        t.set(qn("xml:space"), "preserve")
        t.text = text
        run.append(t)
        return run

    def with_link(p, url):
        link = el("w:hyperlink")
        link.set(qn("r:id"), doc.part.relate_to(url, RT.HYPERLINK, is_external=True))
        link.append(run_el(url, link=True))
        p._p.append(link)
        return p


    def reference(segments, url):
        p = Paragraph(copy.deepcopy(t_reference), doc)
        for child in list(p._p):
            if child.tag != qn("w:pPr"):
                p._p.remove(child)
        for text, italic in segments:
            p._p.append(run_el(text, italic))
        link = el("w:hyperlink")
        link.set(qn("r:id"), doc.part.relate_to(url, RT.HYPERLINK, is_external=True))
        link.append(run_el(url, link=True))
        p._p.append(link)
        return p

    metrics = per_class_metrics(TEST_CM)
    macro_f1 = sum(m[3] for m in metrics) / len(metrics)
    correct = sum(TEST_CM[i][i] for i in range(len(CLASSES)))
    total = sum(map(sum, TEST_CM))
    accuracy = f"{100 * correct / total:.2f}%"
    withheld_right = sum(c[2] for c in CONFIDENCE.values())
    withheld_wrong = sum(c[3] for c in CONFIDENCE.values())
    answered = total - withheld_right - withheld_wrong
    answered_right = correct - withheld_right
    confidence_rows = [["Category", "Test images", "Median confidence when right",
                        "Below 0.6: right / wrong", "Answers at 0.6 or more that are right"]]
    for i, name in enumerate(CLASSES):
        images, median, low_right, low_wrong = CONFIDENCE[name]
        kept = images - low_right - low_wrong
        confidence_rows.append([name, str(images), f"{median:.3f}", f"{low_right} / {low_wrong}",
                                f"{TEST_CM[i][i] - low_right} of {kept}"])
    confidence_rows.append(["Total", str(total), f"{RIGHT_MEDIAN:.3f}",
                            f"{withheld_right} / {withheld_wrong}",
                            f"{answered_right} of {answered}"])

    # ==============================================================================
    # 1. INTRODUCTION
    # ==============================================================================
    emit(
        h1("1. INTRODUCTION", first=True),
        h2("1.1 Project Overview"),
        para("This project develops Harvs Rover, the group's camera-guided 4WD robot for the "
             "Object Sorting specialization. The robot sorts small electronic and workshop "
             "items into five categories: Boards, Power, Tools, Devices and Cables. A phone "
             "on the robot streams video to a laptop; the laptop finds an item and the "
             "container signs in each picture and decides one move at a time; and the "
             "robot's ESP32 controller drives the wheels and sounds a buzzer. The robot "
             "drives up to an item, sounds the buzzer so that a person can place the item "
             "in its front scoop, names the item's category, and drives to the container "
             "sign for that category. This SEE, DECIDE and ACT loop follows the prediction "
             "and inference workflow the group designed in Laboratory Activity 7 (Section "
             "2.2), and Section 6.7 states which parts of the sorting run have been shown on "
             "the floor."),
        para("The Computer Vision problem at the center of the project is multi-class image "
             "classification. The group assembled a dataset of 5,969 openly licensed "
             "photographs of the five categories, from the E-Tadweer Image Dataset (Sayed et "
             "al., 2026), Open Images (Kuznetsova et al., 2020) and Wikimedia Commons, and "
             "trained a convolutional neural network on it by transfer learning from "
             "EfficientNet-B0 (Tan & Le, 2019). Two detectors find the items on the floor "
             "and the container signs (Section 4.6). For the Midterm, the group trained a "
             "first classifier on a public dataset of material classes; for the Final it "
             "built this dataset of the robot's own five categories and trained a new model "
             "on it."),
        h2("1.2 Problem Description"),
        para("Sorting a mixed set of small electronic and workshop items, such as circuit "
             "boards, batteries, hand tools, phones and cables, is a repetitive task that is "
             "slow and inconsistent when done by hand. A robot that takes this task over has "
             "to decide where each item belongs, and it can only do that once it knows what "
             "the item is. An automated sorter therefore first needs a reliable way to tell "
             "what an item is from a camera picture alone."),
        para("This is difficult for a computer vision system for several reasons. Items of "
             "the same category vary widely: an Arduino board and a Raspberry Pi are both "
             "Boards, and a coin cell and a 9 V battery are both Power. Items of different "
             "categories can look alike: a wired mouse (Devices) and a phone charger "
             "(Cables) both trail a cable, and a sensor module looks like a small board. "
             "Items may also be partly hidden, photographed from any angle, or shown under "
             "changing lighting and backgrounds."),
        para("The problem statement for this project is: given a picture of one item, the "
             "system must assign it to exactly one of the five categories, report a "
             "confidence score, and generalize to pictures it has not seen during training. "
             "On the robot, the system must also drive the robot up to an item on the floor, "
             "name the item once a person has placed it in the scoop, and drive the "
             "robot to the container sign for that category, stopping safely whenever the "
             "video or the Wi-Fi link fails."),
        h2("1.3 Project Objectives"),
        from_template(t_general_lead, [("General objective: ", True, False)], size=BODY_SIZE),
        from_template(t_general, [
            "To design, train and evaluate a computer vision system that recognizes five "
            "categories of small electronic and workshop items from images and from a "
            "robot's camera, and to connect it to Harvs Rover, a camera-guided robot that "
            "carries each item to the container for its category."], size=BODY_SIZE),
        from_template(t_list_lead, [("Specific objectives:", True, False)], size=BODY_SIZE),
        *[numbered(text, t_objective) for text in [
            "To prepare a dataset of five categories (Boards, Power, Tools, Devices and "
            "Cables) with at least 150 images per category, divided into training, "
            "validation and testing sets so that no near copy of a test image is used in "
            "training.",
            "To apply image preprocessing (resizing and normalization) and data augmentation "
            "to prepare images for the model.",
            "To train a CNN classifier using transfer learning and tune it using the "
            "validation set.",
            "To evaluate the model on the held-out test set using accuracy, precision, "
            "recall, F1-score and a confusion matrix, with a target of at least 90% overall "
            "test accuracy.",
            "To implement the prediction and inference workflow of Laboratory Activity 7 on "
            "the laptop: read the robot's video, find the item and the container signs, "
            "decide one move at a time and send it to the robot over Wi-Fi.",
            "To keep the robot safe: stop it when the video or the link fails, steer around "
            "objects in its path to the container, and provide an emergency stop.",
            "To test the robot on the floor and in the course's Test 1 (Figure-8 line "
            "detection and tracking) and Test 2 (Object Sorting), and to measure its "
            "response time."]],
        h2("1.4 Scope and Limitations"),
        para("The project covers the Computer Vision model for Harvs Rover's five categories "
             "and the robot that uses it."),
        labeled("Classes/categories.",
                "Five categories of small electronic and workshop items: Boards, Power, "
                "Tools, Devices and Cables (Section 3.2). The dataset holds 5,969 images, "
                "at least 192 in every category, above the Final minimum of 150 per class."),
    )
    split_rows = [["Category", "Total images", "Training (70%)", "Validation (15%)",
                   "Testing (15%)"]]
    totals = [0, 0, 0, 0]
    for name in CLASSES:
        train, val, test = SPLIT[name]
        values = [train + val + test, train, val, test]
        totals = [a + b for a, b in zip(totals, values)]
        split_rows.append([name] + [f"{v:,}" for v in values])
    split_rows.append(["Total"] + [f"{v:,}" for v in totals])
    emit(
        table(split_rows, [1960, 1850, 1850, 1850, 1850]),
        caption("Table [split]. Category distribution and 70/15/15 split of the five-category "
                "dataset, by near-copy group (Section 3.5)."),
        para("The dataset is uneven: Devices contributes 2,297 images and Cables 192. The "
             "split keeps each category in about the same proportion inside the training, "
             "validation and testing sets, so no set is made easier or harder than the "
             "others by the imbalance."),
        labeled("Objects/targets.",
                "One item at a time: in a dataset image, one kind of item per photo; on the "
                "robot, one item on the floor in front of it and then in its scoop (several "
                "items from one Start are not in a counted trial; Section 5.4). The "
                "container signs stand upright on the floor, and other objects on the floor "
                "are obstacles on the way to a sign."),
        labeled("Visual tasks.",
                "Image classification to name the item's category with a confidence score "
                "(the five-class model); object detection to find the item and any object in "
                "the robot's path (YOLO26n; Ultralytics, 2026); and marker detection to find and "
                "measure the container signs (ArUco; Garrido-Jurado et al., 2014)."),
        labeled("Operating scope.",
                "Still images from the dataset, and the live video of the phone on the robot "
                "on an indoor floor with reasonable lighting. The phone streams to the "
                "laptop over a shared Wi-Fi network, and the laptop runs the vision and the "
                "decisions on its processor, with no graphics card."),
        para("Relevant limitations."),
        bullet("The labels come from the source datasets' folder names and the Commons search "
               "terms and were not checked by hand; the Open Images tool photos carry that "
               "dataset's human-verified labels. The images have no bounding boxes."),
        bullet("The images are public photographs, not pictures from the robot's camera, and "
               "794 of the 804 Tools images come from one source, Open Images. Cables is the "
               "smallest category, with 192 images."),
        bullet("The model can only output one of the five categories. An item outside them "
               "is forced into the closest one unless its score stays below the robot's "
               "acceptance level (Section 4.6)."),
        bullet("A person loads the item into the scoop and takes it out at the container; the "
               "robot has no arm or gripper."),
        bullet("The approach takes any object in the lower half of the picture as the item, "
               "so a box, a bin or a bottle can be chosen instead of the intended item "
               "(Section 6.7)."),
        bullet("The wheels have no encoders. Every move is a timed step, so the size of a "
               "turn depends on the floor, the battery and the timing of the laptop's commands (Section 8)."),
        bullet("The Wi-Fi link and the phone's video can drop; the robot then stops, and goes "
               "on only if the video returns within 10 s (Section 5.5)."),
        bullet("The container signs must stand upright. A sign laid flat on the floor was read "
               "in only 1 of 292 pictures, and the robot did not find it (Section 6.7)."),
        bullet("The five-class model named the item in the scoop right in seven of eight live "
               "trials, but the complete sort, starting from a loose item on the floor, has not "
               "yet been run in one trial, and the Figure-8 rule for Test 1 has not yet been run "
               "on the course track (Sections 6.6 and 6.7)."),
        h2("1.5 Group Project Specialization"),
        para("The group's assigned specialization is ", ("Object Sorting", True, False),
             ". The required Computer Vision task is to recognize the selected object "
             "categories so that a robot can sort them. The system must correctly identify "
             "the five categories from images and from the robot's camera and show a visible "
             "result (category and confidence score). The recognition results feed the "
             "decision logic and motor control of Harvs Rover, which carries each item to the "
             "container for its category (Sections 2.5 and 5.4)."),
    )

    # ==============================================================================
    # 2. SYSTEM DESIGN AND ARCHITECTURE
    # ==============================================================================
    lab7_rows = [
        ["Stage", "Laboratory Activity 7 design", "As built and tested"],
        ["Model loading",
         "A YOLOv8n detector in ONNX format, trained on phone images of the five "
         "categories and loaded once with OpenCV DNN.",
         "YOLO26n trained on the 80 COCO classes (Lin et al., 2014), loaded once with "
         "Ultralytics. No detector was trained on the five categories, so the five-class "
         "model names the item once it is in the scoop (Section 4.6)."],
        ["Input acquisition",
         "The latest frame of the phone's Wi-Fi video, turned upright; stop if the feed "
         "stalls.",
         "The same: the newest picture of the phone's video stream, turned upright. The "
         "robot stops when the newest picture is more than 1 s old."],
        ["Preprocessing",
         "Longer side scaled to 640 pixels and padded to 640 × 640; BGR to RGB; pixel "
         "values divided by 255.",
         "Ultralytics prepares the picture for the detector at an image size of 640. For "
         "the five-class model, the scoop region is cut out, resized to 224 × 224 and "
         "normalized with the ImageNet mean and standard deviation."],
        ["Confidence",
         "A candidate needs a score of at least 0.70.",
         "An object counts from a score of 0.25. The five-class model must give the same "
         "category at 0.6 or more on three pictures in a row."],
        ["Postprocessing",
         "Non-maximum suppression at an overlap of 0.5; the largest box is chosen; no "
         "choice while two boxes are nearly the same size.",
         "Ultralytics' own postprocessing, with its default settings. The largest box is "
         "chosen if its bottom edge is in the lower half of the picture and it lies outside "
         "the scoop; a second box at 0.9 of its area or more is a tie, and the robot waits."],
        ["Steering",
         "L or R when the box center is more than 0.08 from the middle, F until the bottom "
         "edge reaches 0.75, then S and a beep; a move is sent after three frames agree.",
         "Short steps instead of agreeing frames: a 0.10 s turn or a 0.30 s forward step, "
         "then a 0.5 s stop and a fresh picture. A turn when the center is more than 0.10 "
         "from the middle; arrival at the item when its bottom edge reaches 0.70 to 0.75, "
         "and at a sign when it fills 0.36 of the picture width."],
        ["Load",
         "The item's box stays in the scoop zone for three frames; its class is the "
         "category.",
         "The scoop must differ from a photo of it taken empty and then hold still for 3 s, "
         "or hold the item already at Start; the robot then stays stopped until the "
         "five-class model names the item."],
        ["Deliver",
         "Steer to the category's marker with the same rule; scan when it is not "
         "visible; stop at the stop line.",
         "The same, and objects in the path are steered around (Section 5.4). At the sign "
         "the robot beeps until the item is taken out."],
        ["Output",
         "An HTTP request to the ESP32 after each fresh result; yellow light for motion, "
         "red for stop; a Stop button on the laptop page.",
         "The same: one command every 0.1 s, a buzzer and a blue light while a person is "
         "needed, and Start and Stop buttons on the laptop's page (Section 5.5)."],
    ]
    emit(
        h1("2. SYSTEM DESIGN AND ARCHITECTURE"),
        h2("2.1 Overall System Architecture"),
        para("Figure [hardware] shows the system architecture of Harvs Rover, drawn for the "
             "group's Laboratory Activity 7. The phone faces forward over the front scoop and "
             "streams video over Wi-Fi to the laptop. The laptop runs the detectors and the "
             "five-class model, decides one move at a time and sends it to the robot's ESP32 "
             "controller as a Wi-Fi command. The ESP32 drives the left and right wheel pairs "
             "through an L298N motor driver and sounds the buzzer."),
        figure("harvs-rover-hardware.png"),
        caption("Figure [hardware]. System architecture of Harvs Rover, from Laboratory "
                "Activity 7."),
        para("The laptop, the phone and the ESP32 join the same Wi-Fi network, and no part of "
             "the vision runs on the robot itself: the robot only moves and beeps on the "
             "laptop's requests, and stops by itself when they stop arriving (Section 5.5). "
             "The five-class model the laptop uses is made offline by the training pipeline "
             "of Section 2.2: the images are indexed and split, turned into features by "
             "EfficientNet-B0, and used to train the five-class layer, which is then "
             "evaluated once on the test set."),
        h2("2.2 Computer Vision Workflow"),
        para("The Computer Vision system performs the following sequence of operations:"),
        step("Dataset preparation.",
             "Collect the five categories' images from E-Tadweer, Open Images and Wikimedia "
             "Commons into one folder per category, index each image by its SHA-256 and a "
             "difference hash, and drop exact copies."),
        step("Dataset splitting.",
             "Group near copies, then split each category's groups about 70/15/15 into "
             "training, validation and testing sets, before any augmentation, so that no "
             "test or validation image (or a near copy of it) is seen during training."),
        step("Preprocessing.",
             "Resize every image to 224 × 224 pixels, convert it to RGB and normalize it with "
             "the ImageNet mean and standard deviation."),
        step("Data augmentation (training set only).",
             "Make two changed copies of each training image with random crops, flips, "
             "turns, color changes and blur."),
        step("Model construction.",
             "Use EfficientNet-B0 pre-trained on ImageNet as a fixed feature extractor, "
             "followed by a five-class linear layer."),
        step("Training.",
             "Train the linear layer on the extracted features with the L-BFGS optimizer and "
             "class-balanced cross-entropy, choosing the weight decay on the validation set "
             "(Section 4.4)."),
        step("Evaluation.",
             "Run the final model once on the untouched test set and compute accuracy, "
             "per-class precision, recall and F1-score, and a confusion matrix."),
        step("Recognition and visual output.",
             "On the robot, cut the scoop region out of each new picture, apply the same "
             "preprocessing, run the model, and accept a category when it scores at least 0.6 "
             "on three pictures in a row; the laptop's page shows the category and its "
             "score."),
        para("The group designed the robot's prediction and inference workflow in Laboratory "
             "Activity 7. Table [lab7] sets each stage of that design beside the way it was "
             "built; the differences come from the floor trials in Section 6.7."),
        table(lab7_rows, [1750, 3600, 4010]),
        caption("Table [lab7]. The prediction and inference workflow of Laboratory Activity 7 "
                "and the workflow as built."),
        para("The largest change is in the first row. Without a detector trained on the five "
             "categories, the robot finds the item with a detector that knows everyday "
             "objects, and names its category only once it is in the scoop, where the "
             "five-class model sees it close up and on a known background."),
        h2("2.3 Hardware Components"),
        para("Listed below are the hardware components of Harvs Rover."),
        table([["Component", "Specification / Model", "Purpose"],
               ["Robot camera", "Smartphone running DroidCam, facing forward over the front "
                                "scoop", "Streams video over Wi-Fi to the laptop"],
               ["Processing computer", "Laptop with an AMD Ryzen 5 PRO 5650U processor; no "
                                       "graphics card used",
                "Runs the detectors, the five-class model and the decisions; trained the "
                "five-class model"],
               ["Robot controller", "ESP32 board",
                "Receives the laptop's Wi-Fi commands, drives the motor driver, buzzer and "
                "lights, and stops the motors after 0.6 s without a command"],
               ["Motor driver", "L298N", "Drives the left and right wheel pairs"],
               ["Chassis", "4WD chassis with a front scoop",
                "Carries the camera phone and the item"],
               ["Signals", "Buzzer on GPIO23; green, yellow, red and blue lights",
                "Call a person and show the robot's state"],
               ["Power source", "Motor battery with a switch",
                "Powers the motors; the switch cuts them by hand"],
               ["Containers", "Printed signs with ArUco markers 20 to 24",
                "Mark the container of each category"],
               ["Network", "Shared Wi-Fi network",
                "Connects the phone, the laptop and the ESP32"]],
              [2200, 3400, 3760]),
        caption("Table [hardware]. Hardware components of Harvs Rover."),
        para("The robot carries no processor for vision. One laptop does the inference and "
             "the decisions, and the ESP32 only carries out the laptop's commands and stops "
             "the motors by itself when they stop."),
        h2("2.4 Software and Development Tools"),
        para("The system is implemented in Python using open-source libraries, with the "
             "robot's controller programmed in Arduino C++. All external datasets, libraries "
             "and pre-trained models are acknowledged in the References."),
        table([["Software / Tool", "Version", "Purpose"],
               ["Python (Python Software Foundation, n.d.)", "3.12",
                "Main programming language for data preparation, training, evaluation and "
                "the robot loop"],
               ["PyTorch", "2.16.0 (processor build)",
                "Extracts the image features, trains the five-class layer, and runs the "
                "five-class model and the detector"],
               ["torchvision", "0.29.2", "EfficientNet-B0 with ImageNet weights, and the "
                                         "augmentation transforms"],
               ["Ultralytics (YOLO26n)", "8.4.244",
                "Loads the YOLO26n detector (COCO classes) and finds the item and objects in "
                "the robot's path"],
               ["OpenCV (Bradski, 2000)", "5.1.0 (as recorded in the run logs)",
                "Finds the signs' ArUco markers (dictionary DICT_4X4_50) and compares the "
                "scoop with its empty look"],
               ["DroidCam", "Phone app",
                "Streams the robot phone's camera to the laptop as MJPEG video over Wi-Fi"],
               ["ESP32 firmware", "firmware/HarveyRobot",
                "Receives the laptop's commands over Wi-Fi, drives the motors, buzzer and "
                "lights, and stops the motors when commands stop arriving"],
               ["E-Tadweer Image Dataset", "Version 1 (Mendeley Data), CC BY 4.0",
                "5,055 images: the Battery, PCB, Mobile, Mouse and Cable folders"],
               ["Open Images", "V5, CC BY 2.0",
                "794 tool photos with human-verified labels"],
               ["Wikimedia Commons", "Per-image open licenses", "120 images found by search"]],
              [2400, 2600, 4360]),
        caption("Table [software]. Software, development tools and datasets, with the versions "
                "used."),
        para("The PyTorch, torchvision and Ultralytics versions are pinned in the repository's "
             "requirements-detector.txt, and the OpenCV version is the one the robot loop "
             "recorded in every run log. The last three rows are not software: the datasets "
             "are listed with their licenses because the model depends on them."),
        h2("2.5 Robot Integration and SEE-DECIDE-ACT Workflow"),
        para("Harvs Rover runs the SEE, DECIDE and ACT loop on the laptop once every 0.1 s. "
             "SEE: the laptop takes the newest picture from the phone and turns it upright. "
             "DECIDE: the policy for the current phase finds its target in the picture and "
             "chooses one command, L, R, F or S, with a speed and a reason that is written to "
             "the run's log. ACT: the laptop sends the command to the ESP32 over Wi-Fi, and "
             "the ESP32 drives the wheels until the next command or its own 0.6 s timeout."),
        para("Figure [phases] shows the phases a sorting run moves through. In the build, "
             "approach is a leg toward the item in view, load is a wait for the scoop "
             "to change and then hold still, and deliver is a second leg toward the container "
             "sign. When the scoop already holds an item at the start, the robot names it and "
             "goes straight to its sign. With the approach switched off, as in trials 10 to "
             "14 (Section 6.7), the robot holds still until a person puts an item in the "
             "scoop. Once the item is taken out at the sign, the robot holds "
             "still and the run is done; if the scoop looks empty again on the way, the robot "
             "starts over from the item."),
        figure("harvs-rover-phases.png"),
        caption("Figure [phases]. The three phases of a sorting run, adapted from Laboratory "
                "Activity 7."),
    )

    # ==============================================================================
    # 3. DATASET
    # ==============================================================================
    emit(
        h1("3. DATASET"),
        h2("3.1 Dataset Description"),
        para("The Computer Vision system is developed and evaluated on a dataset the group "
             "assembled for Harvs Rover's five categories: 5,969 openly licensed photographs "
             "of small electronic and workshop items. 5,055 come from the E-Tadweer Image "
             "Dataset (Sayed et al., 2026), a public image set of electronic "
             "items; 794 are tool photos from Open Images (Kuznetsova et al., 2020); and 120 "
             "come from Wikimedia Commons and Open Images searches. Each image carries one "
             "category label for the whole image, and the photographs vary in camera, "
             "background, lighting and distance, as the robot's own pictures do."),
        h2("3.2 Target Classes / Categories"),
        para("The group uses five categories, the number the Final requires, each above the "
             "Final minimum of 150 images."),
        table([["Category", "Example items", "Sources", "Number of Samples"],
               ["Boards", "Arduino-style and Raspberry Pi boards, small modules, sensors",
                "E-Tadweer PCB 1,201; Commons 23", "1,224"],
               ["Power", "AA and AAA, 9 V, D and C, 18650 and coin cells",
                "E-Tadweer Battery 1,452", "1,452"],
               ["Tools", "Scissors, drills, hammers, wrenches, screwdrivers",
                "Open Images 794; Commons 10", "804"],
               ["Devices", "Smartphones, keypad phones, computer mice, calculators",
                "E-Tadweer Mobile and Mouse 2,219; Commons and Open Images 78", "2,297"],
               ["Cables", "USB cables, phone chargers, loose wires, Ethernet cables",
                "E-Tadweer Cable 183; Commons 9", "192"],
               ["Total", "", "", "5,969"]],
              [1400, 3360, 3000, 1600]),
        caption("Table [categories]. Target categories, their sources and sample counts."),
        para("Every category is above the Final minimum: the smallest, Cables, has 192 "
             "images. Appendix A lists the five most common kinds of photo in each "
             "category."),
        h2("3.3 Dataset Collection and Source"),
        para("The E-Tadweer Image Dataset is published on Mendeley Data under a CC BY 4.0 "
             "license (https://doi.org/10.17632/bndsgcspbx.1). Five of its folders are mapped "
             "to the robot's categories: Battery to Power, PCB to Boards, Mobile and Mouse to "
             "Devices, and Cable to Cables; its Keyboard and Laptop folders are not used. "
             "Because E-Tadweer has no tools, the Tools category comes from Open Images: "
             "photos with a human-verified label Screwdriver, Drill, Wrench, Scissors, Hammer "
             "or Chisel, all CC BY 2.0. The remaining images were found on Wikimedia Commons "
             "and Open Images by search."),
        para("The repository credits every file with its source page, author, license and "
             "credit line in dataset/five-classes/manifest.csv and "
             "manifest-open-images-tools.csv (6,137 files in all); the images themselves are "
             "not stored in the repository. The training run read the dataset folder on the "
             "robot's laptop, where it found 5,971 images, and dropped 2 exact copies, "
             "keeping 5,969. The E-Tadweer and Commons labels come from folder names and "
             "search terms and were not checked by hand."),
        h2("3.4 Dataset Distribution"),
        para("The dataset is imbalanced: Devices holds 2,297 of the 5,969 images (38%), "
             "Power 1,452 (24%), Boards 1,224 (21%), Tools 804 (13%) and Cables 192 (3%), "
             "about 12 times fewer than Devices (Table [split] in Section 1.4). The imbalance "
             "is handled in training with class-balanced cross-entropy, which weights each "
             "category by the inverse of its number of training images (Section 4.4), and "
             "the results report the mean per-class accuracy beside the overall accuracy, so "
             "that a weak small category cannot hide behind a strong large one."),
        h2("3.5 Training, Validation, and Testing Sets"),
        para("The 5,969 images are split about 70% training, 15% validation and 15% testing "
             "within each category (seed 42), by near-copy group. Two images are near copies "
             "when their 272-bit difference hashes differ in at most 8 bits in any flip or "
             "quarter turn, and a group of near copies always lands in one set, so a flipped "
             "or re-saved copy of a test image never sits in training. The 5,969 images form "
             "5,748 such groups; the largest holds 113 images. See Table [split] (Section 1.4) "
             "for the full per-category breakdown: 4,175 training, 897 validation and 897 "
             "testing images."),
        labeled("Training set (4,175 images).",
                "Used to train the five-class layer, each image with two augmented copies."),
        labeled("Validation set (897 images).",
                "Used only to choose the weight decay; never used to train the layer."),
        labeled("Testing set (897 images).",
                "Held out completely and evaluated exactly once, after training is finished, "
                "to report the accuracy and other metrics in Section 6."),
        h2("3.6 Dataset Preparation and Preprocessing"),
        labeled("Decoding and caching.",
                "Images are read as RGB, and a copy with its shorter side at 288 pixels is "
                "cached so that a second run reads only new images."),
        labeled("Resizing.",
                "Every image is resized to 224 × 224 with bilinear filtering. It is "
                "squeezed rather than cut to a square, so an item at the edge of the picture "
                "is not lost."),
        labeled("Normalization.",
                "Pixel values are scaled to 0 to 1 and normalized with the ImageNet channel "
                "means (0.485, 0.456, 0.406) and standard deviations (0.229, 0.224, 0.225) "
                "that the pre-trained EfficientNet-B0 expects."),
        labeled("Augmentation (training set only).",
                "Each training image gives two changed copies: a random crop of 40 to 100% "
                "of its area, horizontal and vertical flips, a turn of up to 25 degrees, "
                "brightness, contrast and saturation changes of up to 35%, a 5% chance of "
                "gray, and a 30% chance of blur. The validation and testing images are left "
                "untouched."),
    )

    # ==============================================================================
    # 4. COMPUTER VISION METHODOLOGY
    # ==============================================================================
    wd_rows = [["Weight decay", "Validation accuracy", "Validation mean per-class accuracy"]]
    wd_rows += [[wd, acc, mpc + (" (chosen)" if wd == "1e-2" else "")]
                for wd, acc, mpc in WEIGHT_DECAYS]
    params_rows = [["Parameter", "Value", "Notes"],
                   ["Classes", "5 (Boards, Power, Tools, Devices, Cables)",
                    "fixed order used for argmax to label; signs 20 to 24"],
                   ["Input size", "224 × 224 × 3", "ImageNet mean and standard deviation"],
                   ["Backbone", "EfficientNet-B0, ImageNet weights", "kept fixed; 1,280 features"],
                   ["Head", "Linear(1280, 5)", "trained with L-BFGS"],
                   ["Loss", "class-balanced cross-entropy", "weights inverse to category size"],
                   ["Weight decay", "1e-2", "chosen on the validation set (Table [wd])"],
                   ["Augmentation", "2 copies per training image", "crop, flip, turn, color, blur"],
                   ["Random seed", "42", "used for the split and the training"],
                   ["Acceptance on the robot", "score ≥ 0.6 on 3 pictures in a row",
                    "no time limit; Section 4.6"]]
    emit(
        h1("4. COMPUTER VISION METHODOLOGY"),
        h2("4.1 Computer Vision Approach"),
        para("The group uses supervised image classification via transfer learning rather "
             "than a classical (non-learning) algorithm or training a CNN from scratch. "
             "EfficientNet-B0 (Tan & Le, 2019), pre-trained on ImageNet (Deng et al., 2009), "
             "gives general visual features (edges, textures, shapes) that a new five-class "
             "layer maps to the robot's categories. The backbone is kept fixed, so its "
             "features are computed once and only the last layer is trained; this lets the "
             "whole training run, and the recognition on the robot, run on the laptop's "
             "processor."),
        para("Finding objects on the floor is a detection task, done with YOLO26n, a small "
             "detector pre-trained on the 80 COCO classes (Lin et al., 2014; Ultralytics, "
             "2026). The container signs are found by their ArUco markers (Garrido-Jurado et "
             "al., 2014), black and white squares that each encode a number and need no "
             "training."),
        h2("4.2 Image Processing / Preprocessing"),
        para("See Section 3.6 for the preprocessing pipeline (RGB decoding, resizing to "
             "224 × 224, ImageNet normalization and training-only augmentation). Training and "
             "the robot prepare a picture with the same function (prepare_picture in "
             "src/robot/item_class.py), so the model sees the robot's pictures the way it was "
             "trained on its own. On the robot, the scoop region of the upright picture (from "
             "10% to 77% of its width and from 84.5% to 99.5% of its height) is cut out "
             "first, because the floor above the scoop changed the model's answer on "
             "recorded robot video. When a photo of the empty scoop has been saved, the cut "
             "is the part of the scoop that differs from it instead (Section 4.6)."),
        h2("4.3 Model / Algorithm"),
        para("The model (build_model() in src/robot/item_class.py) is EfficientNet-B0 from "
             "torchvision (TorchVision maintainers and contributors, 2016), with ImageNet "
             "weights and its 1,000-class layer replaced, running in PyTorch (Paszke et al., "
             "2019):"),
        bullet("EfficientNet-B0 backbone: turns a 224 × 224 picture into 1,280 numbers "
               "(global average pooling of its last feature maps), kept fixed."),
        bullet("Linear(1280, 5): the new classification layer, giving one score per "
               "category."),
        bullet("Softmax: turns the five scores into probabilities; the highest is the "
               "predicted category and its probability the confidence."),
        h2("4.4 Model Training / Development"),
        para("The features of every image, and of each training image's two augmented copies, "
             "are computed once by the fixed backbone. The five-class layer is then trained on "
             "them with the L-BFGS optimizer (Liu & Nocedal, 1989; up to 500 iterations, "
             "strong Wolfe line search) and cross-entropy weighted so that each category "
             "counts equally, plus a weight decay penalty. The weight decay was chosen on the "
             "validation set from the five values in Table [wd]."),
        table(wd_rows, [2400, 3000, 3960]),
        caption("Table [wd]. Weight decay of the five-class layer, chosen on the validation "
                "set."),
        para("Overall validation accuracy peaks at 1e-3, but the mean per-class accuracy, "
             "which counts the small Cables category as much as Devices, rises with the "
             "weight decay and is highest at 1e-2, 0.9688; that value was chosen. On an AMD "
             "Ryzen 5 PRO 5650U laptop processor with 6 threads and no graphics card, the "
             "first run read 12,374 pictures (each training image and its two changed copies) "
             "in 490 s and took 560 s in all. Later runs read only pictures not yet "
             "seen: the run that made this model read 1,918 in 91 s and took 177 s in all."),
        h2("4.5 Model Parameters and Configuration"),
        table(params_rows, [2600, 3700, 3060]),
        caption("Table [params]. Model parameters and configuration used by the final "
                "implementation."),
        para("The acceptance rule in the last row is the robot's reject option (Geifman & "
             "El-Yaniv, 2017): a picture whose best score is below 0.6 gives no answer, and "
             "the robot names the item only when three pictures in a row agree."),
        h2("4.6 Detection / Recognition Process"),
        para("Each picture from the robot's phone is turned upright and passed to two "
             "detectors. YOLO26n (image size 640, boxes from a score of 0.25) finds objects on the "
             "floor; the item is the largest box whose bottom edge lies in the lower half of "
             "the picture and that is not part of the robot's own scoop. The ArUco detector "
             "finds the container signs' markers and gives each sign's center and width as "
             "fractions of the picture."),
        para("Once a person has placed the item in the scoop: camera picture, then cut out "
             "the part of the scoop that differs from a photo of it taken empty, made at "
             "least 0.75 as tall as it is wide so that an item standing above the scoop is "
             "read whole, then resize to 224 × 224 and normalize, then the five-class "
             "model, then take the category with the highest probability; if that "
             "probability is at least 0.6 and the same category wins on three pictures in a "
             "row, the category is accepted and its marker number (20 for Boards, 21 Power, "
             "22 Tools, 23 Devices, 24 Cables) becomes the target of the deliver leg. Until "
             "then the robot stays stopped and keeps naming; after 10 s the reason says it is "
             "still trying. An item the model cannot name is therefore never taken to a "
             "guessed container (Section 5.3 describes what the laptop shows meanwhile). "
             "Without the empty photo, the robot reads a fixed region over the scoop."),
    )

    # ==============================================================================
    # 5. SYSTEM IMPLEMENTATION
    # ==============================================================================
    rules_rows = [
        ["Situation in the picture", "Command", "Example reason in a run log"],
        ["No picture newer than 1 s", "S (fault)", "video stale"],
        ["First picture too dark to see the scoop", "S", "picture too dark to see the "
                                                         "scooper: waiting"],
        ["Target more than 0.10 of the width off the middle",
         "L or R: one 0.10 s turn step at speed 105",
         "arduino left of the middle by 0.31: L step of 0.10 s"],
        ["Target centered and not yet close", "F: one 0.30 s step at speed 160",
         "arduino centered, bottom 0.64: F step of 0.30 s"],
        ["After any step", "S, then wait 0.5 s for a picture taken after the stop",
         "settling: waiting for a picture taken after the stop"],
        ["Item's bottom edge at 0.70 of the picture height or lower",
         "S; beep about once a second; blue light", "arrived: arduino bottom 0.74"],
        ["An item already in the scoop at Start", "S; naming starts before any move",
         "naming the item: Devices 1.00, 1 of 3 pictures agree"],
        ["Scoop differs from its empty photo (14% or more of its pixels) and still for 3 s",
         "S; naming starts", "arrived: an item is in the scooper"],
        ["Fewer than 3 pictures in a row agree at 0.6 or more", "S",
         "naming the item: Devices 0.64, 2 of 3 pictures agree"],
        ["Still no category after 10 s", "S; naming goes on",
         "item not named after 10 s: still trying, Tools 0.55"],
        ["3 pictures in a row agree at 0.6 or more", "Deliver leg to that category's sign",
         "item named Tools (1.00): container is sign 22"],
        ["The scoop's look changes on the way to the sign", "S; name the item again",
         "another item is in the scooper: naming it again"],
        ["Sign not seen on 3 pictures in a row", "Scan: one turn step",
         "sign 20 not in view: scanning: L step of 0.10 s"],
        ["Object in the path: bottom edge below the middle of the picture, inside the "
         "middle 0.3 to 0.7 of the width",
         "Turn steps away from it, then 2 forward steps, then look for the sign",
         "bottle in the way at 0.24 of the width: turning right: R step of 0.10 s"],
        ["Object still in the path after 6 turn steps", "S, hold",
         "bottle still in the way after 6 turns: holding"],
        ["Sign at least 0.36 of the picture width",
         "S; beep until the scoop matches its empty photo for 1 s, for at most 60 s",
         "arrived: sign 20 width 0.46"],
        ["Item out of the scoop at the sign", "S; the run is done",
         "done: arrived: the item is out of the scooper"],
    ]
    emit(
        h1("5. SYSTEM IMPLEMENTATION"),
        h2("5.1 Computer Vision Implementation"),
        para("The training pipeline is src/training/train_five_class.py. It indexes and "
             "splits the images, computes the features, chooses the weight decay, scores the "
             "test set once and writes the model to models/five_class/ "
             "(five_class_efficientnet_b0.pt, with its class order and settings in "
             "five_class.json) and its measurements to results/five_class/. The robot loads "
             "the model once through ItemClassifier in src/robot/item_class.py, which "
             "prepares each picture with the same function as training."),
        para("The robot software is in src/robot/ (the laptop loop) and firmware/HarveyRobot/ "
             "(the ESP32). run.py starts a live run: once per 0.1 s tick it reads the phone's "
             "video, calls the sorting mission (sort_mission.py, built on mission.py, with "
             "goto_sign.py for the sign leg), sends the chosen command to the ESP32, writes "
             "every decision to a log file and records the video. A watch mode runs the same "
             "loop with the motors off, for camera-only checks. All of it is published in the "
             "project repository (Appendix E)."),
        h2("5.2 Input and Camera Processing"),
        para("The robot's input is the phone's DroidCam video, read over Wi-Fi as an MJPEG "
             "stream. The laptop keeps only the newest picture, so a slow step never works on "
             "an old view, and turns it upright, so that left and right in the picture match "
             "the robot's own. If the stream stops, the laptop reconnects, and a picture more "
             "than 1 s old stops the robot. A run can also be replayed from its recorded "
             "video, with no robot and no network, which is how the five-class model was "
             "checked on the robot's own video (Section 6.5)."),
        h2("5.3 Visual Output"),
        para("The laptop serves a page that shows the live picture with the detector's boxes "
             "drawn on it: the target thicker and in yellow, the other signs in green, an "
             "object in the way in red, and the item carried in the scoop in orange. Beside "
             "the picture the page shows the command, its reason, a Start button that begins "
             "a fresh run and a Stop button. While the item is named, the box "
             "over the scoop is labeled with the category the model reads, and the reason "
             "gives its score and how many pictures agree, for example \"naming the item: "
             "Devices 0.64, 2 of 3 pictures agree\". Every run also saves about one picture a "
             "second, and one at each change of move, with the same boxes and a strip naming "
             "the command and its reason, and the log records every decision. Figure [output] "
             "shows two of these pictures, from the floor trials of Section 6.7."),
        pictures(OUTPUT_PICTURES, 2.2),
        caption("Figure [output]. Two pictures saved by the robot, with the laptop's "
                "annotations. The strip above each picture names the command, its reason and "
                "the timing of the decision; its clock is UTC."),
        h2("5.4 Decision Logic"),
        para("Each tick, the policy for the current leg turns what it sees into one command. "
             "Table [rules] lists the rules in the order a sorting run meets them, each with a "
             "reason taken from a real run log. The robot moves in short steps and looks "
             "again after each one, so that each decision comes from a picture taken while "
             "the robot stands still."),
        table(rules_rows, [3500, 2900, 2960]),
        caption("Table [rules]. Decision rules of the sorting run."),
        para("The approach uses the turn, forward and settling rules with the item as the "
             "target, then the item's arrival and the loading rules; the deliver leg uses the "
             "same turn, forward and settling rules with the sign as the target, and the scan. "
             "When the first picture already shows something in the scoop, the robot skips the "
             "approach. When the sign disappears behind an object it was just seen past, the "
             "robot goes around that object, at most three times. A box counts as part of the "
             "robot, never as an item or an obstacle, when at least half of it lies in the "
             "scoop region or its bottom edge is below 0.92 of the picture height, and a box "
             "that holds a whole sign the camera reads is that sign's paper, never an "
             "obstacle."),
        para("The newest build can also deliver several items from one Start. It splits the "
             "part of the scoop that differs from the empty photo into separate patches, one "
             "per item, names each, and delivers the surest reading first. At the sign the "
             "beeping ends once that item's own place matches the empty photo for 1 s; when "
             "the scoop then holds still for 3 s with items left, the robot names the next "
             "item and looks for its sign. Items touching each other read as one. This was "
             "checked on test pictures and in a replay of the loop. On the afternoon of "
             "December 19 the robot also counted two items in its scoop (log "
             "live-20261219-154013-168689), outside the counted trials of Section 6.7."),
        h2("5.5 Robot Control and Safety"),
        para("The ESP32 serves a small web interface on the shared Wi-Fi network. The "
             "laptop's command is GET /cmd?d=X&s=N, where d is L, R, F or S and s is a speed "
             "from 0 to 255. The laptop waits at most 200 ms for the reply; a missed reply is "
             "logged, and the next tick goes on. F drives both wheel pairs forward; L turns "
             "the robot in place by driving the left pair backward and the right pair "
             "forward; R does the reverse; S stops. A start boost of full power for 150 ms "
             "gets the wheels turning before the requested speed takes over. Other requests "
             "sound the buzzer (/beep), switch the blue light (/blue), report the robot's "
             "state (/health) and set its Wi-Fi network (/wifi)."),
        para("Safety and emergency stop.", keep_next=True),
        bullet("Stop button on the laptop's page: ends the run and sends S at once. The Start "
               "button begins a run only while the loop is stopped."),
        bullet("Motor battery switch on the robot: cuts the motors by hand, whatever the "
               "software does."),
        bullet("Watchdog on the ESP32: the motors stop when no command arrives for 0.6 s, so "
               "a crashed or closed laptop program, or a Wi-Fi drop, stops the robot."),
        bullet("Stale video: the laptop sends S when the newest picture is more than 1 s old "
               "or the picture freezes. When a lost or late picture is followed by a fresh one "
               "within 10 s and the robot answers a stop, the run goes on where it was; "
               "otherwise the robot stays stopped until the operator starts it again."),
        bullet("Short steps: no move lasts longer than 0.30 s before the robot stops and "
               "looks again."),
        bullet("Lights: green when the robot is ready on Wi-Fi, yellow while driving, red when "
               "stopped or stopped by the watchdog, and blue when a person is needed."),
    )

    # ==============================================================================
    # 6. TESTING AND EVALUATION
    # ==============================================================================
    prf_rows = [["Category", "Precision", "Recall", "F1-score", "Test images"]]
    prf_rows += [[n, f"{p:.4f}", f"{r:.4f}", f"{f:.4f}", str(a)] for n, p, r, f, a in metrics]
    cm_rows = [["True \\ predicted"] + CLASSES]
    cm_rows += [[CLASSES[i]] + [str(v) for v in TEST_CM[i]] for i in range(len(CLASSES))]
    trial_rows = [["Trial", "What was tried", "What happened", "Arrived"]]
    trial_rows += [[str(i), what, result, arrived]
                   for i, (_, _, what, result, arrived) in enumerate(TRIALS, 1)]
    sort_rows = [["Trial", "Item in the scoop", "Named (confidence, time after Start)",
                  "What happened", "Arrived"]]
    sort_rows += [[str(i), item, named, what, arrived]
                  for i, (_, _, _, item, named, what, arrived)
                  in enumerate(SORT_TRIALS, len(TRIALS) + 1)]
    emit(
        h1("6. TESTING AND EVALUATION"),
        h2("6.1 Computer Vision Testing"),
        para("The trained model is evaluated exactly once on the 897-image testing set "
             "(Section 3.5), which was never used to train the layer or to choose the weight "
             "decay. The training script scores the test images after the weight decay is "
             "chosen, takes the category with the highest probability for each and compares "
             "it with the true category. The saved model was also run the robot's way, by "
             "ItemClassifier on each original test file. The robot is tested in floor trials, "
             "each logged decision by decision (Sections 6.6 and 6.7)."),
        h2("6.2 Evaluation Metrics"),
        para("Overall accuracy, mean per-class accuracy, per-class precision, recall and "
             "F1-score, macro F1 and a confusion matrix are computed for the model. For the "
             "robot, the measures are whether each trial reached its target, how long it took, "
             "and the response time of each part of the loop: the age of the picture used, "
             "the time to decide, and the time for the robot to answer a command (Section "
             "7.5)."),
        h2("6.3 Training, Validation, and Testing Results"),
        para("Final test-set results:"),
        labeled("Test accuracy:", f"{accuracy} ({correct} of {total} test images correctly "
                                  "classified)."),
        labeled("Mean per-class accuracy:", "96.00%."),
        labeled("Macro F1:", f"{macro_f1:.3f}."),
        table(prf_rows, [2160, 1800, 1800, 1800, 1800]),
        caption("Table [prf]. Per-category precision, recall and F1-score on the test set."),
        para("This exceeds the 90% test-accuracy objective stated in Section 1.3. On the "
             "validation set the model scored 97.32% accuracy and 96.88% mean per-class "
             "accuracy, close to its test results (Appendix B)."),
        table(cm_rows, [2160, 1440, 1440, 1440, 1440, 1440]),
        caption("Table [cm]. Confusion matrix on the 897-image test set (rows: true "
                "category)."),
        para("Most common mistakes (true category misread as predicted category, with "
             "count): Power misread as Devices (5), Boards misread as Power (4), Cables "
             "misread as Devices (3), and Tools, Devices and Boards misread as Cables (2, 2 "
             "and 1). Run the robot's way, on the original image files, the model is right on "
             "878 of the 897 test images."),
        h2("6.4 Sample Detection / Recognition Results"),
        para(f"{total - correct} of the {total} test images ({100 * (total - correct) / total:.1f}%) "
             f"were misclassified ({total} total minus {correct} correct). Devices is "
             "recognized most reliably (341 of 345 correct), while Cables is most often "
             "confused, with Devices (3 of 29 Cables images). Appendix C lists all "
             f"{total - correct} misread test images with their true and predicted categories, "
             "the confidence of the wrong prediction and their source. By source, 16 of "
             "the 22 are E-Tadweer images, 3 are Open Images tool photos and 3 are Wikimedia "
             "Commons images."),
        para(f"Most wrong answers are uncertain, which is what the robot's 0.6 acceptance level "
             f"relies on. Table [confidence] applies that level to single test images: it "
             f"gives no answer for {withheld_right + withheld_wrong} of the {total}, "
             f"{withheld_wrong} of the {total - correct} wrong answers and {withheld_right} "
             f"right ones, and the answers it keeps are right on {answered_right} of "
             f"{answered} ({100 * answered_right / answered:.2f}%)."),
        table(confidence_rows, [1500, 1300, 2160, 2000, 2400]),
        caption("Table [confidence]. Confidence of the model's answers on the test set, and "
                "the effect of the robot's 0.6 acceptance level on single images."),
        para("The robot also waits for three pictures in a row to agree, so a single "
             "confident mistake is not enough to send an item to the wrong container."),
        para("On the robot, the detectors' results are drawn on every picture it saves. "
             "Figure [output] and Figure [trial8] show the signs, an object in the path and "
             "the item in the scoop as the robot found them, and Figure [failures] (Appendix F) "
             "shows two of its mistakes."),
        h2("6.5 Unseen Situations"),
        para("The 897 test images are unseen samples: neither they nor any near copy of them "
             "was used in training (Section 3.5). Beyond them, the robot was tested in four "
             "scenarios that no part of the system was trained or tuned on:"),
        labeled("Obstacle in the path.",
                "An object standing between the robot and the sign: a bottle in trials 7, 8 "
                "and 14, and an object the detector called a suitcase in trial 13 (Section "
                "6.7). The robot turned away from it, drove past it and found the sign again "
                "each time."),
        labeled("Other signs beside the target.",
                "In trial 3 the Tools and Boards signs stood beside the target Power sign. "
                "The robot scanned past both and stopped at the Power sign."),
        labeled("The robot's own camera.",
                "The dataset holds no pictures from the robot. In a camera-only run with an "
                "Arduino board in the scoop, the first naming region reached up to 0.55 of "
                "the picture height, and the model named the board Tools (0.70): the floor "
                "above the scoop reads as Tools even with the scoop empty. With the region cut "
                "to the scoop alone, a replay of the same recorded pictures named it Boards "
                "(0.84) on the third picture. The robot now names only what lies in the scoop "
                "(Section 4.6). In the live trials 9 to 16 it named an Arduino board, "
                "scissors, a computer mouse and a cable right in seven of eight trials; the "
                "wrong one came while a hand was still over the scoop."),
        labeled("A sign lying flat.",
                "In trial 15 the target sign lay flat on the floor instead of standing. The "
                "marker detector read it in 1 of the run's 292 pictures, and the robot did "
                "not find it (Section 6.7)."),
        h2("6.6 Test 1: Figure-8 Line Detection and Tracking"),
        para("Test 1 asks the robot to detect and follow a figure-8 line. The laptop loop has "
             "a line-following rule for it (src/robot/figure8.py): it traces the line from "
             "the bottom of the picture away from the robot, one short step at a time, "
             "keeping the direction the line arrived with, which carries the path straight "
             "through the crossing, and every command comes from the picture. Its settings "
             "stay provisional until the taped track is filmed, and it has not yet been run "
             "on the course's figure-8 track, so this report has no Test 1 result."),
        h2("6.7 Test 2: Object Sorting"),
        para("Test 2 is the Object Sorting task. The group ran sixteen logged floor trials on "
             "December 18 and 19, 2026, in two sets. The first eight built up from the sign "
             "leg alone to the whole deliver phase (Table [trials]). In the other eight, the "
             "five-class model named the item in the scoop and the robot drove to that "
             "category's sign (Table [sort-trials]). Appendix D names each trial's log."),
        table(trial_rows, [700, 3000, 4560, 1100]),
        caption("Table [trials]. Floor trials 1 to 8 of Harvs Rover, December 18 and 19, "
                "2026."),
        para("In trials 1 to 8 the sign leg reached its sign in all six trials that drove to "
             "one (1 to 4, 7 and 8). Trials 5 and 6 started with an Arduino board already in the scoop, and "
             "the approach, which accepts any object, steered to a storage bin and then a "
             "bottle on the floor as the item, as the group found in each trial's saved pictures. "
             "The robot since skips the approach when the first picture shows the scoop "
             "already loaded, which trials 7 and 8 used. In trial 8 the deliver phase ran "
             "whole: the robot turned right away from the bottle at 0.24 of the picture "
             "width, drove two steps past it, found the sign again, reached it at 9.9 s and "
             "waited until the item was lifted out at 21.2 s."),
        para("Figure [trial8] follows trial 8 through six of the pictures the robot saved. "
             "Each shows what the robot saw (SEE), the command it chose and the reason "
             "(DECIDE), and that the command was sent to the robot (ACT)."),
        pictures(TRIAL8_PICTURES, 1.85),
        caption("Figure [trial8]. Trial 8 in six pictures saved by the robot, each with its "
                "time from Start."),
        table(sort_rows, [700, 1300, 2200, 4060, 1100]),
        caption("Table [sort-trials]. Sort trials of Harvs Rover, December 19, 2026. Time "
                "is counted from the Start of each trial."),
        para("In trials 9 to 16 the item was in the scoop at Start, as each trial's saved "
             "pictures show, and in trials 10 to 14 the approach was switched off. The "
             "robot named the item in all eight trials and named it right in seven. Seven "
             "names came 0.7 to 1.4 s after Start. In trial 16 a hand was still over the "
             "scoop, and the model named the cable Tools (0.84) after 13.7 s of answers that "
             "changed between Tools and Devices."),
        para("The robot reached the named category's sign in six of the eight trials. In "
             "trial 9 a video stall stopped the run first. In trial 15 the Cables sign lay "
             "flat on the floor. The marker detector read it in only 1 of the run's 292 "
             "pictures, at 13:50:28 on the laptop clock, squashed to 0.26 of the picture's "
             "width and 0.06 of its height, about 4 to 1. The sign leg decides from the "
             "picture in front of it, and the pictures after that one missed the sign, so "
             "the robot kept scanning until the operator stopped it. In the same pictures "
             "the upright signs 21, 22 and 23 were read 8, 36 and 25 times. With looser "
             "detector settings a replay of the 292 pictures read the flat sign in 2, and "
             "with the pictures enlarged twice, in none. The signs must stand upright "
             "(Section 8)."),
        para("The unloading check ran in trial 16: the beeping stopped 1.2 s and the blue "
             "light 2.1 s after the cable was lifted out of the scoop, as timed from the "
             "run's saved pictures. In trials 10 to 14 the log shows no unloading: the "
             "operator stopped each run at the sign."),
        para("The group also filmed a demonstration run on December 19, outside the sixteen "
             "trials: with a Devices item in the scoop, the robot reached sign 23 at 86.5 s "
             "(Appendix D)."),
        para("The complete sort, in which the robot drives up to a loose item on the floor, is "
             "loaded and names the item before delivering it, has not yet been run in one "
             "trial: in every trial that carried an item, a person put it in the scoop. "
             "Several items from one Start (Section 5.4) have not been shown in a counted "
             "trial."),
    )

    # ==============================================================================
    # 7. RESULTS AND DISCUSSION
    # ==============================================================================
    cables_f1 = metrics[4][3]
    emit(
        h1("7. RESULTS AND DISCUSSION"),
        h2("7.1 Computer Vision Results"),
        para(f"The EfficientNet-B0 transfer-learning model reaches {accuracy} accuracy on the "
             f"held-out test set (5 categories, {total} images), with macro F1 "
             f"{macro_f1:.3f} and a mean per-class accuracy of 96.00%. Four of the five "
             "categories score an F1 above 0.97; Cables, the smallest category, scores "
             f"{cables_f1:.4f}."),
        h2("7.2 Analysis of Results"),
        para("Devices (F1 0.9813, recall 98.8%) and Boards (F1 0.9807, precision 99.4%) are "
             "the most reliably recognized categories. Power is most often confused with "
             "Devices (5 mistakes out of 218 Power test images), and Boards with Power (4). "
             "These pairs can look alike in a photo, as a flat phone battery and a phone do. "
             "Cables "
             "is the weakest category: with 134 training images it has the least to learn "
             "from, and 3 of its 29 test images are read as Devices, many of which trail a "
             "cable too. The test accuracy is 7.55 percentage points above the 90% objective "
             "set in Section 1.3."),
        para("By source, the model is right on 741 of 757 E-Tadweer test images (97.9%) and "
             "115 of 118 Open Images tool photos (97.5%), but on only 19 of 22 Wikimedia "
             "Commons images (86.4%), the smallest source, found by search. "
             "Because 118 of the 121 Tools test photos come from Open Images, the Tools score "
             "mostly measures photos like the ones it learned from."),
        h2("7.3 Errors and Failure Cases"),
        para("On the test set, the dominant failure mode is confusion between categories "
             "that share shapes or a cable (Power and Devices, Boards and Power, Cables and "
             "Devices; Section 6.3), not random errors, and most wrong answers are uncertain "
             "(Section 6.4). The two most confident mistakes are a battery photo named "
             "Devices (0.92) and an Open Images tool photo named Cables (0.86)."),
        para("On the robot, all three wrong namings recorded so far came from what the model "
             "was shown: a naming region that included the floor above the scoop (Section "
             "6.5), an empty scoop taken for a loaded one (Section 8), and a hand over the "
             "scoop in trial 16 (Section 6.7). On the floor the arrivals were slow when the "
             "sign had to be found: trials 2, 3, 11 and 16 took 37.9 to 63.9 s, most of it "
             "scanning, against 9.7 to 22.4 s in the other eight arrivals."),
        h2("7.4 Robot Performance Results"),
        para("Table [robot] sums up the floor trials of Section 6.7."),
        table([["Measure", "Result", "Trials"],
               ["Reached the target sign", "12 of 14", "1 to 4, 7 to 16; missed 9, 15"],
               ["Time from Start to the sign", "median 14.5 s, 9.7 to 63.9 s",
                "the 12 arrivals"],
               ["Steps to reach the sign in view", "11", "1"],
               ["Passed an object in the path", "4 of 4", "7, 8, 13, 14"],
               ["Named the item in the scoop; named it right", "8 of 8; 7 of 8",
                "9 to 16; wrong in 16"],
               ["Time from Start to the name", "0.7 to 1.4 s; 13.7 s in trial 16",
                "9 to 16"],
               ["Deliver phase with the unloading confirmed", "2 of 3",
                "7, 8, 16; 10 to 14 stopped at the sign"],
               ["Approach steered to the intended item", "0 of 2", "5, 6"],
               ["Found a sign lying flat", "0 of 1", "15"],
               ["Several items from one Start", "not in a counted trial", "none"],
               ["Complete sort (approach, load, name, deliver)", "not yet run", "none"]],
              [4200, 3000, 2160]),
        caption("Table [robot]. Results of Harvs Rover's floor trials."),
        para("The name and deliver phases work with the item in the scoop at Start and the "
             "signs standing; the approach to a loose item is the phase still to be shown on "
             "the floor."),
        h2("7.5 Real-Time Response and Integration"),
        para("Every command, every decision and the age of every picture the robot acted on "
             "are timed in the run logs on the laptop, an AMD Ryzen 5 PRO 5650U laptop. Table "
             "[latency] gives the results."),
        table([["Measure", "Median", "95th percentile", "Maximum", "Scope"],
               ["Robot's reply to a command (laptop to ESP32 and back over Wi-Fi)",
                "31 ms", "94 ms", "188 ms", "2,122 answered commands, trials 1 to 8"],
               ["The same, trial 8", "31 ms", "78 ms", "187 ms", "573 answered commands"],
               ["Decision time per tick", "15 ms", "141 ms", "469 ms", "trial 8"],
               ["Age of the picture decided from", "31 ms", "171 ms", "500 ms", "trial 8"],
               ["Robot's reply to a command", "16 ms", "47 ms", "94 ms",
                "2,305 answered commands, trials 9 to 16"],
               ["Decision time per tick", "63 ms", "438 ms", "1,000 ms", "trials 9 to 16"],
               ["Age of the picture decided from", "94 ms", "454 ms", "1,000 ms",
                "trials 9 to 16"],
               ["Five-class model, one picture", "62 ms", "117 ms", "262 ms",
                "897 test images"]],
              [3060, 1100, 1300, 1300, 2600]),
        caption("Table [latency]. Response times of Harvs Rover's loop, measured on the "
                "laptop."),
        para("A reply cannot take longer than 200 ms, because the laptop stops waiting then: "
             "in trials 1 to 8, 208 of 2,330 commands (8.9%) got no reply in time, 113 of "
             "them in trial 4 after its Wi-Fi link dropped, and in trial 8 only 10 of 583. In "
             "trials 9 to 16, 28 of 2,333 commands (1.2%) got no reply, 17 of them in trial "
             "12. A missed reply costs one tick, and the ESP32's 0.6 s watchdog stops the "
             "wheels if the commands stay away. The robot's pace is set by its steps, not by "
             "the vision: each 0.10 s or 0.30 s move is followed by a 0.5 s settling stop. A "
             "decision took a median of 15 ms in trial 8 and 63 ms in trials 9 to 16."),
    )

    # ==============================================================================
    # 8. PROBLEMS ENCOUNTERED AND LIMITATIONS
    # ==============================================================================
    emit(
        h1("8. PROBLEMS ENCOUNTERED AND LIMITATIONS"),
        para("The dataset was assembled from public sources, so its labels come from folder "
             "names and search terms and were not checked by hand, and none of its pictures "
             "come from the robot's own camera; the recorded robot video and the eight live "
             "trials (Section 6.5) are the only checks of the model on the robot's view. "
             "Tools rests on one source, Open "
             "Images, and Cables on 192 images, so these two categories are the least "
             "certain. The model also names exactly one of the five categories; an item "
             "outside them is only held back when its score stays below the robot's "
             "acceptance level. On the robot, the group met these problems:"),
        labeled("Wi-Fi and video drops.",
                "The video went stale and stopped trials 1, 7 and 9, and in a camera-only "
                "session of 55 starts the video went stale 53 times. In trial 4 the Wi-Fi "
                "link dropped after the arrival and 113 commands got no reply. The robot now "
                "goes on by itself when the video returns within 10 s (Section 5.5): in "
                "trials 11, 13 and 16 the video stalled 4, 1 and 6 times, and each time the "
                "run went on within 0.1 s. In trial 9 the video also came back at once, but "
                "the run stayed stopped; its log does not record the setting for going on, so "
                "the cause is not known. In trial 12, 17 commands and the operator's Stop got "
                "no reply. A run cannot finish without the video."),
        labeled("A sign lying flat.",
                "Laid flat on the floor in trial 15, the Cables sign was read in 1 of 292 "
                "pictures, and the robot scanned for 45 s without finding it (Section 6.7). "
                "The container signs must stand upright."),
        labeled("Hand over the scoop.",
                "In trial 16 the robot named the cable while a hand was still over the scoop, "
                "and named it Tools (0.84) after 13.7 s of answers that changed between Tools "
                "and Devices."),
        labeled("Turn overshoot.",
                "Without wheel encoders a turn is a timed step. In a floor test of single "
                "steps, a 0.10 s turn moved the sign 0.19 to 0.20 of the picture width. In "
                "trial 7 the detector still ran on the tick that ends a step, which takes "
                "about 0.14 s on the laptop: five turn steps ran at least 125 ms, six turned "
                "the view 0.42 to 0.49 of its width, and the robot swung past the sign from "
                "side to side eight times. The detector now runs only while the robot stands "
                "still; in trial 8 one turn step still swung the sign from 0.29 left to 0.24 "
                "right of the middle, and the next one centered it. In trials 11 and 16 the "
                "robot still turned from side to side 13 and 8 times while centering on the "
                "sign, with the sign 0.10 to 0.36 of the width off the middle."),
        labeled("Approach target.",
                "The detector knows everyday objects, not the five categories, so the "
                "approach accepts any object as the item; it steered to a storage bin and a "
                "bottle in trials 5 and 6. The robot now skips the approach when it starts "
                "loaded, and the approach can be switched off, as in trials 10 to 14."),
        labeled("Naming region.",
                "The first region the model named reached above the scoop, and the floor there "
                "reads as Tools; an Arduino board was named Tools until the region was cut to "
                "the scoop alone (Section 6.5). Appendix F shows both of these problems in the "
                "robot's own pictures."),
        labeled("Scoop reference.",
                "The loading check compares the scoop with its empty look. In a camera-only "
                "check with the motors off, that look was learned at the arrival with the item "
                "already inside, so taking the item out read as loading, and the model named "
                "the empty scoop Devices (0.62). The robot now compares the scoop with a photo "
                "of it taken empty before the run (Section 4.6)."),
        labeled("Blurred pictures.",
                "A picture blurred by a turn can hide the sign; in trial 2 this made the "
                "scan turn a full circle before the robot found the sign again. The robot now "
                "counts the sign as out of view only after three new pictures in a row miss it."),
        labeled("Dark first pictures.",
                "The first pictures of trials 5 and 6 were nearly black while the phone's "
                "camera woke, so the scoop looked empty, and in trial 6 the detector still "
                "boxed an object in the dark picture. The robot now waits for a picture bright "
                "enough to show the scoop before it decides anything."),
        labeled("The robot seen as an item.",
                "With any object allowed as the item, the detector boxed the robot's own scoop "
                "as a bowl or a sink, and a backpack at the top of the room. An item must now "
                "reach below the middle of the picture and lie outside the scoop."),
        labeled("Loading too early.",
                "In a camera-only check, a hand reaching slowly into the scoop held still for "
                "1 s and was taken for the loaded item, 2 s before the item went in. Loading "
                "now waits for 3 s of stillness."),
        labeled("Item taken back out.",
                "In another camera-only check the item was lifted out of the scoop before the "
                "sign, and the robot would have gone on to the sign. It now starts over from "
                "the item when the scoop looks empty again for 1 s."),
    )

    # ==============================================================================
    # 9. CONCLUSION AND RECOMMENDATIONS
    # ==============================================================================
    emit(
        h1("9. CONCLUSION AND RECOMMENDATIONS"),
        h2("9.1 Conclusion"),
        para(f"The group built and evaluated a five-class image classifier (Boards, Power, "
             f"Tools, Devices, Cables) using EfficientNet-B0 transfer learning on a dataset of "
             f"5,969 openly licensed images, satisfying the Final requirements for "
             f"Specialization 8 (Object Sorting): five classes with at least 150 images each, "
             f"a prepared train/validation/test split, image preprocessing and augmentation, "
             f"a working CV model, and evaluation with accuracy metrics and a confusion "
             f"matrix. The test accuracy is {accuracy} (macro F1 {macro_f1:.3f}), above the "
             f"group's 90% target."),
        para("The group connected this vision to Harvs Rover through a SEE, DECIDE and ACT "
             "loop on the laptop that follows the Laboratory Activity 7 design, and an ESP32 "
             "controller that stops by itself when commands stop. In sixteen floor trials "
             "the robot reached its target sign in 12 of the 14 it drove to, and four times "
             "carried an item past an object in its path to the sign. With the item in the "
             "scoop at Start, the five-class model named it right in seven of eight live "
             "trials, and the robot drove to that category's sign. A sign laid flat on the "
             "floor was not found, so the signs must stand upright. The complete sort, with "
             "the robot driving up to a loose item on the floor, and the Figure-8 test remain to "
             "be shown."),
        para("The vision keeps up with the robot on a laptop processor alone, an AMD Ryzen 5 "
             "PRO 5650U: the five-class model names a picture in a median of 62 ms, and in "
             "the sort trials a decision took a median of 63 ms and the robot's replies over "
             "Wi-Fi a median of 16 ms. The robot's "
             "pace is set by its short steps and settling stops, which keep each decision on "
             "a picture taken while the robot stands still."),
        h2("9.2 Recommendations"),
        labeled("Finish the complete sort.",
                "Run the approach, load, name and deliver sequence in one trial, starting from "
                "a loose item on the floor, then with several items from one Start (Section "
                "5.4), and count the items delivered to the right container.", t_recommend),
        labeled("Stand every sign upright.",
                "Stand each container sign facing the robot's path; a sign laid flat on the "
                "floor was read in 1 of 292 pictures (Section 6.7).", t_recommend),
        labeled("Train a detector on the five categories.",
                "As planned in Laboratory Activity 7, so that boxes, bins and bottles are no "
                "longer taken for the item and the category is known before loading.",
                t_recommend),
        labeled("Add pictures from the robot's camera.",
                "Photograph items in the scoop with the robot's phone, check the labels by "
                "hand, and add them to the dataset, so that the model learns the robot's own "
                "view and Cables gains images.", t_recommend),
        labeled("Balance the dataset.",
                "Gather more Cables images, and Tools images from sources other than Open "
                "Images, so that the two least certain categories rest on more data and on more "
                "than one source.", t_recommend),
        labeled("Run Test 1.",
                "Run the Figure-8 line-following rule on the course track and tune it.",
                t_recommend),
        labeled("Steady the link and the turns.",
                "Give the phone, the laptop and the robot a Wi-Fi network of their own, and "
                "measure the turn steps on the demonstration floor or add wheel encoders.",
                t_recommend),
    )

    # ==============================================================================
    # REFERENCES
    # ==============================================================================
    new_references = {
        "Lin, T.-Y.": reference(
            [("Lin, T.-Y., Maire, M., Belongie, S., Hays, J., Perona, P., Ramanan, D., "
              "Dollár, P., & Zitnick, C. L. (2014). Microsoft COCO: Common objects in "
              "context. In ", False), ("Computer Vision – ECCV 2014", True),
             (" (pp. 740–755). Springer. ", False)],
            "https://doi.org/10.1007/978-3-319-10602-1_48"),
        "Liu, D. C.": reference(
            [("Liu, D. C., & Nocedal, J. (1989). On the limited memory BFGS method for large "
              "scale optimization. ", False), ("Mathematical Programming, 45", True),
             ("(1–3), 503–528. ", False)],
            "https://doi.org/10.1007/BF01589116"),
        "Paszke, A.": reference(
            [("Paszke, A., Gross, S., Massa, F., Lerer, A., Bradbury, J., Chanan, G., "
              "Killeen, T., Lin, Z., Gimelshein, N., Antiga, L., Desmaison, A., Köpf, A., "
              "Yang, E., DeVito, Z., Raison, M., Tejani, A., Chilamkurthy, S., Steiner, B., "
              "Fang, L., … Chintala, S. (2019). PyTorch: An imperative style, "
              "high-performance deep learning library. ", False),
             ("Advances in Neural Information Processing Systems 32", True),
             (" (NeurIPS 2019). ", False)],
            "https://arxiv.org/abs/1912.01703"),
        "Tan, M.": reference(
            [("Tan, M., & Le, Q. V. (2019). EfficientNet: Rethinking model scaling for "
              "convolutional neural networks. ", False),
             ("Proceedings of the 36th International Conference on Machine Learning, 97",
              True), (", 6105–6114. ", False)],
            "https://proceedings.mlr.press/v97/tan19a.html"),
        "TorchVision maintainers": reference(
            [("TorchVision maintainers and contributors. (2016). ", False),
             ("TorchVision: PyTorch's computer vision library", True),
             (" [Computer software]. ", False)],
            "https://github.com/pytorch/vision"),
        "Ultralytics": reference(
            [("Ultralytics. (2026). ", False), ("Ultralytics YOLO", True),
             (" (Version 8.4.244) [Computer software]. ", False)],
            "https://github.com/ultralytics/ultralytics"),
    }
    references = {key: Paragraph(value, doc) for key, value in kept_references.items()}
    references.update(new_references)
    emit(Paragraph(copy.deepcopy(t_references), doc))
    for key in sorted(references, key=str.casefold):
        emit(references[key])

    # ==============================================================================
    # APPENDICES
    # ==============================================================================
    def appendix(text):
        return from_template(t_appendix, [text], size=H2_SIZE, bold=False)

    misread_rows = [["True category", "Named", "Confidence", "Source"]]
    misread_rows += [[t, n, f"{c:.2f}", s] for t, n, c, s in MISREAD]
    val_rows = [["True \\ predicted"] + CLASSES]
    val_rows += [[CLASSES[i]] + [str(v) for v in VALIDATION_CM[i]] for i in range(len(CLASSES))]
    repository = Paragraph(copy.deepcopy(t_repository), doc)
    emit(
        Paragraph(copy.deepcopy(t_appendices), doc),
        appendix("Appendix A. Kinds of photo in the five categories"),
        para("Section 3.2 counts the images in Harvs Rover's five categories. The table below "
             "lists the five most common kinds of photo in each category, most common first.",
             keep_next=True),
        kinds_table,
        caption("Table [kinds]. The five most common kinds of photo in each of the five "
                "categories, in the 5,969 images."),
        Paragraph(kinds_note, doc),
        appendix("Appendix B. Validation results of the five-class model"),
        para("The validation set chose the weight decay (Section 4.4). With the chosen value, "
             "1e-2, the model is right on 873 of the 897 validation images (97.32%), with a "
             "mean per-class accuracy of 96.88%.", keep_next=True),
        table(val_rows, [2160, 1440, 1440, 1440, 1440, 1440]),
        caption("Table [validation]. Confusion matrix on the 897-image validation set (rows: "
                "true category)."),
        para("The largest cell off the diagonal is Devices read as Power (10). On the test set "
             "the same pair appears the other way round, Power read as Devices (5), so the "
             "two categories are the ones the model separates least well."),
        appendix("Appendix C. Misread test images"),
        para("All 22 test images the model named wrong, from results/five_class/"
             "test_predictions.csv, most confident first. Source is the dataset and folder "
             "each image comes from.", keep_next=True),
        table(misread_rows, [2200, 2200, 1960, 3000]),
        caption("Table [misread]. The 22 misread test images."),
        para("Nine of the 22 wrong answers have a confidence of 0.6 or more and would pass the "
             "robot's acceptance level on one picture; the robot also needs three pictures in a "
             "row to agree (Section 4.6)."),
        appendix("Appendix D. Floor trial logs"),
        para("Each floor trial in Section 6.7 wrote a log with one line per decision and "
             "command, kept with the group's run records. The table names each trial's log, "
             "its start on the laptop's clock (UTC+8) and the version of the laptop code that "
             "ran it. Trials 10 to 14 share one log, and trials 15 and 16 another.",
             keep_next=True),
        table([["Trial", "Log", "Started (laptop clock)", "Code version"]]
              + [[str(i), name,
                  f"{name[5:9]}-{name[9:11]}-{name[11:13]} {name[14:16]}:{name[16:18]}", code]
                 for i, (name, code, *_rest) in enumerate(TRIALS, 1)]
              + [[str(i), name, started, code]
                 for i, (name, started, code, *_rest)
                 in enumerate(SORT_TRIALS, len(TRIALS) + 1)],
              [900, 4260, 2400, 1800]),
        caption("Table [trial-logs]. The logs of the floor trials."),
        para("Every log also records the firmware version declared for the robot, eb2d136, "
             "and the ArUco and OpenCV versions of Table [software]; the logs of trials 5 to 16 "
             "also record the YOLO26n weights and the Ultralytics version, and those of trials "
             "9 to 16 a fingerprint of the five-class weights, which matches the trained "
             "model of Appendix E. The logs of trials 9 to 16 name d1e989a as the "
             "code version, a label kept in the laptop's settings file and not updated, so the "
             "table gives the version of the laptop's code files instead. Those files matched "
             "2f7a1b6 for trials 10 to 16; trial 9 started 2 minutes before two of them were "
             "changed to their 2f7a1b6 contents, so it ran a version between 888e116 and "
             "2f7a1b6."),
        with_link(para("The demonstration run of Section 6.7 wrote "
             "live-20261219-161256-533509, opened at 16:12 on the laptop clock with its Start "
             "at 16:16:49; its log declares no firmware or code version. It records the item "
             "named Devices by 1.7 s, the turn around the person at 5.4 s and the forward step "
             "past them at 7.7 s, the item named again at 52.5 s (Devices, 0.95), the scan for "
             "sign 23 from 53.4 s, the arrival at 86.5 s with the sign filling 0.58 of the "
             "picture width, and the beeping until the Stop at 107.4 s, with the item still in "
             "the scoop, and 207 commands that got no reply in time. Figure [demo] shows four "
             "moments of the group's screen recording of the laptop's live view during this "
             "run. The recording is the unlisted YouTube video \"Computer vision project: demo "
             "12/19/26\": ", keep_next=True), "https://youtu.be/ugO6IyqlW0A"),
        pictures(DEMO_PICTURES, 3.1, root=IMAGES / "demo", per_row=2),
        caption("Figure [demo]. The demonstration run in stills from the screen recording of "
                "the laptop's live view, each with its time from Start and what the log "
                "holds then."),
        with_link(para("The group also filmed the demonstration in real life. Figure [demo-floor] "
                       "shows stills from that video, each labeled with its time in the video. "
                       "It is the unlisted YouTube video \"Computer vision project: live "
                       "demo\": ", keep_next=True), "https://youtu.be/ZUrCctIHvA4"),
        pictures(REAL_LIFE_PICTURES, 1.5, root=IMAGES / "demo", per_row=4),
        caption("Figure [demo-floor]. Stills from the real-life demonstration video, each with "
                "its time in the video."),
        appendix("Appendix E. Project materials"),
        para("The training script, the trained model, the robot software and the results cited "
             "in this report are published in the project repository."),
        repository,
        para("Inside the repository, the training script is src/training/train_five_class.py, "
             "the trained model is models/five_class/five_class_efficientnet_b0.pt, its "
             "results are in results/five_class/, the dataset's credits are in "
             "dataset/five-classes/, the robot's laptop software is in src/robot/ and the "
             "ESP32 firmware is in firmware/HarveyRobot/."),
        appendix("Appendix F. Problems in the robot's pictures"),
        para("Figure [failures] shows two of the problems of Section 8, the approach target "
             "and the first naming region, in pictures the robot saved with the annotations of "
             "Section 5.3.", keep_next=True),
        pictures(FAILURE_PICTURES, 1.85),
        caption("Figure [failures]. Problems in pictures saved by the robot: (a) in trial 6 the "
                "approach boxed a bottle as the item (yellow, labeled with the name the run "
                "gave the item) while the Arduino board sat in the scoop; (b) in a camera-only "
                "check the first naming region (green) reached above the scoop; (c) the model "
                "then named the board Tools."),
    )

    # -- number tables and figures in document order -----------------------------
    caption_re = re.compile(r"^(Table|Figure) (\d+|\[[a-z0-9-]+\])\. ")
    order = {"Table": [], "Figure": []}
    for p_el in body_el.iter(qn("w:p")):
        text = "".join(n.text or "" for n in p_el.iter(qn("w:t"))).strip()
        match = caption_re.match(text)
        if match:
            order[match.group(1)].append(match.group(2))
    mapping = {}
    for kind, labels in order.items():
        if len(set(labels)) != len(labels):
            raise SystemExit(f"Two {kind.lower()} captions share a label: {labels}")
        mapping[kind] = {label: str(i) for i, label in enumerate(labels, 1)}

    reference_re = re.compile(r"\b(Table|Figure) (\d+|\[[a-z0-9-]+\])")

    def renumber(match):
        kind, label = match.group(1), match.group(2)
        if label not in mapping[kind]:
            raise SystemExit(f"{kind} {label} is referred to but has no caption")
        return f"{kind} {mapping[kind][label]}"

    for p_el in body_el.iter(qn("w:p")):
        replace_in_text(Paragraph(p_el, doc), reference_re, renumber)

    core = doc.core_properties
    if core.title:
        core.title = core.title.replace("Midterm", "Final")

    normalize(doc.element)
    normalize(doc.part.numbering_part.element)
    normalize(doc.styles.element)
    doc.save(str(dst))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--in", dest="src", required=True)
    parser.add_argument("--out", dest="dst", required=True)
    args = parser.parse_args()
    build(Path(args.src), Path(args.dst))
    print(f"wrote {args.dst}")


if __name__ == "__main__":
    main()
