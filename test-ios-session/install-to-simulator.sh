#!/usr/bin/env bash
# Install a SIMULATOR build of Telegram into a booted iOS Simulator and load a
# converted telegram-data into its app-group container. VERIFIED WORKING.
#
# Prereq: a SIMULATOR .app of Telegram (built from source, debug_sim_arm64 —
# see simulator-build.md). A device .ipa will NOT run on the Simulator.
#
# Usage:
#   ./install-to-simulator.sh <Telegram.app> <telegram-data dir> [<bundle id>]
#
# Example:
#   ./install-to-simulator.sh ~/tg-ios-sim/sim-app/Payload/Telegram.app \
#       ./telegram-data-example org.edf590f23f2b.Telegram
set -euo pipefail

APP="${1:?path to the simulator Telegram.app}"
DATA="${2:?path to the telegram-data folder to load}"
BUNDLE_ID="${3:-$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$APP/Info.plist")}"
GROUP_ID="group.${BUNDLE_ID}"

echo "[*] app       : $APP"
echo "[*] bundle id : $BUNDLE_ID"
echo "[*] data      : $DATA"

# 1) Verify it is a simulator build (platform 7), not a device build.
BIN="$APP/$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$APP/Info.plist")"
if ! otool -l "$BIN" | grep -A3 LC_BUILD_VERSION | grep -q "platform 7"; then
  echo "[!] NOT a simulator build (need platform 7). A device .ipa can't run on the Simulator." >&2
  exit 1
fi
echo "[+] simulator binary (platform 7) — good"

# 2) Boot a simulator if needed.
if ! xcrun simctl list devices booted | grep -q Booted; then
  DEV=$(xcrun simctl list devices available | grep -m1 -oE '\([0-9A-F-]{36}\)' | tr -d '()')
  xcrun simctl boot "$DEV" || true
fi
UDID=$(xcrun simctl list devices booted | grep -oE '[0-9A-F-]{36}' | head -1)
open -a Simulator; sleep 3
echo "[*] device: $UDID"

# 3) Clean (re)install so no previous account state lingers.
xcrun simctl terminate "$UDID" "$BUNDLE_ID" 2>/dev/null || true
xcrun simctl uninstall "$UDID" "$BUNDLE_ID" 2>/dev/null || true
xcrun simctl install "$UDID" "$APP"
xcrun simctl privacy "$UDID" grant contacts "$BUNDLE_ID" 2>/dev/null || true

# 4) Launch once so the app-group container is created, then quit.
xcrun simctl launch "$UDID" "$BUNDLE_ID" >/dev/null
sleep 6
xcrun simctl terminate "$UDID" "$BUNDLE_ID" 2>/dev/null || true
sleep 1

# 5) Find the app-group container (the reliable way: list 'groups').
CONTAINER=$(xcrun simctl get_app_container "$UDID" "$BUNDLE_ID" groups \
            | grep -oE '/Users/[^ ]+AppGroup/[A-F0-9-]+' | head -1)
echo "[*] app-group container: $CONTAINER"

# 6) Swap in the converted session.
rm -rf "$CONTAINER/telegram-data"
cp -R "$DATA" "$CONTAINER/telegram-data"

# 7) Relaunch.
xcrun simctl launch "$UDID" "$BUNDLE_ID" >/dev/null
echo "[+] done — check the Simulator. Telegram should open logged in."
echo "    (screenshot: xcrun simctl io $UDID screenshot out.png)"
