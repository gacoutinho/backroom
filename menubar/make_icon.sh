#!/bin/sh
# Builds menubar/AppIcon.icns: the 8-bit pixel-art face (hair + beard) on a dark rounded square. Stdlib python + iconutil.
set -e
cd "$(dirname "$0")"
python3 pixel_face.py --icon >/dev/null
iconutil -c icns AppIcon.iconset -o AppIcon.icns
rm -rf AppIcon.iconset
echo "wrote $(pwd)/AppIcon.icns"
