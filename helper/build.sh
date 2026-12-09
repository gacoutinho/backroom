#!/bin/sh
# Builds "Backroom Helper.app" (Accessibility helper). Run once; macOS ties the Accessibility
# permission to this build, so rebuilding means granting the permission again.
set -e
cd "$(dirname "$0")"
APP="app/Backroom Helper.app"
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS"
swiftc -O -o "$APP/Contents/MacOS/claude_ax" claude_ax.swift
cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>ai.grokbot.backroom.helper</string>
  <key>CFBundleName</key><string>Backroom Helper</string>
  <key>CFBundleExecutable</key><string>claude_ax</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSUIElement</key><true/>
  <key>LSBackgroundOnly</key><true/>
</dict></plist>
PL
codesign --force -s - --identifier ai.grokbot.backroom.helper "$APP"
echo "built $APP"
