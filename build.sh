#!/bin/sh
# Builds dist/rollerprimer.whl. No version in the file name: OrcaSlicer names a plugin after its file.
set -e
cd "$(dirname "$0")"
# Real dates in the package. With uv's fixed date Python takes a compiled copy of the old version for the new one if the size is the same.
SOURCE_DATE_EPOCH=$(date +%s); export SOURCE_DATE_EPOCH
uv build --wheel --out-dir dist/versioned
V=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' src/rollerprimer/version.py)
cp "dist/versioned/rollerprimer-$V-py3-none-any.whl" dist/rollerprimer.whl
echo "dist/rollerprimer.whl is version $V"
