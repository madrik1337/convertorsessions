#!/usr/bin/env bash
# Build SessionConverter.app (a non-sandboxed macOS SwiftUI app).
set -euo pipefail
cd "$(dirname "$0")"

APP="SessionConverter.app"
BIN_NAME="SessionConverter"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>SessionConverter</string>
    <key>CFBundleDisplayName</key><string>Session → iOS Simulator</string>
    <key>CFBundleIdentifier</key><string>net.icefall.sessionconverter</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>CFBundleShortVersionString</key><string>1.0</string>
    <key>CFBundleExecutable</key><string>${BIN_NAME}</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>LSMinimumSystemVersion</key><string>13.0</string>
    <key>NSPrincipalClass</key><string>NSApplication</string>
    <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST

echo "[*] compiling…"
swiftc -O \
    -o "$APP/Contents/MacOS/${BIN_NAME}" \
    Sources/*.swift \
    -framework SwiftUI -framework AppKit

# Ad-hoc sign so it runs; no App Sandbox (needs to spawn xcrun/python).
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true

echo "[+] built $(pwd)/$APP"
echo "    run:  open $APP        (GUI)"
echo "    or:   ./$APP/Contents/MacOS/${BIN_NAME} --cli /path/to/account.session   (headless)"
