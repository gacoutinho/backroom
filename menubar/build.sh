#!/bin/sh
# Builds "Backroom.app" (the menu-bar app) into menubar/app/. Same signing rules as helper/build.sh.
# Needs macOS 13+ and the Xcode command line tools.
set -e
cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"
PORT=8810
[ -f "$ROOT/.install.conf" ] && PORT=$(sed -n 's/^PORT=//p' "$ROOT/.install.conf" | head -1)
APP="app/Backroom.app"
ID="${BACKROOM_SIGN_IDENTITY:-}"
if [ -z "$ID" ]; then
  ID=$(security find-identity -v -p codesigning 2>/dev/null | grep -E '"(Apple Development|Developer ID Application):' | head -1 | sed 's/^[^"]*"//; s/"$//')
fi
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS"
swiftc -O -parse-as-library -target "$(uname -m)-apple-macos13.0" -o "$APP/Contents/MacOS/Backroom" BackroomBar.swift
# app icon (generated once, committed as menubar/AppIcon.icns)
[ -f AppIcon.icns ] || ./make_icon.sh
mkdir -p "$APP/Contents/Resources" && cp AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"
cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>dev.backroom.menubar</string>
  <key>CFBundleName</key><string>Backroom</string>
  <key>CFBundleExecutable</key><string>Backroom</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>BackroomRoot</key><string>$ROOT</string>
  <key>BackroomPort</key><string>$PORT</string>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
</dict></plist>
PL
if [ -n "$ID" ]; then
  codesign --force -s "$ID" --identifier dev.backroom.menubar "$APP"
  echo "built $APP signed with: $ID"
else
  codesign --force -s - --identifier dev.backroom.menubar "$APP"
  echo "built $APP with an ad-hoc signature (fine for this app: it needs no permission)"
fi
