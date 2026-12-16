"""Installs the camera guess tool into a folder of its own, ready to run with no Internet.

Copies the tool, the classifier code and the trained model into `--dest` in the same layout as
this repository, creates a Python environment there with TensorFlow, Pillow and OpenCV at the
versions pinned in requirements.txt, and checks that the model loads. Run it while online, or
pass `--find-links` with a folder of already downloaded wheels to install with no Internet.

Run with Python 3.12: python tools/camera-guess/install.py --dest C:\\HarveyRobotCameraGuess
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FILES = [
    "requirements.txt",
    "src/vision/classifier.py",
    "models/waste_classifier.keras",
    "models/class_names.json",
    "models/class_thresholds.json",
    "tools/camera-guess/camera_guess.py",
    "tools/camera-guess/item_finder.py",
    "tools/camera-guess/HarveyRobotCameraGuess.cmd",
    "tools/camera-guess/README.md",
]
# With Windows long paths off, a file path must stay under 260 characters. The longest file in
# the tensorflow 2.21.0 wheel is 163 characters below site-packages, and the environment adds
# "\.venv\Lib\site-packages\" (25), so the folder itself may be at most 260 - 1 - 163 - 25 = 71.
MAX_DEST_CHARS = 71


def run(cmd: list) -> None:
    print("  >", " ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dest", type=Path, required=True, help="folder to install into")
    parser.add_argument("--launcher", type=Path, help="also write a one-line .cmd here that starts the tool")
    parser.add_argument("--find-links", type=Path, help="install from these downloaded wheels only")
    args = parser.parse_args(argv)

    dest = args.dest.resolve()
    if sys.platform == "win32" and len(str(dest)) > MAX_DEST_CHARS:
        print(f"STOPPED: {dest} is {len(str(dest))} characters; pick a folder of at most "
              f"{MAX_DEST_CHARS}, or TensorFlow's files will not fit Windows' path limit.")
        return 2

    print(f"Copying the tool and model into {dest}")
    for rel in FILES:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, target)

    py = dest / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    if not py.exists():
        print("Creating the Python environment")
        run([sys.executable, "-m", "venv", dest / ".venv"])
    print("Installing TensorFlow, Pillow and OpenCV")
    pip = [py, "-m", "pip", "install", "--disable-pip-version-check", "-c", dest / "requirements.txt"]
    if args.find_links:
        pip += ["--no-index", "--find-links", args.find_links.resolve()]
    run(pip + ["tensorflow", "pillow", "opencv-python-headless"])

    print("Checking that the model loads")
    check = ("import cv2; from src.vision.classifier import WasteClassifier; "
             "print('Model loads:', WasteClassifier().class_names, 'OpenCV', cv2.__version__)")
    subprocess.run([str(py), "-c", check], cwd=dest, check=True,
                   env={**os.environ, "TF_CPP_MIN_LOG_LEVEL": "2"})

    if args.launcher:
        inner = dest / "tools" / "camera-guess" / "HarveyRobotCameraGuess.cmd"
        args.launcher.write_text(f'@call "{inner}" %*\r\n', encoding="ascii")
        print(f"Wrote the launcher {args.launcher}")
    print("Done. The tool now runs with no Internet.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
