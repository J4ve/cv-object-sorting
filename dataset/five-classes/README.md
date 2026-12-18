# Five extra object classes: public image sources

Public, openly licensed images for five classes that the robot's sorting dashboard uses:
Boards, Power, Tools, Devices and Cables. The images are not committed. They sit in the
gitignored `data/five-classes/` folder on the machine that downloaded them. Each row of
[`manifest.csv`](manifest.csv) names one file under that folder, its source page, author,
license and credit line. Paths in the manifest are relative to `data/five-classes/`.

## Counts

Counts cover the Commons and Open Images files in this manifest (time of collection: 18 Dec 2026).
The E-Tadweer archive is a separate, larger source kept on another computer (see below).

<table>
  <thead>
    <tr><th>Class</th><th>Files in manifest</th><th>Sources</th><th>Licenses</th><th>E-Tadweer (not in manifest)</th></tr>
  </thead>
  <tbody>
    <tr><td>Boards</td><td>25</td><td>Wikimedia Commons</td><td>CC0, CC BY, CC BY-SA, public domain</td><td>PCB 1,201</td></tr>
    <tr><td>Power</td><td>30</td><td>Wikimedia Commons</td><td>CC BY, CC BY-SA, CC0</td><td>Battery 1,452</td></tr>
    <tr><td>Tools</td><td>33</td><td>Wikimedia Commons, Open Images</td><td>CC BY, CC BY-SA, CC0, public domain</td><td>none</td></tr>
    <tr><td>Devices</td><td>138</td><td>Wikimedia Commons, Open Images</td><td>CC BY, CC BY-SA, CC0, public domain</td><td>Mobile 1,123; Mouse 1,098</td></tr>
    <tr><td>Cables</td><td>60</td><td>Wikimedia Commons</td><td>CC BY, CC BY-SA, CC0, public domain</td><td>Cable 183</td></tr>
  </tbody>
</table>

## Course minimums

The Midterm asks for 3 to 5 classes and at least 100 images per class (the minimum the group's
report uses). The Final asks for 150+ per class. Against these:

<ul>
  <li>Tools (33) is short of 100 and of 150.</li>
  <li>Boards (25) is short of 100 from free sources. With E-Tadweer's PCB images (1,201) it passes, but those images are not in the manifest.</li>
  <li>Power (30) is short of 100 from free sources. With E-Tadweer's battery images it passes.</li>
  <li>Cables (60) is short of 100 from free sources. With E-Tadweer's cable images (183) it passes.</li>
  <li>Devices (138) passes 100 from free sources, but is short of 150 for the Final unless the E-Tadweer images are counted.</li>
</ul>

## E-Tadweer Image Dataset v1 (not in the manifest)

- Source: E-Tadweer Image Dataset v1, Mendeley Data, [doi page](https://data.mendeley.com/datasets/bndsgcspbx/1).
- License: CC BY 4.0, stated in the dataset's structured license field on that page.
- Size: about 2.14 GB archive. It is kept on a laptop, not in this repository, and not copied to the robot computer.
- Labels: image-level only (one class per image), no bounding boxes.
- Image counts per class as the captain reported them: Battery 1,452; PCB 1,201; Mobile 1,123; Mouse 1,098; Keyboard 684; Laptop 528; Cable 183.
- Credit line: E-Tadweer Image Dataset v1, Mendeley Data, dataset bndsgcspbx, version 1, licensed CC BY 4.0.
- Unverified: the archive's file list and whether "Battery" includes battery holders or power banks.

## Rules followed

- Only CC BY, CC BY-SA, CC0 or public domain. CC BY-NC and CC BY-ND were excluded.
- Each file keeps its own author and license from its source page, not a summary.
- Wikimedia Commons files are matched to a search term. Labels come from that term and have not been checked by hand.
- Open Images rows use only validation-split images with a verified positive label for the class.

## Credit

Credit lines are in `manifest.csv`, column `credit`, one per file. Use them when you cite the data.
