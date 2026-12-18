"""Trains the five-class item model (Boards, Power, Tools, Devices, Cables) on a processor, no GPU.

    python src/training/train_five_class.py --data DATA_FOLDER --work WORK_FOLDER

DATA_FOLDER holds one folder per class (any depth below it), as dataset/five-classes/README.md
describes. WORK_FOLDER keeps the cut-down copies of the pictures and the features, so a second
run skips work already done. The model goes to models/five_class/ and the measurements to
results/five_class/.

Steps:
1. Index: every picture's SHA-256 and a flip- and turn-proof difference hash. Exact copies are
   dropped; a picture found under two classes is dropped from both. Pictures whose hashes differ
   in at most NEAR_BITS of 272 bits are grouped, and a group stays in one split, so a flipped or
   re-saved copy of a test picture never sits in training.
2. Split by group within each class: about 70% train, 15% validation, 15% test (seed 42).
3. Features: EfficientNet-B0 pretrained on ImageNet, kept fixed, turns each picture into 1280
   numbers. Training pictures also give AUGMENTED_VIEWS changed copies (cut, turn, color, blur).
4. Last layer: a five-class linear layer with class-balanced loss; its weight decay is the one
   with the best mean per-class accuracy on validation. The test split is read once, at the end.
"""
import argparse
import hashlib
import json
import random
import sys
import time
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

import numpy

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from src.robot.item_class import (INPUT_SIZE, META_NAME, MODEL_DIR, WEIGHTS_NAME,  # noqa: E402
                                  build_model, prepare_picture)

CLASSES = ["Boards", "Power", "Tools", "Devices", "Cables"]
RESULTS_DIR = REPO_ROOT / "results" / "five_class"
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
SEED = 42
SPLIT = {"test": 0.15, "validation": 0.15}
CACHE_SHORT_SIDE = 288
# On the 5,158 E-Tadweer and web pictures, 4 of 272 bits put 195 pictures in groups (largest 57),
# 8 bits 310 (largest 114) and 24 bits 1,452 (largest 576, chained across a whole class).
HASH_SIDE = 17
NEAR_BITS = 8
AUGMENTED_VIEWS = 2
WEIGHT_DECAYS = [1e-4, 3e-4, 1e-3, 3e-3, 1e-2]


def dihedral_hashes(gray):
    """The 272-bit difference hash of a 17 x 17 gray picture in each of its 8 flips and quarter turns."""
    hashes = []
    for flipped in (gray, gray[:, ::-1]):
        for turns in range(4):
            view = numpy.rot90(flipped, turns)
            hashes.append(numpy.packbits((view[:, 1:] > view[:, :-1]).ravel()))
    return numpy.stack(hashes)


def index_one(job):
    path, cache_dir = job
    from PIL import Image, ImageOps

    data = Path(path).read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    cached = Path(cache_dir) / (sha + ".jpg")
    try:
        with Image.open(path) as picture:
            picture.draft("RGB", (CACHE_SHORT_SIDE * 2, CACHE_SHORT_SIDE * 2))
            picture = ImageOps.exif_transpose(picture).convert("RGB")
            width, height = picture.size
            scale = CACHE_SHORT_SIDE / min(width, height)
            if scale < 1:
                picture = picture.resize((max(1, round(width * scale)), max(1, round(height * scale))),
                                         Image.BILINEAR, reducing_gap=3.0)
            if not cached.exists():
                picture.save(cached, quality=95)
            gray = numpy.asarray(picture.convert("L").resize((HASH_SIDE, HASH_SIDE), Image.BILINEAR),
                                 dtype=numpy.int16)
    except Exception as error:  # an unreadable file is reported in the index, not trained on
        return {"path": path, "sha256": sha, "error": "%s: %s" % (type(error).__name__, error)}
    return {"path": path, "sha256": sha, "size": [width, height], "hashes": dihedral_hashes(gray)}


def find_pictures(data):
    found = []
    for label in CLASSES:
        folder = data / label
        if not folder.is_dir():
            raise SystemExit("missing class folder: %s" % folder)
        found += [(str(p), label) for p in sorted(folder.rglob("*")) if p.suffix.lower() in IMAGE_TYPES]
    return found


