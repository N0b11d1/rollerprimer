#!/bin/sh
# Builds dist/rollerprimer.whl. No version in the file name: OrcaSlicer names a plugin after its file.
set -e
cd "$(dirname "$0")"
uv build --wheel --out-dir dist/versioned
V=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' src/rollerprimer/version.py)
cp "dist/versioned/rollerprimer-$V-py3-none-any.whl" dist/rollerprimer.whl
echo "dist/rollerprimer.whl is version $V"
