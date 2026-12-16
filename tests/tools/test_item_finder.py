"""Tests for tools/camera-guess/item_finder.py, the camera guess tool's copy of the robot sorting
code's item finder. Needs the packages in requirements.txt (OpenCV and NumPy).

Intent: the camera guess page boxes each item found on a frame, using the robot sorting code's
item finder. The photo is a real RealWaste sample the repository ships, not a robot camera view.

Run from the repository root: python -m unittest tests.tools.test_item_finder
"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("item_finder", ROOT / "tools" / "camera-guess" / "item_finder.py")
item_finder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(item_finder)

NO_SCOOP = {"scoop": [0, 1, 0, 1]}


def photo(name):
    return item_finder.decode((ROOT / "src" / "vision" / "samples" / f"{name}_sample.jpg").read_bytes())


class FindItemsTest(unittest.TestCase):
    def test_boxes_the_one_item_and_crops_it_square(self):
        # Read off the 512-pixel photo by eye: the bottle's body spans about x 145 to 338 and
        # y 80 to 425. Its shadow may widen the box, but not to the whole picture.
        image = photo("plastic")
        boxes = item_finder.find_items(image, NO_SCOOP)
        self.assertEqual(len(boxes), 1)
        x0, y0, x1, y1 = (v * 512 for v in boxes[0])
        self.assertTrue(x0 <= 160 and x1 >= 325 and y0 <= 95 and y1 >= 410, boxes[0])
        self.assertLess((x1 - x0) * (y1 - y0), 0.6 * 512 * 512, boxes[0])
        cut = item_finder.crop(image, boxes[0])
        self.assertEqual(cut.shape[0], cut.shape[1])
        self.assertGreaterEqual(cut.shape[0], y1 - y0 - 2)

    def test_the_scoop_area_is_not_searched(self):
        self.assertEqual(item_finder.find_items(photo("plastic"), {"scoop": [0, 0, 1, 1]}), [])


if __name__ == "__main__":
    unittest.main()
