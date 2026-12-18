# Five-class item model (robot sorting)

This model names the item in the robot's scooper as one of five classes: Boards, Power, Tools,
Devices and Cables. The sorting mission (`src/robot/sort_mission.py`) uses it to choose which
station sign to drive to. It is separate from the waste classifier in `models/` (the Midterm
model), and it is used only by the robot loop.

<table>
  <tr><th>File</th><th>What it holds</th></tr>
  <tr><td><code>five_class_efficientnet_b0.pt</code></td><td>The whole model's weights (a PyTorch state dict, about 16 MB)</td></tr>
  <tr><td><code>five_class.json</code></td><td>The class order, input size, backbone, chosen weight decay, the weights file's SHA-256 and the PyTorch version that wrote it</td></tr>
</table>

## How it was made

`src/training/train_five_class.py` builds it on a processor, with no graphics card:

1. Index every photo of the five-class dataset. Exact copies are dropped, and a file found under
   two classes is dropped.
2. Group near copies: a photo and its flipped, turned or re-saved copies share a group. Each
   class's groups are split 70% training, 15% validation and 15% test, so no test photo has a
   copy in training.
3. Turn each photo into 1,280 numbers with EfficientNet-B0 pretrained on ImageNet (torchvision),
   which stays fixed. Each training photo is also read twice more with random crops, flips,
   turns, color changes and blur.
4. Train a new last layer (five outputs) on those numbers with L-BFGS and class-balanced
   cross-entropy. The weight decay with the best mean per-class accuracy on validation is kept.
5. Score the held-out test photos once, and save the model.

## Results

Scored once on the held-out test photos, which were not used to train the layer or to choose the
weight decay. The class counts are photos after exact copies were dropped. Full numbers are in
`results/five_class/results.json`; every test photo's answer is in
`results/five_class/test_predictions.csv` and every photo's split in `results/five_class/split.csv`.

<table>
  <thead><tr><th>Class</th><th>Training</th><th>Validation</th><th>Test</th><th>Test pictures named right</th><th>Test accuracy</th></tr></thead>
  <tbody>
    <tr><td>Boards</td><td>856</td><td>184</td><td>184</td><td>179 of 184</td><td>97.3%</td></tr>
    <tr><td>Power</td><td>1,016</td><td>218</td><td>218</td><td>213 of 218</td><td>97.7%</td></tr>
    <tr><td>Tools</td><td>4</td><td>2</td><td>2</td><td>2 of 2</td><td>100.0%</td></tr>
    <tr><td>Devices</td><td>1,607</td><td>345</td><td>345</td><td>342 of 345</td><td>99.1%</td></tr>
    <tr><td>Cables</td><td>134</td><td>29</td><td>29</td><td>26 of 29</td><td>89.7%</td></tr>
  </tbody>
</table>

Test accuracy is 97.9% over 778 photos; the mean of the five per-class accuracies is 96.8%.
<strong>Tools has only 8 photos so far</strong> (4 to train on, mostly wire cutters by their file
names), so its 2 of 2 says little: it has not been shown to name a screwdriver, a drill or a hammer.

Rows are the true class, columns the class the model named:

<table>
  <thead><tr><th>True class</th><th>Named Boards</th><th>Named Power</th><th>Named Tools</th><th>Named Devices</th><th>Named Cables</th></tr></thead>
  <tbody>
    <tr><td>Boards</td><td>179</td><td>4</td><td>0</td><td>0</td><td>1</td></tr>
    <tr><td>Power</td><td>0</td><td>213</td><td>0</td><td>5</td><td>0</td></tr>
    <tr><td>Tools</td><td>0</td><td>0</td><td>2</td><td>0</td><td>0</td></tr>
    <tr><td>Devices</td><td>1</td><td>0</td><td>0</td><td>342</td><td>2</td></tr>
    <tr><td>Cables</td><td>0</td><td>0</td><td>0</td><td>3</td><td>26</td></tr>
  </tbody>
</table>

Time, on a laptop with an AMD Ryzen 5 PRO 5650U (processor only, 6 threads): the first run read
12,374 pictures (each training photo and its two changed copies) in 490 s, 560 s in all. Later
runs read only new photos; the run that made this model read 319 in 42 s, 170 s in all.
Run the way the robot loop runs it, the saved model named one test photo in a median of 151 ms
(slowest 1,184 ms) while other programs kept the processor about 80% busy. The same model size
took a median of 49.5 ms (slowest 254 ms) in an earlier check.

## Use it

```python
from PIL import Image
from src.robot.item_class import ItemClassifier

classifier = ItemClassifier()          # reads this folder
print(classifier.probabilities(Image.open("photo.jpg")))   # {"Boards": 0.01, "Power": 0.02, ...}
```

The robot's virtual environment (`.venv-detector`, see `src/robot/README.md`) has PyTorch and
torchvision. The model squeezes the whole picture to 224 by 224 pixels, so cut out the item first.

## Train it again

```bash
.venv-detector/Scripts/python src/training/train_five_class.py --data <dataset folder> --work <scratch folder>
```

`<dataset folder>` holds one folder per class (`Boards`, `Power`, `Tools`, `Devices`, `Cables`),
with photos anywhere below it. `<scratch folder>` keeps small copies of the photos and their
numbers, so a second run only reads new photos. The run writes this folder and
`results/five_class/`.
