"""Sort-by-class mission: the sorting mission (mission.py) with the container sign chosen by the item's class.

    python src/robot/run.py watch --policy src.robot.sort_mission:policy
    python src/robot/run.py live --policy src.robot.sort_mission:policy

The item leg runs as in mission.py and ends once the scooper shows the item put in and the hand
away; a start with the item already in the scooper skips it. The robot then holds still and names
the item: it cuts `item_box` out of each new upright
picture and runs the five-class model (item_class.py). Once `agree_frames` pictures in a row give
the same class at `min_confidence` or more, the container leg goes to that class's sign
(`markers`). The robot stays stopped until a class is agreed, so an item the model cannot name
never goes to a guessed sign; after `identify_s` seconds the reason says it is still trying. With
the empty scooper's look saved (mission.py), the model reads the item's own outline, where the
scooper differs from that look, and the scooper box follows it. An arm while the named item is carried keeps its class and sign. The mission's box
for the item in the scooper stays on the page while it is named, its label giving the class the
model reads, and from then on reads "<class> in scooper", or "<name> (<class>) in scooper" when the
item detector also names the item there (NOT_ITEMS lists the names it gives the scooper itself). An
item taken out while it is named clears the box, and the mission starts again from the item.
With the empty look saved, a scooper that differs from its look when the item was named by
LOADED_SHARE or more, held still for LOAD_STILL_S and not empty, is named again while the robot
stands between steps, without stopping it: `agree_frames` pictures of the same class keep its sign,
and RENAME_FRAMES pictures in a row of another class (another item swapped in with no empty moment
between them) turn the robot to that class's sign. The sign changes this way at most once per item:
after that the item keeps its sign until it is out, and it is not named again on the way.

Several items in the scooper, with the empty look saved: where the changed patches lie apart
(ScooperWatch.item_areas), each is named and the surest reading picks the item to deliver; the others
show as "next: <class>" boxes while it is named. At its sign the beeping ends once the picked item's
own place has matched the empty look for EMPTY_S, whatever the other items do. The robot then holds
still, without beeping, until the scooper holds still for LOAD_STILL_S with items in it (the hand is
away), names the next item and looks for its sign; a scooper that matches its empty look for EMPTY_S
instead ends the run, which holds still until the next Start or arm. Items touching, or nearly, read
as one.

Settings: `sorting.json` beside the profile may set the keys of DEFAULT_SETTINGS. The legs still
read `mission.json`; its `marker_id` is replaced by the sign of the item's class.
"""
import json
import time
from pathlib import Path

import numpy

from src.robot.controller import Decision
from src.robot.goto_item import turn_upright
from src.robot.goto_sign import of_the_robot
from src.robot.mission import EMPTY_S, EMPTY_SHARE, LOAD_STILL_S, LOADED_SHARE, Mission, scooper_edges
from src.robot.scooper import ScooperWatch

SETTINGS_NAME = "sorting.json"
# The item detector's names for the scooper itself and for a hand at it, in the camera-only check of
# Dec 19 (watch-20261219-mvp-items): with the scooper empty or holding a cable or a battery it gave
# sink, suitcase or surfboard, and person for a hand. Only the scissors got a name of their own.
NOT_ITEMS = ("sink", "suitcase", "surfboard", "bowl", "toilet", "person")
DETECTOR_NAME_CONFIDENCE = 0.5
OUTLINE_SHAPE = 0.75   # the outline crop's least height, as a share of its width in pixels
# Pictures in a row of another class that change the sign on the way (with agree_frames, if more).
# One item can read two classes: in manual run 2 of Dec 19 (manual-live-20261219-134852) a
# cable read Devices 0.82 and 0.71 between Tools readings. With three pictures and no limit, each change
# of light named it again and could turn the robot from sign to sign without reaching one.
RENAME_FRAMES = 5
CLASSES = ("Boards", "Power", "Tools", "Devices", "Cables")
DEFAULT_SETTINGS = {
    # The printed station signs: the sign generator's categories.json gives these marker IDs.
    "markers": {"Boards": 20, "Power": 21, "Tools": 22, "Devices": 23, "Cables": 24},
    # Left, top, right, bottom of the upright picture: the scooper alone, as goto_sign's
    # scooper_box. The floor above the scooper reads as Tools to the model even with the scooper
    # empty: with the area reaching up to 0.55, a recorded watch run named an Arduino Tools,
    # while the scooper alone names it Boards. An item standing taller than the scooper is cut.
    "item_box": [0.10, 0.845, 0.77, 0.995],
    "min_confidence": 0.6,
    "agree_frames": 3,
    "identify_s": 10,   # after this long the reason says the item is not named yet
}


