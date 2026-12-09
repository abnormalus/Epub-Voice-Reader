"""Build the standalone app on the target operating system."""

import os
from pathlib import Path
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir",
        "--windowed", "--name", "Epub Reader",
        "--icon", str(root / "static/icons/reader-512.png"),
        "--copy-metadata", "cheroot",
        "--add-data", f"{root / 'templates'}{os.pathsep}templates",
        "--add-data", f"{root / 'static'}{os.pathsep}static",
    ]
    for package in ("kokoro_onnx", "espeakng_loader", "_soundfile_data", "onnxruntime"):
        command.extend(("--collect-all", package))
    if sys.platform == "darwin":
        command.extend(("--osx-bundle-identifier", "net.epubreader.app"))
    command.append(str(root / "reader_server.py"))
    subprocess.run(command, cwd=root, check=True)


if __name__ == "__main__":
    main()
