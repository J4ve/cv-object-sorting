"""Intent (the task's constraint: keep a held-out test set): a flipped, turned or re-saved copy of
a picture lands in the same split as the picture, so the test split never scores a copy of a
training picture, while different photos stay apart. Pictures are the repository's real sample
photos."""
import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageOps

import sys
REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from src.training.train_five_class import group_near_copies, index_one, split_groups  # noqa: E402

SAMPLES = sorted((REPO / "src" / "vision" / "samples").glob("*.jpg"))


def hashes_of(pictures):
    with tempfile.TemporaryDirectory() as folder:
        rows = []
        for i, picture in enumerate(pictures):
            path = Path(folder) / ("%d.jpg" % i)
            picture.save(path, quality=70)
            rows.append(index_one((str(path), folder))["hashes"])
        return rows


class NearCopies(unittest.TestCase):
    def test_flipped_turned_and_resaved_copies_join_their_picture_and_other_photos_do_not(self):
        with Image.open(SAMPLES[0]) as photo:
            photo = photo.convert("RGB")
        others = []
        for path in SAMPLES[1:]:
            with Image.open(path) as other:
                others.append(other.convert("RGB"))
        copies = [photo, ImageOps.mirror(photo), photo.transpose(Image.Transpose.ROTATE_90),
                  photo.resize((photo.width // 2, photo.height // 2))]
        groups = group_near_copies(hashes_of(copies + others))
        self.assertEqual(len(set(groups[:4])), 1, groups)
        self.assertEqual(len(set(groups)), 1 + len(others), groups)

    def test_a_group_stays_in_one_split(self):
        rows = [{"class": "Tools", "group": g, "sha256": str(i)} for i, g in enumerate([0] * 5 + list(range(1, 30)))]
        split_groups(rows)
        self.assertEqual(len({r["split"] for r in rows[:5]}), 1)
        self.assertEqual({r["split"] for r in rows}, {"train", "validation", "test"})


if __name__ == "__main__":
    unittest.main()
