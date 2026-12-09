#!/bin/sh
# Builds "Backroom Helper.app" (the Accessibility helper).
# macOS ties the Accessibility grant to the app's code signature. An ad-hoc signature changes on
# every build (you would have to grant it again each time); a stable signing identity does not.
# So we sign with BACKROOM_SIGN_IDENTITY, or the first "Apple Development"/"Developer ID" identity
# in the keychain, and fall back to ad-hoc only if none exists.
set -e
cd "$(dirname "$0")"
APP="app/Backroom Helper.app"
ID="${BACKROOM_SIGN_IDENTITY:-}"
if [ -z "$ID" ]; then
  ID=$(security find-identity -v -p codesigning 2>/dev/null | grep -E '"(Apple Development|Developer ID Application):' | head -1 | sed 's/^[^"]*"//; s/"$//')
fi
rm -rf "$APP"; mkdir -p "$APP/Contents/MacOS"
swiftc -O -o "$APP/Contents/MacOS/ax_helper" ax_helper.swift
cat > "$APP/Contents/Info.plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>ai.grokbot.backroom.helper</string>
  <key>CFBundleName</key><string>Backroom Helper</string>
  <key>CFBundleExecutable</key><string>ax_helper</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>2.0</string>
  <key>LSUIElement</key><true/>
  <key>LSBackgroundOnly</key><true/>
</dict></plist>
PL
if [ -n "$ID" ]; then
  codesign --force -s "$ID" --identifier ai.grokbot.backroom.helper "$APP"
  echo "built $APP signed with: $ID"
else
  codesign --force -s - --identifier ai.grokbot.backroom.helper "$APP"
  echo "built $APP with an ad-hoc signature (no signing identity found)."
  echo "  -> Accessibility must be granted to \"Backroom Helper\" again after every rebuild."
  echo "  -> To avoid that, create a free Apple Development certificate (Xcode > Settings > Accounts) or set BACKROOM_SIGN_IDENTITY."
fi