def check_settings(given):
    settings = dict(DEFAULT_SETTINGS)
    if not isinstance(given, dict) or set(given) - set(settings):
        raise ValueError("%s may only set %s" % (SETTINGS_NAME, ", ".join(settings)))
    settings.update(given)
    markers = settings["markers"]
    if not (isinstance(markers, dict) and set(markers) == set(CLASSES)
            and all(type(v) is int and 0 <= v <= 49 for v in markers.values())
            and len(set(markers.values())) == len(markers)):
        raise ValueError("%s markers must give each of %s its own marker from 0 to 49"
                         % (SETTINGS_NAME, ", ".join(CLASSES)))
    box = settings["item_box"]
    if not (isinstance(box, list) and len(box) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 for v in box)
            and box[0] < box[2] and box[1] < box[3]):
        raise ValueError("%s item_box must be [left, top, right, bottom], fractions from 0 to 1" % SETTINGS_NAME)
    for key, low, high in (("min_confidence", 0.2, 1.0), ("identify_s", 1, 120)):
        value = settings[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            raise ValueError("%s %s must be a number from %s to %s" % (SETTINGS_NAME, key, low, high))
    if type(settings["agree_frames"]) is not int or not 1 <= settings["agree_frames"] <= 20:
        raise ValueError("%s agree_frames must be a whole number from 1 to 20" % SETTINGS_NAME)
    return settings


class SortingMission(Mission):
    def __init__(self, classifier=None, sorting=None, clock=time.monotonic, **mission):
        self._classifier = classifier   # anything with probabilities(picture) -> {class: probability}
        self._sorting = sorting
        self._sorting_preset = None
        self._clock = clock
        self._rotate = 90
        super().__init__(clock=clock, **mission)

    def use_clock(self, clock, sleep=None):
        self._clock = clock
        super().use_clock(clock, sleep)

    def use_settings(self, settings):
        settings = dict(settings)
        self._sorting_preset = check_settings(settings.pop("sorting", {}))
        super().use_settings(settings)

    def current_settings(self):
        mission = super().current_settings()
        return dict(mission, sorting=dict(self._sorting)) if mission and self._sorting else mission

    def describe(self):
        found = super().describe()
        meta = getattr(self._classifier, "meta", None) or {}
        found["item_class"] = {"model": meta.get("backbone"), "weights_sha256": (meta.get("weights_sha256") or "")[:12],
                               "torch": meta.get("torch")}
        return found

    def prepare(self, profile, folder):
        super().prepare(profile, folder)
        self._rotate = profile["rotate"]
        path = Path(folder) / SETTINGS_NAME
        self._sorting = self._sorting_preset or check_settings(
            json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {})
        if self._classifier is None:
            from PIL import Image
            from src.robot.item_class import ItemClassifier
            self._classifier = ItemClassifier()
            # One picture through the model now, so the first real one is not slowed by setup.
            self._classifier.probabilities(Image.new("RGB", (64, 64)))

    def reset(self):
        """Called at every arm. The mission keeps a carried item through an arm, and its class with it;
        a carried item not named yet is named again from new pictures."""
        super().reset()
        if getattr(self, "_chosen", None) is None:
            self._restart_naming()

    def _start_over(self):
        super()._start_over()
        self._chosen = None        # (class, marker) once agreed
        self._rest = None          # at the sign, once the picked item is out and others stay: their watch
        self._all_out = False      # true once the last of several items is out
        self._restart_naming()

    def _restart_naming(self):
        self._votes = []
        self._naming_since = None
        self._last = None          # (frame seq, decision), so one picture counts once
        self._named_look = None    # the scooper's look in the picture that named the item
        self._picked = None        # with other items beside it: where the named item lies (item_areas mask)
        self._others = 0           # how many other items lay apart from it when it was named
        self._checking = None      # votes while the item is named again on the way, else None
        self._checked_seq = None   # the last picture those votes read
        self._renamed = False      # the sign changed on the way once: the item keeps it until it is out

    def __call__(self, frame):
        if self._all_out:
            return Decision("S", "done: the scooper is empty: every item is delivered")
        if self._rest is not None:
            return self._next_item(frame)
        if self._swapped(frame):
            # The scooper's look also changes with the light as the robot turns and drives: in floor
            # runs 9 and 12 of Dec 19 (live-20261219-131642-663514) it changed 0.15 to 0.54 against
            # the named look with the same item in, where a real swap changed 0.77 to 0.86. So the
            # item is named again while the robot goes on, and only another class changes the sign.
            self._checking, self._named_look = [], None
        if self._naming_due():
            if self._lost_on_the_way(frame):
                self._start_over()
                return Decision("S", "the scooper is empty again: looking for the item [item]")
            return self._name(frame)
        moving = self._legs[self._leg]._step is not None
        decision = super().__call__(frame)
        if self._naming_due():
            # A start with the item already in the scooper moves to the sign leg on its first picture.
            # That leg's decision is dropped, so nothing moves toward a sign before the item is named.
            return self._name(frame)
        if self._chosen is None:
            return decision
        if decision.reason.startswith("done:") and self._others:
            self._others = 0
            # Any item the split counts (EMPTY_SHARE of the scooper or more) is still in.
            watch = ScooperWatch(self._settings["scooper_box"], changed_share=EMPTY_SHARE, still_s=LOAD_STILL_S)
            watch.learn(self._empty_look)
            self._rest = {"watch": watch, "empty_since": None}
        if self._checking is not None:
            if self._legs[1].arrived_label is not None:
                self._checking = None
            # Naming takes about 0.2 s a picture on the laptop: like the scene detector, it reads only
            # pictures where the robot stands still, so no step ends late.
            elif not moving and decision.command == "S" and self._legs[self._leg]._step is None \
                    and frame.seq != self._checked_seq:
                decision = self._check_again(frame, decision)
        observed = dict(decision.observed or {}, item_class=self._chosen[0])
        return Decision(decision.command, decision.reason, speed=decision.speed, observed=observed)

    def _emptied(self, rgb, t):
        """At the sign: with other items beside the named one, "out" once the named item's own place has
        matched the empty scooper's look for EMPTY_S, whatever the others do; alone, once the whole
        scooper has (mission.py)."""
        if self._picked is None:
            return super()._emptied(rgb, t)
        if scooper_edges(rgb, self._settings["scooper_box"]) is None:
            return {"item": "in", "dark": True}
        watch = self._watch_from_empty()
        seen = watch.look(rgb, t)
        left = watch.changed_in(self._picked)
        if left > EMPTY_SHARE:
            self._emptied_since = None
        elif self._emptied_since is None:
            self._emptied_since = t
        out = self._emptied_since is not None and t - self._emptied_since >= EMPTY_S
        return {"item": "out" if out else "in", "changed": seen["changed"], "picked_changed": round(left, 3)}

    def _next_item(self, frame):
        """At the sign, after the named item is out with others left: holds still, without beeping, until
        the scooper holds still for LOAD_STILL_S with items in it (the hand is away), then names the next
        one, whose sign the container leg then looks for. A scooper that matches its empty look for
        EMPTY_S has no items left: every item is delivered."""
        picture = numpy.asarray(turn_upright(frame.jpeg, self._rotate))
        if scooper_edges(picture, self._settings["scooper_box"]) is None:
            return Decision("S", "picture too dark to see the scooper: waiting [container]")
        rest = self._rest
        seen = rest["watch"].look(picture, frame.t)
        if seen["changed"] <= EMPTY_SHARE:
            if rest["empty_since"] is None:
                rest["empty_since"] = frame.t
            if frame.t - rest["empty_since"] >= EMPTY_S:
                self._rest, self._all_out = None, True
                return Decision("S", "done: the scooper is empty: every item is delivered",
                                observed={"scooper": seen})
        else:
            rest["empty_since"] = None
        if seen["item"] != "out":
            return Decision("S", "the item is out: naming the next item once the scooper holds still for %g s "
                            "[container]" % LOAD_STILL_S, observed={"scooper": seen})
        self._rest = None
        self._chosen, self._started_loaded, self._leg = None, True, 1
        self._restart_naming()
        self._emptied_since = None
        self._legs[1].reset()  # with no arrival, an emptied scooper ends the naming as on the way to a sign
        self._held = {"label": "%s in scooper" % (self._settings["name"] or "item"), "confidence": 1.0,
                      "kind": "held", "box": rest["watch"].changed_box() or list(self._settings["scooper_box"])}
        return self._name(frame)

    def _swapped(self, frame):
        """Whether another item has taken the named one's place on the way to the sign."""
        # In the camera-only check of Dec 19 (watch-20261219-mvp-arduino) scissors were swapped for an
        # Arduino with a hand over the scooper between them and no empty moment, so the empty check
        # never ran and the Arduino kept the scissors' class. Against the scissors' look the Arduino
        # changed 0.77 to 0.86 of the scooper; the scissors themselves changed 0.000 for 80 s.
        if self._chosen is None or self._named_look is None or self._legs[1].arrived_label is not None \
                or self._renamed:
            return False
        picture = numpy.asarray(turn_upright(frame.jpeg, self._rotate))
        if scooper_edges(picture, self._settings["scooper_box"]) is None:
            return False
        if self._named_look.look(picture, frame.t)["item"] != "out":
            return False
        return self._watch_from_empty().look(picture, frame.t)["changed"] >= LOADED_SHARE

    def _naming_due(self):
        if self._chosen is not None:
            return False
        return (self._leg == 0 and self._legs[0].finished) or (self._leg == 1 and self._started_loaded)

    def _check_again(self, frame, decision):
        """The decision, with the item named again from this picture; on another class, a stop and
        the way to that class's sign."""
        self._checked_seq = frame.seq
        picture, readings, _ = self._readings(frame)
        # With other items beside it, the named class keeps the pick while one still reads it, as in _name.
        kept = [r for r in readings if r["class"] == self._chosen[0]
                and r["confidence"] >= self._sorting["min_confidence"]]
        pick = max(kept or readings, key=lambda r: r["confidence"])
        best, confidence = pick["class"], pick["confidence"]
        agree = self._sorting["agree_frames"]
        change = max(RENAME_FRAMES, agree)
        self._checking = (self._checking + [best if confidence >= self._sorting["min_confidence"] else None])[-change:]
        kept_class = self._checking[-agree:] == [self._chosen[0]] * agree
        other_class = len(self._checking) == change and len(set(self._checking)) == 1 \
            and self._checking[0] not in (None, self._chosen[0])
        if not (kept_class or other_class):
            return Decision(decision.command, "%s; checking the item again: %s %.2f" % (
                decision.reason, best, confidence), speed=decision.speed, observed=decision.observed)
        self._checking = None
        self._named_look = ScooperWatch(self._settings["scooper_box"], still_s=LOAD_STILL_S)
        self._named_look.learn(numpy.asarray(picture))
        if kept_class:
            return Decision(decision.command, "%s; checked the item again: still %s %.2f" % (
                decision.reason, best, confidence), speed=decision.speed, observed=decision.observed)
        self._renamed = True
        marker = self._sorting["markers"][best]
        self._chosen = (best, marker)
        self._picked = pick.get("mask")
        self._legs[1]._settings = dict(self._settings, marker_id=marker)
        self._legs[1].reset()
        seen = self._detector_name(picture)
        self._held = dict(self._held, label="%s in scooper" % ("%s (%s)" % (seen, best) if seen else best))
        boxes = [box for box in (decision.observed or {}).get("boxes", []) if box.get("kind") != "held"]
        observed = dict(decision.observed or {}, boxes=self._carried(boxes))
        return Decision("S", "another item is in the scooper: named %s (%.2f), container is sign %d [naming]"
                        % (best, confidence, marker), observed=observed)

    def _readings(self, frame):
        """The upright picture, the model's readings of the items in the scooper (one, or one per item
        lying apart from the others) and whether the scooper differs from its empty look at all."""
        picture = turn_upright(frame.jpeg, self._rotate)
        width, height = picture.size
        box = self._sorting["item_box"]
        areas, outline = [], None
        if self._empty_look is not None:
            # The camera-only check of Dec 19 (watch-20261219-121704-795506): an Arduino standing in the
            # scooper read Tools 0.35 to 0.46 on the fixed item_box and was never named. The crop is
            # where the scooper differs from its empty look, raised to at least 0.75 of its width so an
            # item standing above the scooper is read whole: 302 of the Arduino's 317 pictures then
            # read Boards at 0.6 or more, a USB cable read Cables in all 116, and a battery the fixed
            # box read as Cables read unsure instead.
            watch = self._watch_from_empty()
            watch.look(numpy.asarray(picture), frame.t)
            areas = watch.item_areas(EMPTY_SHARE)
            outline = watch.changed_box()
            if outline:
                box = self._outline_box(outline, width, height)
        readings = [self._read(picture, box)] if len(areas) < 2 else \
            [dict(self._read(picture, self._outline_box(area["box"], width, height)), mask=area["mask"])
             for area in areas]
        return picture, readings, bool(outline)

    def _name(self, frame):
        if self._last and self._last[0] == frame.seq:
            return self._last[1]
        now = self._clock()
        if self._naming_since is None:
            self._naming_since = now
        picture, readings, outline = self._readings(frame)
        # Several items lying apart: the surest reading picks one. The class picked in the picture before
        # keeps the pick while an item still reads it at min_confidence, so two items read alike cannot
        # take turns and keep the pictures from ever agreeing.
        kept = [r for r in readings if self._votes and r["class"] == self._votes[-1]
                and r["confidence"] >= self._sorting["min_confidence"]]
        pick = max(kept or readings, key=lambda r: r["confidence"])
        box, probabilities, best, confidence = pick["box"], pick["probabilities"], pick["class"], pick["confidence"]
        if self._held and outline:
            self._held = dict(self._held, box=list(box))
        self._votes = (self._votes + [best if confidence >= self._sorting["min_confidence"] else None])[
            -self._sorting["agree_frames"]:]
        agreeing = len(self._votes) if len(set(self._votes)) == 1 and self._votes[0] else 0
        named = agreeing >= self._sorting["agree_frames"]
        if named and self._held:
            # Relabeled before the boxes are taken, so the picture that names the item already
            # shows its class on the scooper box.
            seen = self._detector_name(picture)
            self._held = dict(self._held, label="%s in scooper" % ("%s (%s)" % (seen, best) if seen else best))
        if not self._held:
            boxes = [{"label": "item: %s" % best, "confidence": round(confidence, 3), "box": list(box)}]
        elif named:
            boxes = [self._held]
        else:
            # The item area lies on the scooper box (by default it is the scooper), so a box of its own
            # would hide one of the two labels; the scooper box carries the reading instead.
            boxes = [dict(self._held, label="%s, naming: %s %.2f" % (self._held["label"], best, confidence))]
        others = [r for r in readings if r is not pick]
        boxes += [{"label": "next: %s" % r["class"], "confidence": round(r["confidence"], 3), "box": list(r["box"])}
                  for r in others]
        observed = {
            "boxes": boxes,
            "item": {"class": best, "confidence": round(confidence, 3), "agreeing": agreeing,
                     "probabilities": {k: round(v, 3) for k, v in probabilities.items()}},
        }
        if others:
            observed["item"]["others"] = [{"class": r["class"], "confidence": round(r["confidence"], 3)}
                                          for r in others]
        if named:
            marker = self._sorting["markers"][best]
            self._chosen = (best, marker)
            self._picked, self._others = pick.get("mask"), len(others)
            if self._empty_look is not None:
                self._named_look = ScooperWatch(self._settings["scooper_box"], still_s=LOAD_STILL_S)
                self._named_look.learn(numpy.asarray(picture))
            self._legs[1]._settings = dict(self._settings, marker_id=marker)
            if self._started_loaded:
                self._legs[1].reset()  # it saw the first picture while looking for the default sign
            among = ", 1 of %d items in the scooper" % len(readings) if others else ""
            decision = Decision("S", "item named %s (%.2f)%s: container is sign %d [naming]"
                                % (best, confidence, among, marker), observed=observed)
        elif now - self._naming_since >= self._sorting["identify_s"]:
            decision = Decision("S", "item not named after %g s: still trying, %s %.2f [naming]"
                                % (self._sorting["identify_s"], best, confidence), observed=observed)
        else:
            decision = Decision("S", "naming the item: %s %.2f, %d of %d pictures agree [naming]"
                                % (best, confidence, agreeing, self._sorting["agree_frames"]), observed=observed)
        self._last = (frame.seq, decision)
        return decision

    def _outline_box(self, outline, width, height):
        """The changed patch `outline` (fractions) raised to at least OUTLINE_SHAPE of its width."""
        left, top, right, bottom = outline
        short = max(0.0, (right - left) * width / height * OUTLINE_SHAPE - (bottom - top))
        return (left, max(0.0, top - short), right, bottom)

    def _read(self, picture, box):
        """The model's reading of the part `box` (fractions) of the upright picture."""
        width, height = picture.size
        crop = picture.crop((round(box[0] * width), round(box[1] * height),
                             round(box[2] * width), round(box[3] * height)))
        probabilities = self._classifier.probabilities(crop)
        best = max(probabilities, key=probabilities.get)
        return {"box": box, "probabilities": probabilities, "class": best, "confidence": probabilities[best]}

    def _detector_name(self, picture):
        """The item detector's name for the item in the scooper, or None: its most confident box there
        that is not one of NOT_ITEMS."""
        detector = self._legs[0]._detector
        if detector is None:
            return None
        scooper = self._settings["scooper_box"]
        named = [box for box in detector(picture) if box.label not in NOT_ITEMS
                 and box.confidence >= DETECTOR_NAME_CONFIDENCE
                 and of_the_robot((box.left, box.top, box.right, box.bottom), scooper)]
        return max(named, key=lambda box: box.confidence).label if named else None

    def _carried(self, boxes):
        """The boxes with the mission's box for the item in the scooper, which the page keeps
        drawing from loading until unloading."""
        return boxes + [self._held] if self._held else boxes


# What `--policy src.robot.sort_mission:policy` loads. run.py calls its prepare() once before the loop.
policy = SortingMission()
