"""Fine-tunes the five-class model's last layer with the team's own item photos and public look-alikes.

    python src/training/finetune_five_class.py STAGE --work WORK_FOLDER --own-photos FOLDER
        --own-labels CSV --lookalikes FOLDER [--chargers-as-power] [settings]

STAGE is one of:
    features  read each own photo (plain and OWN_VIEWS - 1 changed copies) and each look-alike photo
              into 1,280 numbers, cached in WORK_FOLDER.
    sweep     fit the layer for each setting in --own-weights x --lookalike-weights x --decays and
              print validation, held-out look-alike and own-photo scores. Pick on validation only.
    check     with the chosen settings, fit once per own item with that item left out, and score it:
              how the model names an item it has never seen.
    export    fit on everything with the chosen settings, read the test split once, and write the
              model into models/five_class/ (or --out).

WORK_FOLDER is train_five_class.py's work folder; its features.npz holds the dataset's numbers.
--own-labels is a CSV with columns file, item and class: photos of one physical item share an item,
so the check leaves them out together. Own photos are not committed. Look-alikes are the photos
listed in dataset/five-classes/manifest-lookalikes.csv, saved under --lookalikes at their file path;
rows marked held_out are never trained on.

The backbone stays fixed, as in train_five_class.py. The new layer starts from the one train_five_class.py
made (--base) and is pulled toward it (--decay times the squared distance), so the 897-photo test score is the guard
that what the dataset taught is kept.
"""
import argparse
import csv
import ctypes
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from src.robot.item_class import META_NAME, MODEL_DIR, WEIGHTS_NAME, ItemClassifier, prepare_picture  # noqa: E402

CLASSES = ["Boards", "Power", "Tools", "Devices", "Cables"]
FIVE_CLASS_DATA = REPO_ROOT / "dataset" / "five-classes"
SPLIT_CSV = REPO_ROOT / "results" / "five_class" / "split.csv"
OWN_VIEWS = 41
LOOKALIKE_VIEWS = 3
# train_five_class.py reads each training photo plain and twice changed.
DATASET_TRAIN_VIEWS = 3
SEED = 42


def arguments():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", choices=["features", "sweep", "check", "export"])
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--own-photos", type=Path, required=True)
    parser.add_argument("--own-labels", type=Path, required=True)
    parser.add_argument("--lookalikes", type=Path, required=True)
    parser.add_argument("--chargers-as-power", action="store_true",
                        help="train the dataset's charger-with-cable photos (charger-photos.csv) as Power, not Cables")
    parser.add_argument("--own-weight", type=float, default=4.0)
    parser.add_argument("--lookalike-weight", type=float, default=1.0)
    parser.add_argument("--decay", type=float, default=0.01)
    parser.add_argument("--own-weights", default="4")
    parser.add_argument("--lookalike-weights", default="1,3")
    parser.add_argument("--decays", default="0.003,0.01,0.03")
    parser.add_argument("--base", type=Path, default=MODEL_DIR,
                        help="the model folder train_five_class.py wrote, whose last layer is the starting point")
    parser.add_argument("--out", type=Path, default=MODEL_DIR)
    args = parser.parse_args()
    if "fine_tune" in json.loads((args.base / META_NAME).read_text(encoding="utf-8")):
        # Starting from an already fine-tuned layer would pull toward it, not toward what the dataset taught.
        raise SystemExit("%s is already fine-tuned; run train_five_class.py again, or pass --base with its model"
                         % args.base)
    return args


