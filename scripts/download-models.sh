#!/bin/sh
# Download the tested Kokoro assets into the selected directory or this checkout.
set -eu

project_dir=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
model_dir="${1:-$project_dir/models}"
release=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1
mkdir -p "$model_dir"

if command -v sha256sum >/dev/null 2>&1; then
    checksum() { sha256sum "$1"; }
elif command -v shasum >/dev/null 2>&1; then
    checksum() { shasum -a 256 "$1"; }
else
    echo "Install sha256sum or shasum to verify the Kokoro downloads." >&2
    exit 1
fi

temporary=''
trap 'if [ -n "$temporary" ]; then rm -f "$temporary"; fi' EXIT
trap 'exit 1' HUP INT TERM

matches_checksum() {
    [ -f "$1" ] && actual=$(checksum "$1") && [ "${actual%% *}" = "$2" ]
}

download() {
    filename=$1
    expected=$2
    destination="$model_dir/$filename"
    if matches_checksum "$destination" "$expected"; then
        echo "Verified $filename"
        return
    fi
    temporary=$(mktemp "$model_dir/.download.XXXXXX")
    curl --fail --location --retry 2 --output "$temporary" "$release/$filename"
    if ! matches_checksum "$temporary" "$expected"; then
        echo "SHA-256 mismatch for $filename. Existing files were left in place." >&2
        return 1
    fi
    mv -f "$temporary" "$destination"
    temporary=''
    echo "Downloaded and verified $filename"
}

download kokoro-v1.0.onnx beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a
download voices-v1.0.bin bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d
