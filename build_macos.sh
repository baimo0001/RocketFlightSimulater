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
"$python" -m PyInstaller --noconfirm --onedir --windowed --name NebulaRocket \
    --target-architecture "$arch" --osx-bundle-identifier io.github.baimo0001.rocketflightsimulater \
    --hidden-import matplotlib.backends.backend_pdf --hidden-import matplotlib.backends.backend_svg \
    --hidden-import matplotlib.backends.backend_ps --hidden-import matplotlib.backends.backend_pgf \
    --add-data 'examples:examples' --add-data 'docs:docs' \
    --add-data 'rocket/assets:rocket/assets' app.py

app='dist/NebulaRocket.app'
[[ "$(lipo -archs "$app/Contents/MacOS/NebulaRocket")" == "$arch" ]]
codesign --verify --deep --strict "$app"
version="$("$python" -c 'from rocket import __version__; print(__version__)')"
mkdir -p release
ditto -c -k --sequesterRsrc --keepParent "$app" "release/NebulaRocket-macOS-$arch-v$version.zip"
