#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

python="${PYTHON:-.venv/bin/python}"
arch="$("$python" -c 'import platform; print(platform.machine())')"
if [[ "$(uname -s)" != Darwin || ( "$arch" != arm64 && "$arch" != x86_64 ) ]]; then
    echo 'Use a native arm64 or x86_64 Python environment on macOS.' >&2
    exit 1
fi

export MPLBACKEND=TkAgg
"$python" -m tools.bundle_fonts build/plot-index
"$python" -m PyInstaller --noconfirm --onedir --windowed --name RocketFlightSimulator \
    --target-architecture "$arch" --osx-bundle-identifier io.github.baimo0001.rocketflightsimulator \
    --hidden-import matplotlib.backends.backend_pdf --hidden-import matplotlib.backends.backend_svg \
    --hidden-import matplotlib.backends.backend_ps --hidden-import matplotlib.backends.backend_pgf \
    --add-data 'examples:examples' --add-data 'docs:docs' \
    --add-data 'README.md:.' --add-data 'LICENSE:.' --add-data 'CHANGELOG.md:.' --add-data 'THIRD_PARTY_NOTICES.md:.' \
    --add-data 'build/plot-index:rocket/assets/mpl' --add-data 'rocket/assets:rocket/assets' app.py

app='dist/RocketFlightSimulator.app'
version="$("$python" -c 'from rocket import __version__; print(__version__)')"
"$python" - "$app/Contents/Info.plist" "$version" <<'PY'
import pathlib
import plistlib
import sys

path = pathlib.Path(sys.argv[1])
with path.open('rb') as stream:
    info = plistlib.load(stream)
info['CFBundleName'] = info['CFBundleDisplayName'] = 'RocketFlightSimulator'
info['CFBundleShortVersionString'] = sys.argv[2]
info['CFBundleVersion'] = sys.argv[2]
with path.open('wb') as stream:
    plistlib.dump(info, stream)
PY
[[ "$(lipo -archs "$app/Contents/MacOS/RocketFlightSimulator")" == "$arch" ]]
xattr -cr "$app"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
mkdir -p release
ditto -c -k --sequesterRsrc --keepParent "$app" "release/RocketFlightSimulator-macOS-$arch-v$version.zip"
