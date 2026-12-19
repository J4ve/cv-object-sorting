"""Builds the setup zip of the robot loop: the laptop setup and only the repository files it installs,
with Install-HarveyRobot.cmd on top. The laptop it runs on needs the Internet, because the setup
downloads Python, PyTorch, torchvision, Ultralytics and YOLO26n there; for a laptop without it, see
build_portable.py.

Run it again after every code change, from the repository root, with Git:

    python tools/laptop-setup/build_setup.py --out <folder>

Like build_portable.py, it builds from a commit (HEAD unless --ref names another), never from
uncommitted files, and stops without a zip if the folder holds a file that must never be shared.
"""
import argparse
import hashlib
import importlib.util
import shutil
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("build_portable", HERE / "build_portable.py")
build_portable = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_portable)

TOP = "HarveyRobot-setup"
SETUP_FILES = ["Install-HarveyRobot.cmd", "get_python.ps1", "README.md"]
TOP_FILES = ["Install-HarveyRobot.cmd", "README.txt"]


def installed_files(source):
    """Every file the setup reads from the repository, relative to source: its own files and each file
    tools/robot-loop/install.py copies, as the install.py of the commit being built lists them."""
    spec = importlib.util.spec_from_file_location("install_being_built", source / "tools" / "robot-loop" / "install.py")
    install = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(install)
    files = {install.PINNED, *install.LOOP_FILES, "tools/robot-loop/install.py", install.CODE_VERSION_FILE.as_posix()}
    files.update(path.relative_to(source).as_posix() for path in (source / "src" / "robot").glob("*.py"))
    files.update(f"tools/laptop-setup/{name}" for name in SETUP_FILES)
    return sorted(files)


def stage(source, folder):
    for rel in installed_files(source):
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / rel, target)
    for name in TOP_FILES:
        shutil.copy2(source / "tools" / "laptop-setup" / "setup" / name, folder / name)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True, help="folder to write the zip and its .sha256 file into")
    parser.add_argument("--ref", default="HEAD", help="the commit to build from")
    args = parser.parse_args(argv)

    work = Path(tempfile.mkdtemp(prefix="hr-setup-zip-"))
    try:
        source, commit = build_portable.export(args.ref, work)
        folder = work / TOP
        stage(source, folder)
        problems = build_portable.forbidden(folder, build_portable.camera_frames(), [work, Path.home()])
        if problems:
            print("PROBLEM: These files must not be shared, so no zip was made:")
            for rel, why in problems:
                print(f"  {rel}: {why}")
            return 1
        args.out.mkdir(parents=True, exist_ok=True)
        target = args.out.resolve() / f"{TOP}-{commit}.zip"
        files = build_portable.write_zip(folder, target, TOP)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        target.with_name(target.name + ".sha256").write_text(f"{digest}  {target.name}\n", encoding="utf-8")
        print(f"Made {target.name}: {target.stat().st_size / 1e6:.0f} MB zipped, {len(files)} files, "
              f"SHA-256 {digest}")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
