#!/bin/sh
# Build a local Finder-launchable batch exporter against the project's Python environment.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
runtime="$HOME/Library/Application Support/EPUB Audiobook Exporter/venv"
python="$runtime/bin/python"
app="$root/dist/EPUB Audiobook Exporter.app"

if [ "$(uname -sm)" != "Darwin arm64" ]; then
    printf '%s\n' 'Build this app on an Apple Silicon Mac.' >&2
    exit 1
fi
if [ ! -x "$python" ]; then
    if ! command -v python3.12 >/dev/null 2>&1; then
        printf '%s\n' 'Install native Python 3.12 first. See docs/mac-batch.md.' >&2
        exit 1
    fi
    python3.12 -m venv "$runtime"
fi
"$python" -m pip install --disable-pip-version-check -r "$root/requirements-batch-mac.txt"

mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources" "$root/build/mac-batch"
xcrun swiftc -swift-version 5 -parse-as-library -O -target arm64-apple-macos13.0 \
    -module-cache-path "$root/build/mac-batch" \
    "$root/packaging/mac-batch/BatchApp.swift" -o "$app/Contents/MacOS/Exporter"
cp "$root/audiobook_batch.py" "$root/kokoro_test.py" "$app/Contents/Resources/"
"$python" - "$app/Contents/Info.plist" "$python" <<'PY'
import plistlib
import sys
from pathlib import Path

plist = {
    "CFBundleIdentifier": "net.epubreader.batch",
    "CFBundleName": "EPUB Audiobook Exporter",
    "CFBundleExecutable": "Exporter",
    "CFBundlePackageType": "APPL",
    "CFBundleVersion": "1",
    "CFBundleShortVersionString": "0.1.0",
    "LSMinimumSystemVersion": "13.0",
    "NSHighResolutionCapable": True,
    "BatchPythonPath": sys.argv[2],
}
Path(sys.argv[1]).write_bytes(plistlib.dumps(plist))
PY
codesign --force --sign - "$app"
printf '%s\n' "$app"
