#!/usr/bin/env python3
"""Add or remove Backroom.app in the Dock (persistent-apps). The Dock plist is backed up before any change.

    python3 scripts/dock.py add|remove|status  [/path/to/Backroom.app]
Environment: BACKROOM_DOCK_PLIST overrides the Dock plist (tests).
"""
import os
import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

DOCK = Path(os.environ.get("BACKROOM_DOCK_PLIST") or Path.home() / "Library/Preferences/com.apple.dock.plist")


def url_for(app: Path) -> str:
    return "file://" + str(app).replace(" ", "%20").rstrip("/") + "/"


def has(d, url):
    return any(a.get("tile-data", {}).get("file-data", {}).get("_CFURLString") == url for a in d.get("persistent-apps", []))


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    app = Path(sys.argv[2] if len(sys.argv) > 2 else Path.home() / "Applications/Backroom.app")
    url = url_for(app)
    if not DOCK.exists():
        print("Dock plist not found")
        return 1
    d = plistlib.loads(DOCK.read_bytes())
    if action == "status":
        print("in Dock" if has(d, url) else "not in Dock")
        return 0
    if action == "add" and has(d, url):
        print("already in the Dock")
        return 0
    if action == "remove" and not has(d, url):
        print("not in the Dock")
        return 0
    backup = DOCK.with_name(f"com.apple.dock.plist.bak-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(DOCK, backup)
    apps = d.setdefault("persistent-apps", [])
    if action == "add":
        apps.append({"tile-data": {"file-data": {"_CFURLString": url, "_CFURLStringType": 15},
                                   "file-label": "Backroom", "file-type": 41}, "tile-type": "file-tile"})
    else:
        d["persistent-apps"] = [a for a in apps if a.get("tile-data", {}).get("file-data", {}).get("_CFURLString") != url]
    DOCK.write_bytes(plistlib.dumps(d))
    if "BACKROOM_DOCK_PLIST" not in os.environ:
        subprocess.run(["killall", "Dock"], check=False)
    print(f"{'added to' if action == 'add' else 'removed from'} the Dock (backup: {backup.name})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