def own_labels(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    for r in rows:
        if r["class"] not in CLASSES:
            raise SystemExit("%s: class %r is not one of %s" % (r["file"], r["class"], ", ".join(CLASSES)))
    return {r["file"]: (r["item"], r["class"]) for r in sorted(rows, key=lambda r: r["file"])}


def lookalike_rows():
    rows = list(csv.DictReader(open(FIVE_CLASS_DATA / "manifest-lookalikes.csv", encoding="utf-8")))
    return sorted(rows, key=lambda r: r["file"])


def changes():
    from torchvision import transforms as T

    usual = T.Compose([
        T.RandomResizedCrop(224, scale=(0.4, 1.0), ratio=(0.6, 1.67)),
        T.RandomHorizontalFlip(), T.RandomVerticalFlip(), T.RandomRotation(25),
        T.ColorJitter(0.35, 0.35, 0.35, 0.05), T.RandomGrayscale(0.05),
        T.RandomApply([T.GaussianBlur(5, (0.1, 2.0))], p=0.3),
    ])
    # The robot loop squeezes a wide strip (the scooper) into a square, so a quarter of an own photo's
    # changed copies are wide cuts.
    wide = T.Compose([
        T.RandomResizedCrop((224, 224), scale=(0.5, 1.0), ratio=(1.7, 3.4)),
        T.RandomHorizontalFlip(), T.RandomRotation(10),
        T.ColorJitter(0.35, 0.35, 0.35, 0.05), T.RandomApply([T.GaussianBlur(5, (0.1, 2.0))], p=0.3),
    ])
    return usual, wide


def open_rgb(path):
    from PIL import Image

    with Image.open(path) as picture:
        return picture.convert("RGB")


def features_stage(args, own):
    import torch
    from PIL import Image

    torch.manual_seed(SEED)
    backbone = ItemClassifier().model
    backbone.classifier = torch.nn.Identity()
    usual, wide = changes()
    started = time.time()
    store = {}
    for name in own:
        full = open_rgb(args.own_photos / name)
        small = full.copy()
        # Phone photos are about 2,048 pixels; changed copies are cut from a 288-pixel copy, as in training.
        small.thumbnail((10000, 288) if full.height < full.width else (288, 10000), Image.BILINEAR)
        views = [prepare_picture(full)] + [prepare_picture((wide if k % 4 == 3 else usual)(small))
                                           for k in range(OWN_VIEWS - 1)]
        with torch.inference_mode():
            for k, vector in enumerate(backbone(torch.stack(views)).numpy()):
                store["%s:%d" % (name, k)] = vector.astype(numpy.float32)
        print("own %s, %.0f s" % (name, time.time() - started), flush=True)
    numpy.savez(args.work / "own_features.npz", **store)

    store = {}
    for r in lookalike_rows():
        views = 1 if r["held_out"] == "yes" else LOOKALIKE_VIEWS
        picture = open_rgb(args.lookalikes / r["file"])
        batch = [prepare_picture(picture)] + [prepare_picture(usual(picture)) for _ in range(views - 1)]
        with torch.inference_mode():
            for v, vector in enumerate(backbone(torch.stack(batch)).numpy()):
                store["%s:%d" % (r["file"], v)] = vector.astype(numpy.float32)
    numpy.savez(args.work / "lookalike_features.npz", **store)
    print("features done, %.0f s" % (time.time() - started), flush=True)


def dataset_splits(args):
    store = numpy.load(args.work / "features.npz")
    rows = list(csv.DictReader(open(SPLIT_CSV, encoding="utf-8")))
    chargers = {r["path"] for r in csv.DictReader(open(FIVE_CLASS_DATA / "charger-photos.csv", encoding="utf-8"))}
    power = CLASSES.index("Power")
    data = {}
    for split, views in (("train", DATASET_TRAIN_VIEWS), ("validation", 1), ("test", 1)):
        chosen = [r for r in rows if r["split"] == split]
        x = numpy.stack([store["%s:%d" % (r["sha256"], v)] for v in range(views) for r in chosen])
        original = numpy.array([CLASSES.index(r["class"]) for _ in range(views) for r in chosen])
        moved = numpy.array([power if r["path"] in chargers else CLASSES.index(r["class"])
                             for _ in range(views) for r in chosen])
        data[split] = {"x": x, "y": moved if args.chargers_as_power else original,
                       "original_labels": original, "chargers_as_power": moved}
    return data


def committed_layer(base):
    import torch

    state = torch.load(base / WEIGHTS_NAME, map_location="cpu", weights_only=True)
    layer = torch.nn.Linear(state["classifier.1.weight"].shape[1], len(CLASSES))
    layer.load_state_dict({"weight": state["classifier.1.weight"], "bias": state["classifier.1.bias"]})
    return layer


def fit(base, x, y, w, decay):
    import torch

    torch.manual_seed(SEED)
    x, y, w = torch.from_numpy(x), torch.from_numpy(y).long(), torch.from_numpy(w).float()
    layer = committed_layer(base)
    anchor = layer.weight.detach().clone()
    optimizer = torch.optim.LBFGS(layer.parameters(), lr=1, max_iter=500, history_size=20, line_search_fn="strong_wolfe")
    loss_of = torch.nn.CrossEntropyLoss(reduction="none")

    def closure():
        optimizer.zero_grad()
        loss = (loss_of(layer(x), y) * w).sum() / w.sum() + decay * (layer.weight - anchor).pow(2).sum()
        loss.backward()
        return loss

    optimizer.step(closure)
    return layer


def probabilities(layer, x):
    import torch

    with torch.inference_mode():
        return torch.softmax(layer(torch.from_numpy(x)), 1).numpy()


def score(p, y):
    guess = p.argmax(1)
    per_class = {c: "%d of %d" % (int((guess[y == i] == i).sum()), int((y == i).sum()))
                 for i, c in enumerate(CLASSES) if (y == i).any()}
    return {"right": int((guess == y).sum()), "of": int(len(y)), "per_class": per_class}


class Inputs:
    def __init__(self, args, own):
        self.args, self.own = args, own
        self.data = dataset_splits(args)
        self.own_store = dict(numpy.load(args.work / "own_features.npz"))
        self.look_store = dict(numpy.load(args.work / "lookalike_features.npz"))
        rows = lookalike_rows()
        self.held = [r for r in rows if r["held_out"] == "yes"]
        self.look_train = [("%s:%d" % (r["file"], v), r["class"]) for r in rows if r["held_out"] != "yes"
                           for v in range(LOOKALIKE_VIEWS)]

    def training_set(self, names, own_weight, lookalike_weight):
        train = self.data["train"]
        counts = numpy.bincount(train["y"], minlength=len(CLASSES)).astype(float)
        balance = counts.sum() / (len(CLASSES) * counts)
        xs, ys, ws = [train["x"]], [train["y"]], [balance[train["y"]]]
        if names:
            xs.append(numpy.stack([self.own_store["%s:%d" % (n, k)] for n in names for k in range(OWN_VIEWS)]))
            y = numpy.array([CLASSES.index(self.own[n][1]) for n in names for _ in range(OWN_VIEWS)])
            ys.append(y)
            ws.append(balance[y] * own_weight)
        xs.append(numpy.stack([self.look_store[k] for k, _ in self.look_train]))
        y = numpy.array([CLASSES.index(c) for _, c in self.look_train])
        ys.append(y)
        ws.append(balance[y] * lookalike_weight)
        return numpy.concatenate(xs).astype(numpy.float32), numpy.concatenate(ys), numpy.concatenate(ws)

    def held_out_lookalikes(self, layer):
        x = numpy.stack([self.look_store["%s:0" % r["file"]] for r in self.held])
        return score(probabilities(layer, x), numpy.array([CLASSES.index(r["class"]) for r in self.held]))

    def own_plain(self, layer):
        names = list(self.own)
        p = probabilities(layer, numpy.stack([self.own_store["%s:0" % n] for n in names]))
        return score(p, numpy.array([CLASSES.index(self.own[n][1]) for n in names]))

    def splits(self, layer, names):
        return {s: {labels: score(probabilities(layer, self.data[s]["x"]), self.data[s][labels])
                    for labels in ("original_labels", "chargers_as_power")} for s in names}


def sweep_stage(inputs, args):
    base = committed_layer(args.base)
    print("committed layer: validation %d, held-out look-alikes %d of %d, own %d of %d" % (
        score(probabilities(base, inputs.data["validation"]["x"]), inputs.data["validation"]["y"])["right"],
        inputs.held_out_lookalikes(base)["right"], len(inputs.held),
        inputs.own_plain(base)["right"], len(inputs.own)), flush=True)
    for own_weight in [float(v) for v in args.own_weights.split(",")]:
        for lookalike_weight in [float(v) for v in args.lookalike_weights.split(",")]:
            for decay in [float(v) for v in args.decays.split(",")]:
                layer = fit(args.base, *inputs.training_set(list(inputs.own), own_weight, lookalike_weight), decay)
                v = score(probabilities(layer, inputs.data["validation"]["x"]), inputs.data["validation"]["y"])
                print("own weight %g, look-alike weight %g, decay %g: validation %d of %d, held-out look-alikes %d of %d,"
                      " own %d of %d" % (own_weight, lookalike_weight, decay, v["right"], v["of"],
                                         inputs.held_out_lookalikes(layer)["right"], len(inputs.held),
                                         inputs.own_plain(layer)["right"], len(inputs.own)), flush=True)


def check_stage(inputs, args):
    report = {"left_out": {}}
    for item in sorted({item for item, _ in inputs.own.values()}):
        keep = [n for n in inputs.own if inputs.own[n][0] != item]
        layer = fit(args.base, *inputs.training_set(keep, args.own_weight, args.lookalike_weight), args.decay)
        for n in inputs.own:
            if inputs.own[n][0] == item:
                p = probabilities(layer, inputs.own_store["%s:0" % n][None])[0]
                report["left_out"][n] = {"item": item, "class": inputs.own[n][1],
                                         "named": CLASSES[int(p.argmax())], "confidence": round(float(p.max()), 3)}
        print("left out", item, flush=True)
    rows = report["left_out"].values()
    report["right"] = "%d of %d photos" % (sum(r["named"] == r["class"] for r in rows), len(rows))
    print(json.dumps(report, indent=1))


def export_stage(inputs, args):
    import torch

    base = committed_layer(args.base)
    layer = fit(args.base, *inputs.training_set(list(inputs.own), args.own_weight, args.lookalike_weight), args.decay)
    state = torch.load(args.base / WEIGHTS_NAME, map_location="cpu", weights_only=True)
    state["classifier.1.weight"] = layer.weight.detach().clone()
    state["classifier.1.bias"] = layer.bias.detach().clone()
    meta = json.loads((args.base / META_NAME).read_text(encoding="utf-8"))
    args.out.mkdir(parents=True, exist_ok=True)
    torch.save(state, args.out / WEIGHTS_NAME)
    meta["fine_tune"] = {"own_photos": len(inputs.own), "own_views": OWN_VIEWS, "own_weight": args.own_weight,
                         "lookalikes_trained": len(inputs.look_train) // LOOKALIKE_VIEWS,
                         "lookalike_weight": args.lookalike_weight, "decay_toward_committed": args.decay,
                         "chargers_as_power": args.chargers_as_power}
    meta["weights_sha256"] = hashlib.sha256((args.out / WEIGHTS_NAME).read_bytes()).hexdigest()
    (args.out / META_NAME).write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    result = {"before": {**inputs.splits(base, ("validation", "test")),
                         "held_out_lookalikes": inputs.held_out_lookalikes(base), "own": inputs.own_plain(base)},
              "after": {**inputs.splits(layer, ("validation", "test")),
                        "held_out_lookalikes": inputs.held_out_lookalikes(layer), "own": inputs.own_plain(layer)},
              "settings": meta["fine_tune"], "weights_sha256": meta["weights_sha256"]}
    print(json.dumps(result, indent=1))


def main():
    args = arguments()
    if sys.platform == "win32":
        # Idle priority: the robot loop shares this laptop's processor and must not wait on training.
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x40)
    import torch

    torch.set_num_threads(1)
    own = own_labels(args.own_labels)
    if args.stage == "features":
        features_stage(args, own)
        return
    inputs = Inputs(args, own)
    {"sweep": sweep_stage, "check": check_stage, "export": export_stage}[args.stage](inputs, args)


if __name__ == "__main__":
    main()
