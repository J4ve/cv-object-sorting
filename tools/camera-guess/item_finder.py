"""Finds the items in one camera picture, with OpenCV, as boxes in fractions of its size.

An item is whatever stands out from the floor's color, outside the area where the robot's scoop
shows. This is the item-finding part of src/robot/sorting_vision.py from the robot's sorting
code, which is not merged yet: the settings and steps are the same, without its sorting zones.
Once that code is merged, this file should import it instead of keeping a copy.
"""
import cv2
import numpy as np

DEFAULTS = {
    "roi": [0.0, 0.0, 1.0, 1.0],   # the floor part of the picture: items outside are ignored
    "scoop": [0.3, 0.82, 0.7, 1.0],
    "floor_delta": 22,             # how far from the floor's color a pixel must be to count
    "join_px": 31,                 # pieces of one item closer than this, at 640 wide, are joined
    "min_item_area": 0.008,        # fractions of the whole picture
    "max_item_area": 0.6,
}
WIDTH = 640


def decode(jpeg):
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("not a picture")
    return image


def find_items(image, settings=None):
    """[(x0, y0, x1, y1), ...] for a BGR picture, in fractions of its size."""
    s = dict(DEFAULTS, **(settings or {}))
    h, w = image.shape[:2]
    small = cv2.resize(image, (WIDTH, round(h * WIDTH / w)), interpolation=cv2.INTER_AREA)
    h, w = small.shape[:2]
    floor = _rectangle(s["roi"], w, h)
    floor[_rectangle(s["scoop"], w, h) > 0] = 0
    blurred = cv2.GaussianBlur(small, (5, 5), 0)
    open_floor = floor > 0
    if not open_floor.any():
        return []
    lab = cv2.cvtColor(blurred, cv2.COLOR_BGR2LAB).astype(np.float32)
    difference = lab - np.median(lab[open_floor], axis=0)
    difference[..., 0] *= 0.5  # shadows change lightness far more than color
    mask = ((np.linalg.norm(difference, axis=2) > s["floor_delta"]) & open_floor).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (s["join_px"],) * 2))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for contour in contours:
        area = cv2.contourArea(contour) / (w * h)
        if s["min_item_area"] <= area <= s["max_item_area"]:
            x, y, bw, bh = cv2.boundingRect(contour)
            boxes.append((x / w, y / h, (x + bw) / w, (y + bh) / h))
    return boxes


def _rectangle(box, w, h):
    mask = np.zeros((h, w), np.uint8)
    mask[round(box[1] * h):round(box[3] * h), round(box[0] * w):round(box[2] * w)] = 255
    return mask


def crop(image, box, margin=0.15):
    """The square around an item, as RGB, which is what the classifier was trained on."""
    h, w = image.shape[:2]
    x0, y0, x1, y1 = box
    side = max((x1 - x0) * w, (y1 - y0) * h) * (1 + 2 * margin)
    side = min(round(side), w, h)
    left = min(max(round((x0 + x1) / 2 * w - side / 2), 0), w - side)
    top = min(max(round((y0 + y1) / 2 * h - side / 2), 0), h - side)
    return cv2.cvtColor(image[top:top + side, left:left + side], cv2.COLOR_BGR2RGB)
