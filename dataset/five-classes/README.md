# Five extra object classes: public image sources

Public, openly licensed images for five classes that the robot's sorting dashboard uses:
Boards, Power, Tools, Devices and Cables. The images are not committed. They sit in the
gitignored `data/five-classes/` folder on the machine that downloaded them. Each row of
[`manifest.csv`](manifest.csv) names one file under that folder, its source page, author,
license and credit line. Paths in the manifest are relative to `data/five-classes/`.
A second manifest, [`manifest-open-images-tools.csv`](manifest-open-images-tools.csv), lists 794
more Tools photos from Open Images in the same columns and with the same relative paths.

## Counts

Counts cover every row of both manifests (time of collection: 18 Dec 2026). `manifest.csv` has
286 Wikimedia Commons and Open Images rows and 5,057 E-Tadweer Image Dataset v1 rows. Each
E-Tadweer folder is mapped to one of the five classes as described below. The Open Images tool
manifest has 794 rows, all Tools.

<table>
  <thead>
    <tr><th>Class</th><th>Files in manifest</th><th>Sources</th><th>Licenses</th></tr>
  </thead>
  <tbody>
    <tr><td>Boards</td><td>1,226 (PCB 1,201 from E-Tadweer; 25 from Commons)</td><td>E-Tadweer, Wikimedia Commons</td><td>CC BY 4.0, CC0, CC BY, CC BY-SA, public domain</td></tr>
    <tr><td>Power</td><td>1,482 (Battery 1,452 from E-Tadweer; 30 from Commons)</td><td>E-Tadweer, Wikimedia Commons</td><td>CC BY 4.0, CC BY, CC BY-SA, CC0</td></tr>
    <tr><td>Tools</td><td>827 (33 in <code>manifest.csv</code>; 794 in the Open Images tool manifest)</td><td>Wikimedia Commons, Open Images</td><td>CC BY, CC BY-SA, CC0, public domain, CC BY 2.0</td></tr>
    <tr><td>Devices</td><td>2,359 (Mobile 1,123 and Mouse 1,098 from E-Tadweer; 138 from Commons and Open Images)</td><td>E-Tadweer, Wikimedia Commons, Open Images</td><td>CC BY 4.0, CC BY, CC BY-SA, CC0, public domain</td></tr>
    <tr><td>Cables</td><td>243 (Cable 183 from E-Tadweer; 60 from Commons)</td><td>E-Tadweer, Wikimedia Commons</td><td>CC BY 4.0, CC BY, CC BY-SA, CC0, public domain</td></tr>
  </tbody>
</table>

Total in both manifests: 6,137 files (5,343 in `manifest.csv`: 286 from Commons and Open Images,
5,057 from E-Tadweer; 794 in the Open Images tool manifest).

## Course minimums

The Midterm asks for 3 to 5 classes and at least 100 images per class (the minimum the group's
report uses). The Final asks for 150+ per class. Against these counts from both manifests:

<ul>
  <li>Tools (827) passes 100 and 150, but 794 of its files come from one source, Open Images, and
  it has no E-Tadweer images. In `manifest.csv` alone it has 33, short of both.</li>
  <li>Boards (1,226), Power (1,482), Devices (2,359) and Cables (243) pass 100 and 150.</li>
</ul>

These counts are file counts, not checked images. The E-Tadweer labels come from folder names
and have not been reviewed by hand (see the unverified items below).

## E-Tadweer Image Dataset v1 (in the manifest)

- Source: E-Tadweer Image Dataset v1, Mendeley Data, [doi page](https://data.mendeley.com/datasets/bndsgcspbx/1).
- License: CC BY 4.0. The dataset page states "CC BY 4.0" and links to the CC BY 4.0 license.
- Archive: `ETID.zip`, 2.14 GB, SHA-256 `518d1f20407f23ae4a09b7cd9da30877799e815907fc602c43ba25c214bc9b63`.
  The archive is kept outside the repository. It is not copied off the laptop that runs the robot.
- Extracted files: `data/five-classes/<Class>/ETID/<source folder>/`, with the source folder kept
  so the origin of each file is clear.
- Folder mapping: `Battery` to Power, `PCB` to Boards, `Mobile` and `Mouse` to Devices, `Cable` to Cables.
  `Keyboard` (684 images) and `Laptop` (528 images) are not mapped, not extracted and not in the manifest.
  The archive's `__MACOSX` folder, `.DS_Store` files and non-image files are skipped.
- Labels: image-level only (one class per image), no bounding boxes.
- Image counts per source folder in the archive, as extracted: Battery 1,452; PCB 1,201; Mobile 1,123;
  Mouse 1,098; Cable 183.
- Credit line: Aya Sayed et al., E-Tadweer Image Dataset v1, Mendeley Data, dataset bndsgcspbx, version 1, licensed CC BY 4.0.
- Unverified: whether "Battery" includes battery holders or power banks, whether "Cable" includes chargers,
  and whether any image holds mixed or unlabeled objects. The labels are the archive's folder names,
  not checked by hand. The training-sample notes ask for review of photos before use with YOLO.

## Kinds of photo in each class

[`kinds_top5.csv`](kinds_top5.csv) lists the five most common kinds of photo in each class,
with a count for each. It covers the 5,969 photos the five-class model trains on (the
`results/five_class/split.csv` set: Boards 1,224, Power 1,452, Tools 804, Devices 2,297,
Cables 192). Those counts differ from the manifest counts above: that set adds 794 Open Images
tool photos, and some manifest files are not in it. The Midterm report's Section 1.4 table is
built from this file.

- `exact = no`: an estimate. The share of that kind in 60 random photos from its E-Tadweer
  folder, times the folder size, rounded. With 60 photos a share can be off by about 12
  percentage points either way. The 300 sampled E-Tadweer photos were looked at by eye (374
  photos in all, with the Commons, Open Images and calculator photos checked).
- `exact = yes`: a count of Open Images labels (Tools and calculators). Tool photos can carry
  two or more labels, so their counts overlap.
- `basis` says which sample or label each count comes from.

## Rules followed

- Only CC BY, CC BY-SA, CC0 or public domain. CC BY-NC and CC BY-ND were excluded.
- Each file keeps its own author and license from its source page, not a summary. E-Tadweer files use
  the dataset-level license and credit.
- Wikimedia Commons files are matched to a search term. Labels come from that term and have not been checked by hand.
- Open Images rows in `manifest.csv` use only validation-split images with a verified positive label
  for the class.
- The Open Images tool manifest takes train, validation and test images of Open Images V5 (765, 9
  and 20 rows) that carry a human-verified positive label for Screwdriver, Drill, Wrench, Scissors,
  Hammer or Chisel, and only those licensed CC BY 2.0. The broad Tool label was not used. Some
  photos show the tool small in a wider scene; they were not reviewed one by one.

## Credit

Credit lines are in `manifest.csv` and `manifest-open-images-tools.csv`, column `credit`, one per
file. Use them when you cite the data.
