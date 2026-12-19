"""Tells when the item carried in HarveyRobot's scooper has been taken out, from the camera.

The phone camera rides on the robot, so the scooper sits at a fixed place at the bottom of every
upright picture. The watch learns how that place looks when the robot arrives with its item, then
reports "in" until the place looks different and holds still for `still_s`: the item is gone and
the hand that took it is away. A hand that reaches in and leaves without the item brings the
picture back to how it was learned, so it stays "in".

Learned from a picture of the empty scooper instead, the watch also splits what differs from it into
separate items (item_areas) and tells whether one item's place has emptied (changed_in).
"""
import numpy

JOIN = 7  # cells of the 160 x 56 place, see item_areas


class ScooperWatch:
    def __init__(self, box, learn_frames=5, pixel_change=35, changed_share=0.14, still_change=6.0,
                 still_s=1.0):
        import cv2
        self._cv2 = cv2
        self._box = box                        # left, top, right, bottom, as fractions of the picture
        self._learn_frames = learn_frames
        self._pixel_change = pixel_change      # 0 to 255, in any color channel
        self._changed_share = changed_share    # of the place's pixels
        self._still_change = still_change      # mean change from the previous picture, 0 to 255
        self._still_s = still_s
        self.reset()

    def reset(self):
        self._learning = []
        self._learned = None
        self._previous = None
        self._still_since = None
        self._out = False
        self._changed = None     # which of the place's pixels differ from the learned look, newest picture

    def _place(self, rgb):
        height, width = rgb.shape[:2]
        left, top, right, bottom = (round(f * s) for f, s in zip(self._box, (width, height, width, height)))
        place = self._cv2.resize(rgb[top:bottom, left:right], (160, 56), interpolation=self._cv2.INTER_AREA)
        # A blur, so the camera's noise and a one-pixel shake are not counted as change.
        return self._cv2.GaussianBlur(place, (7, 7), 0).astype(numpy.float32)

    def learn(self, rgb):
        """Takes the place's look from one upright RGB picture instead of learning it from the next ones."""
        self.reset()
        self._learned = self._place(rgb)

    def look(self, rgb, t):
        """Judges one upright RGB picture taken at time `t` (seconds). Returns what it saw."""
        place = self._place(rgb)
        if self._learned is None:
            self._learning.append(place)
            if len(self._learning) < self._learn_frames:
                return {"item": "learning", "seen": len(self._learning)}
            self._learned = numpy.median(numpy.stack(self._learning), axis=0)
            self._learning = []
            self._previous = place
            return {"item": "in", "changed": 0.0, "moving": 0.0}
        difference = place - self._learned
        # A light that brightens or dims the whole place moves every pixel alike; up to 18 levels of
        # that is taken off, so a passing shadow is not read as the item leaving.
        difference -= numpy.clip(numpy.median(difference, axis=(0, 1)), -18, 18)
        self._changed = numpy.abs(difference).max(axis=2) > self._pixel_change
        changed = float(self._changed.mean())
        moving = 0.0 if self._previous is None else float(numpy.abs(place - self._previous).mean())
        self._previous = place
        if not self._out:
            if changed >= self._changed_share and moving <= self._still_change:
                if self._still_since is None:
                    self._still_since = t
                self._out = t - self._still_since >= self._still_s
            else:
                self._still_since = None
        return {"item": "out" if self._out else "in", "changed": round(changed, 3), "moving": round(moving, 2)}

    def changed_box(self):
        """Where the newest picture differs from the learned look, as [left, top, right, bottom]
        fractions of the whole picture, or None when no patch of it does."""
        if self._changed is None:
            return None
        # An opening drops lone changed pixels (noise, a glint), so the box holds the changed patch.
        kept = self._cv2.morphologyEx(self._changed.astype(numpy.uint8), self._cv2.MORPH_OPEN,
                                      numpy.ones((3, 3), numpy.uint8))
        rows, columns = numpy.nonzero(kept)
        if not len(rows):
            return None
        return self._fractions(rows.tolist(), columns.tolist())

    def _fractions(self, rows, columns):
        height, width = self._changed.shape
        left, top, right, bottom = self._box
        across, down = (right - left) / width, (bottom - top) / height
        return [round(left + min(columns) * across, 4), round(top + min(rows) * down, 4),
                round(left + (max(columns) + 1) * across, 4), round(top + (max(rows) + 1) * down, 4)]

    def item_areas(self, min_share):
        """The separate patches where the newest picture differs from the learned look, one per item
        lying apart from the others, left to right. Each is {"box": [left, top, right, bottom] as
        fractions of the whole picture, "share": its changed pixels as a share of the place, "mask":
        where it lies in the place, for changed_in}. A patch under `min_share` is no item."""
        if self._changed is None:
            return []
        cv2 = self._cv2
        kept = cv2.morphologyEx(self._changed.astype(numpy.uint8), cv2.MORPH_OPEN, numpy.ones((3, 3), numpy.uint8))
        # One item can show as several patches where parts of it look like the empty scooper (a cable's
        # gaps, a board's holes): patches up to JOIN - 1 of the place's 160 columns apart count as one.
        # Items touching, or closer than that, read as one area.
        joined = cv2.dilate(kept, numpy.ones((JOIN, JOIN), numpy.uint8))
        count, labels = cv2.connectedComponents(joined, connectivity=8)
        areas = []
        for label in range(1, count):
            mask = labels == label
            own = mask & (kept > 0)
            share = float(own.mean())
            if share < min_share:
                continue
            rows, columns = numpy.nonzero(own)
            areas.append({"box": self._fractions(rows.tolist(), columns.tolist()), "share": round(share, 3),
                          "mask": mask})
        return sorted(areas, key=lambda area: area["box"][0])

    def changed_in(self, mask):
        """The share of a place's patch (a mask from item_areas) that differs from the learned look in
        the newest picture."""
        return float(self._changed[mask].mean()) if self._changed is not None and mask.any() else 0.0
