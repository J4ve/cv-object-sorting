# Five-class item model (robot sorting)

This model names the item in the robot's scooper as one of five classes: Boards, Power, Tools,
Devices and Cables. The sort-by-class mission (`src/robot/sort_mission.py`) uses it to choose which
station sign to drive to. It is separate from the waste classifier in `models/` (the Midterm
model), and it is used only by the robot loop.

<table>
  <tr><th>File</th><th>What it holds</th></tr>
  <tr><td><code>five_class_efficientnet_b0.pt</code></td><td>The whole model's weights (a PyTorch state dict, about 16 MB)</td></tr>
  <tr><td><code>five_class.json</code></td><td>The class order, input size, backbone, chosen weight decay, the weights file's SHA-256 and the PyTorch version that wrote it</td></tr>
</table>

## Data

The photos are not committed. Two lists credit them, one row per file, with its source page,
author, license and credit line:

<table>
  <tr><th>List</th><th>What it covers</th></tr>
  <tr><td><code>dataset/five-classes/manifest.csv</code></td><td>The five-class dataset: E-Tadweer Image Dataset v1 (CC BY 4.0), Wikimedia Commons and Open Images photos</td></tr>
  <tr><td><code>dataset/five-classes/manifest-open-images-tools.csv</code></td><td>794 Tools photos added for this model, since the dataset had only a few dozen: Open Images V5 photos with a human-verified label Screwdriver, Drill, Wrench, Scissors, Hammer or Chisel, all CC BY 2.0. They sit under <code>Tools/OpenImages/</code></td></tr>
</table>

The broader Open Images label "Tool" was not used: it also covers snowplows, forks, spoons,
cameras and flashlights. The six narrow labels still include some photos where the tool is
small in a wider scene; they were not removed by hand.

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
    <tr><td>Boards</td><td>856</td><td>184</td><td>184</td><td>178 of 184</td><td>96.7%</td></tr>
    <tr><td>Power</td><td>1,016</td><td>218</td><td>218</td><td>212 of 218</td><td>97.2%</td></tr>
    <tr><td>Tools</td><td>562</td><td>121</td><td>121</td><td>118 of 121</td><td>97.5%</td></tr>
    <tr><td>Devices</td><td>1,607</td><td>345</td><td>345</td><td>341 of 345</td><td>98.8%</td></tr>
    <tr><td>Cables</td><td>134</td><td>29</td><td>29</td><td>26 of 29</td><td>89.7%</td></tr>
  </tbody>
</table>

Test accuracy is 97.5% over 897 photos (875 named right); the mean of the five per-class
accuracies is 96.0%. Of the 121 Tools test photos, 118 are Open Images photos and 3 come from the
dataset's own list, so the Tools score mostly measures photos like the ones it learned from.
Cables has the fewest photos (134 to train on, 29 to test).

Rows are the true class, columns the class the model named:

<table>
  <thead><tr><th>True class</th><th>Named Boards</th><th>Named Power</th><th>Named Tools</th><th>Named Devices</th><th>Named Cables</th></tr></thead>
  <tbody>
    <tr><td>Boards</td><td>178</td><td>4</td><td>1</td><td>0</td><td>1</td></tr>
    <tr><td>Power</td><td>1</td><td>212</td><td>0</td><td>5</td><td>0</td></tr>
    <tr><td>Tools</td><td>0</td><td>0</td><td>118</td><td>1</td><td>2</td></tr>
    <tr><td>Devices</td><td>0</td><td>1</td><td>1</td><td>341</td><td>2</td></tr>
    <tr><td>Cables</td><td>0</td><td>0</td><td>0</td><td>3</td><td>26</td></tr>
  </tbody>
</table>

Run the way the robot loop runs it (`ItemClassifier` on each original file, not the smaller copies
training read), the saved model named 878 of the 897 test photos right; 5 photos got a different
answer than in training.

Time, on a laptop with an AMD Ryzen 5 PRO 5650U (processor only, 6 threads): the first run read
12,374 pictures (each training photo and its two changed copies) in 490 s, 560 s in all. Later
runs read only new photos; the run that made this model read 1,918 in 91 s, 177 s in all. The
saved model named one test photo in a median of 62 ms, 117 ms for 95% of them, and 262 ms at
the slowest.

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
