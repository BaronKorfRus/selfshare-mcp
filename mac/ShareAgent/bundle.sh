#!/bin/sh
set -eu
cd "$(dirname "$0")"
swift build -c release
bin=$(swift build -c release --show-bin-path)
app=.build/ShareAgent.app
mkdir -p "$app/Contents/MacOS"
mkdir -p "$app/Contents/Resources"
cp ../../.agents/skills/share-publish/scripts/video_notes.mjs ../../.agents/skills/share-publish/scripts/video_prompt.txt "$app/Contents/Resources/"
cp "$bin/ShareAgent" "$app/Contents/MacOS/"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>ShareAgent</string>
<key>CFBundleName</key><string>ShareAgent</string>
<key>CFBundleIdentifier</key><string>org.selfshare.ShareAgent</string>
<key>CFBundleVersion</key><string>1</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>LSUIElement</key><true/>
</dict></plist>
PLIST
plutil -lint "$app/Contents/Info.plist"
codesign --force --sign "${SIGN_IDENTITY:--}" "$app"
codesign --verify --strict "$app"