def group_near_copies(hashes):
    """Union-find over pictures whose hashes, in any of the 8 views of the second, differ in <= NEAR_BITS."""
    side = HASH_SIDE * (HASH_SIDE - 1)
    bits = numpy.unpackbits(numpy.stack(hashes), axis=2)[:, :, :side].astype(numpy.float32)  # n x 8 x 272
    base = bits[:, 0, :]
    parent = list(range(len(hashes)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for start in range(0, len(base), 512):
        block = base[start:start + 512]
        nearest = None
        for view in range(8):
            other = bits[:, view, :]
            distance = block.sum(1)[:, None] + other.sum(1)[None, :] - 2 * block @ other.T
            nearest = distance if nearest is None else numpy.minimum(nearest, distance)
        for i, j in zip(*numpy.nonzero(nearest <= NEAR_BITS)):
            a, b = root(start + i), root(j)
            if a != b:
                parent[a] = b
    return [root(i) for i in range(len(hashes))]


def split_groups(rows):
    by_class = defaultdict(lambda: defaultdict(list))
    for row in rows:
        by_class[row["class"]][row["group"]].append(row)
    for label in CLASSES:
        groups = list(by_class[label].values())
        # One generator per class, so pictures added to one class leave the others' splits as they were.
        random.Random("%d-%s" % (SEED, label)).shuffle(groups)
        total = sum(len(g) for g in groups)
        filled = Counter()
        for group in groups:
            split = "train"
            for name in ("test", "validation"):
                if filled[name] < SPLIT[name] * total:
                    split = name
                    break
            filled[split] += len(group)
            for row in group:
                row["split"] = split


def build_index(data, work, processes):
    cache = work / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    found = find_pictures(data)
    started = time.time()
    with Pool(processes) as pool:
        results = pool.map(index_one, [(path, str(cache)) for path, _ in found], chunksize=16)
    labels = dict(found)
    unreadable = [r for r in results if "error" in r]
    readable = [dict(r, **{"class": labels[r["path"]]}) for r in results if "error" not in r]
    classes_of = defaultdict(set)
    for row in readable:
        classes_of[row["sha256"]].add(row["class"])
    seen, rows, dropped = set(), [], Counter()
    for row in readable:
        if len(classes_of[row["sha256"]]) > 1:
            dropped["same file under two classes"] += 1
            continue
        if row["sha256"] in seen:
            dropped["exact copy"] += 1
            continue
        seen.add(row["sha256"])
        rows.append(row)
    groups = group_near_copies([r["hashes"] for r in rows])
    for row, group in zip(rows, groups):
        row["group"] = group
        del row["hashes"]
        row["path"] = str(Path(row["path"]).relative_to(data)).replace("\\", "/")
    split_groups(rows)
    sizes = Counter(groups)
    summary = {
        "pictures_found": len(found), "unreadable": [{"path": r["path"], "error": r["error"]} for r in unreadable],
        "dropped": dict(dropped), "kept": len(rows), "near_copy_groups": len(sizes),
        "pictures_in_groups_of_2_or_more": sum(n for n in sizes.values() if n > 1),
        "largest_group": max(sizes.values()) if sizes else 0, "index_seconds": round(time.time() - started, 1),
    }
    return rows, summary


class Views:
    """Pictures for the feature pass: one plain view, or a changed view for training."""

    def __init__(self, items, cache):
        self.items, self.cache = items, cache
        self._changes = None

    def __len__(self):
        return len(self.items)

    def __getitem__(self, i):
        from PIL import Image

        sha, changed = self.items[i]
        with Image.open(self.cache / (sha + ".jpg")) as picture:
            picture = picture.convert("RGB")
        if changed:
            if self._changes is None:
                from torchvision import transforms as T
                self._changes = T.Compose([
                    T.RandomResizedCrop(INPUT_SIZE, scale=(0.4, 1.0), ratio=(0.6, 1.67)),
                    T.RandomHorizontalFlip(), T.RandomVerticalFlip(), T.RandomRotation(25),
                    T.ColorJitter(0.35, 0.35, 0.35, 0.05), T.RandomGrayscale(0.05),
                    T.RandomApply([T.GaussianBlur(5, (0.1, 2.0))], p=0.3),
                ])
            picture = self._changes(picture)
        return prepare_picture(picture)


def extract(rows, work, threads, workers):
    """Features of every view the split needs. Each view's features are kept in WORK/features.npz
    under "<sha256>:<view>", view 0 the plain one, so a later run computes only new views."""
    import torch
    import torchvision

    torch.manual_seed(SEED)
    torch.set_num_threads(threads)
    weights = torchvision.models.EfficientNet_B0_Weights.IMAGENET1K_V1
    store_path = work / "features.npz"
    store = dict(numpy.load(store_path)) if store_path.exists() else {}
    wanted = []
    for row in rows:
        views = 1 + (AUGMENTED_VIEWS if row["split"] == "train" else 0)
        wanted += [(row["sha256"], view) for view in range(views)]
    # Plain views first, so a stopped run has already kept what validation and test need.
    missing = sorted(((sha, view) for sha, view in wanted if "%s:%d" % (sha, view) not in store),
                     key=lambda item: item[1])
    print("features: %d views wanted, %d to compute" % (len(wanted), len(missing)), flush=True)
    started = time.time()
    if missing:
        backbone = torchvision.models.efficientnet_b0(weights=weights).eval()
        backbone.classifier = torch.nn.Identity()
        loader = torch.utils.data.DataLoader(Views([(sha, view > 0) for sha, view in missing], work / "cache"),
                                             batch_size=32, num_workers=workers)
        done = 0
        with torch.inference_mode():
            for batch in loader:
                for (sha, view), vector in zip(missing[done:done + len(batch)], backbone(batch).numpy()):
                    store["%s:%d" % (sha, view)] = vector.astype(numpy.float32)
                done += len(batch)
                if done % 640 < 32:
                    print("features: %d of %d, %.0f s" % (done, len(missing), time.time() - started), flush=True)
                if done % 1280 < 32:
                    numpy.savez(store_path, **store)
        numpy.savez(store_path, **store)
    out = {}
    for split in ("train", "validation", "test"):
        chosen = [r for r in rows if r["split"] == split]
        views = 1 + (AUGMENTED_VIEWS if split == "train" else 0)
        keys = ["%s:%d" % (r["sha256"], view) for view in range(views) for r in chosen]
        labels = [CLASSES.index(r["class"]) for _ in range(views) for r in chosen]
        out[split] = (numpy.stack([store[k] for k in keys]), numpy.array(labels))
    return out, time.time() - started, len(missing), weights


def fit_layer(features, labels, decay):
    import torch

    torch.manual_seed(SEED)
    x, y = torch.from_numpy(features), torch.from_numpy(labels).long()
    counts = torch.bincount(y, minlength=len(CLASSES)).float()
    balance = counts.sum() / (len(CLASSES) * counts.clamp(min=1))
    layer = torch.nn.Linear(x.shape[1], len(CLASSES))
    optimizer = torch.optim.LBFGS(layer.parameters(), lr=1, max_iter=500, history_size=20,
                                  line_search_fn="strong_wolfe")
    loss_of = torch.nn.CrossEntropyLoss(weight=balance)

    def closure():
        optimizer.zero_grad()
        loss = loss_of(layer(x), y) + decay * layer.weight.pow(2).sum()
        loss.backward()
        return loss

    optimizer.step(closure)
    return layer


def scores(layer, features, labels):
    import torch

    with torch.inference_mode():
        probabilities = torch.softmax(layer(torch.from_numpy(features)), 1).numpy()
    predicted = probabilities.argmax(1)
    matrix = numpy.zeros((len(CLASSES), len(CLASSES)), dtype=int)
    for truth, guess in zip(labels, predicted):
        matrix[truth, guess] += 1
    per_class = {c: (float(matrix[i, i] / matrix[i].sum()) if matrix[i].sum() else None)
                 for i, c in enumerate(CLASSES)}
    present = [v for v in per_class.values() if v is not None]
    return {"accuracy": float((predicted == labels).mean()), "mean_per_class": float(numpy.mean(present)),
            "per_class": per_class, "confusion": matrix.tolist(), "probabilities": probabilities}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--threads", type=int, default=6)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--machine", default="", help="the computer's kind, written beside the times")
    args = parser.parse_args()
    import torch

    started = time.time()
    args.work.mkdir(parents=True, exist_ok=True)
    rows, summary = build_index(args.data, args.work, args.workers + 1)
    print(json.dumps(summary, indent=1), flush=True)
    counts = {c: {s: sum(1 for r in rows if r["class"] == c and r["split"] == s)
                  for s in ("train", "validation", "test")} for c in CLASSES}
    print(json.dumps(counts, indent=1), flush=True)

    features, feature_seconds, computed, weights = extract(rows, args.work, args.threads, args.workers)
    train_x, train_y = features["train"]
    val_x, val_y = features["validation"]
    test_x, test_y = features["test"]
    tried = []
    for decay in WEIGHT_DECAYS:
        layer = fit_layer(train_x, train_y, decay)
        got = scores(layer, val_x, val_y)
        tried.append({"weight_decay": decay, "validation_accuracy": got["accuracy"],
                      "validation_mean_per_class": got["mean_per_class"]})
        print("weight decay %g: validation accuracy %.4f, mean per class %.4f"
              % (decay, got["accuracy"], got["mean_per_class"]), flush=True)
    # Ties go to the larger decay, the simpler layer.
    best = max(reversed(tried), key=lambda t: t["validation_mean_per_class"])
    layer = fit_layer(train_x, train_y, best["weight_decay"])
    validation = scores(layer, val_x, val_y)
    test = scores(layer, test_x, test_y)

    model = build_model(CLASSES)
    backbone = torch.hub.load_state_dict_from_url(weights.url, progress=False)
    backbone = {k: v for k, v in backbone.items() if not k.startswith("classifier.")}
    state = model.state_dict()
    state.update(backbone)
    state["classifier.1.weight"] = layer.weight.detach().clone()
    state["classifier.1.bias"] = layer.bias.detach().clone()
    model.load_state_dict(state)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    weights_path = MODEL_DIR / WEIGHTS_NAME
    torch.save(model.state_dict(), weights_path)
    weights_sha = hashlib.sha256(weights_path.read_bytes()).hexdigest()
    meta = {
        "classes": CLASSES, "input_size": INPUT_SIZE, "backbone": "torchvision efficientnet_b0 IMAGENET1K_V1",
        "weight_decay": best["weight_decay"], "weights_sha256": weights_sha, "torch": torch.__version__,
    }
    (MODEL_DIR / META_NAME).write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    total = time.time() - started
    report = {
        "machine": args.machine,
        "index": summary, "counts": counts, "augmented_views_per_training_picture": AUGMENTED_VIEWS,
        "weight_decays_tried": tried, "chosen_weight_decay": best["weight_decay"],
        "validation": {k: v for k, v in validation.items() if k != "probabilities"},
        "test": {k: v for k, v in test.items() if k != "probabilities"},
        "seconds": {"features": round(feature_seconds), "views_computed": computed, "total": round(total)},
        "threads": args.threads, "torch": torch.__version__, "weights_sha256": weights_sha,
    }
    (RESULTS_DIR / "results.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    test_rows = [r for r in rows if r["split"] == "test"]
    with open(RESULTS_DIR / "split.csv", "w", encoding="utf-8", newline="\n") as f:
        f.write("path,class,split,group,sha256\n")
        for r in sorted(rows, key=lambda r: r["path"]):
            f.write('"%s",%s,%s,%d,%s\n' % (r["path"].replace('"', '""'), r["class"], r["split"], r["group"],
                                             r["sha256"]))
    with open(RESULTS_DIR / "test_predictions.csv", "w", encoding="utf-8", newline="\n") as f:
        f.write("path,class,predicted,confidence\n")
        for r, p in zip(test_rows, test["probabilities"]):
            f.write('"%s",%s,%s,%.4f\n' % (r["path"].replace('"', '""'), r["class"], CLASSES[int(p.argmax())],
                                          float(p.max())))
    print("test accuracy %.4f, mean per class %.4f" % (test["accuracy"], test["mean_per_class"]))
    print(json.dumps(test["per_class"], indent=1))
    print("features %.0f s, total %.0f s" % (feature_seconds, total))


if __name__ == "__main__":
    main()
