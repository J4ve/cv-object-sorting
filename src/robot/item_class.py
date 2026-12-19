"""Names the class of the item HarveyRobot carries, from one picture: Boards, Power, Tools, Devices or Cables.

The model is EfficientNet-B0 (torchvision, pretrained on ImageNet) with its last layer replaced by
a five-class one trained by src/training/train_five_class.py. Training and the loop both prepare
a picture with `prepare_picture`, so the model sees pictures the way it was trained on them.
"""
import json
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "five_class"
WEIGHTS_NAME = "five_class_efficientnet_b0.pt"
META_NAME = "five_class.json"
INPUT_SIZE = 224
# ImageNet's channel means and spreads, which the pretrained EfficientNet-B0 expects.
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)


def prepare_picture(picture):
    """A PIL picture squeezed to 224 x 224 (aspect not kept) as a normalized 3 x 224 x 224 tensor.

    Squeezed rather than cut to a square, so an item at the edge of the cut-out area is not lost."""
    import torch
    from PIL import Image

    picture = picture.convert("RGB").resize((INPUT_SIZE, INPUT_SIZE), Image.BILINEAR, reducing_gap=3.0)
    tensor = torch.frombuffer(bytearray(picture.tobytes()), dtype=torch.uint8)
    tensor = tensor.view(INPUT_SIZE, INPUT_SIZE, 3).permute(2, 0, 1).float().div_(255)
    mean = torch.tensor(MEAN).view(3, 1, 1)
    std = torch.tensor(STD).view(3, 1, 1)
    return (tensor - mean) / std


def build_model(classes):
    import torch
    import torchvision

    model = torchvision.models.efficientnet_b0(weights=None)
    model.classifier = torch.nn.Sequential(torch.nn.Dropout(0.2), torch.nn.Linear(1280, len(classes)))
    return model


class ItemClassifier:
    """Loads the exported five-class model once; `probabilities(picture)` gives one per class."""

    def __init__(self, folder=MODEL_DIR, threads=None):
        import torch

        folder = Path(folder)
        self.meta = json.loads((folder / META_NAME).read_text(encoding="utf-8"))
        self.classes = list(self.meta["classes"])
        self._torch = torch
        if threads:
            torch.set_num_threads(threads)
        self.model = build_model(self.classes)
        state = torch.load(folder / WEIGHTS_NAME, map_location="cpu", weights_only=True)
        self.model.load_state_dict(state)
        self.model.eval()
        self.weights_sha256 = self.meta.get("weights_sha256")

    def probabilities_batch(self, pictures):
        torch = self._torch
        with torch.inference_mode():
            batch = torch.stack([prepare_picture(p) for p in pictures])
            return torch.softmax(self.model(batch), dim=1).tolist()

    def probabilities(self, picture):
        return dict(zip(self.classes, self.probabilities_batch([picture])[0]))
