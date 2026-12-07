#!/bin/bash
# Build the signed macOS file recognizer without rebuilding the cockpit app.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
source_file="$root/asurada-core/scripts/macos_speech_capture.swift"
output="$root/output/esp32-display/apple-speech"
app="$output/Asurada Head Speech.app"
mkdir -p "$output/module-cache"
if [[ -x "$app/Contents/MacOS/AsuradaHeadSpeech" &&
      "$app/Contents/MacOS/AsuradaHeadSpeech" -nt "$source_file" &&
      "$app/Contents/Info.plist" -nt "$0" ]] && codesign --verify --strict "$app"; then
  exit 0
fi
stage="$(mktemp -d "$output/build.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
candidate="$stage/Asurada Head Speech.app"
mkdir -p "$candidate/Contents/MacOS"
cat > "$candidate/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleExecutable</key><string>AsuradaHeadSpeech</string>
  <key>CFBundleIdentifier</key><string>com.asurada.headspeech</string>
  <key>CFBundleName</key><string>Asurada Head Speech</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSUIElement</key><true/>
  <key>NSSpeechRecognitionUsageDescription</key><string>使用 Apple 语音识别转写来自 ESP 机械头的语音，以便阿斯拉达回答。</string>
</dict></plist>
PLIST
swiftc -O -module-cache-path "$output/module-cache" "$source_file" -o "$candidate/Contents/MacOS/AsuradaHeadSpeech"
codesign --force --sign - --identifier com.asurada.headspeech "$candidate"
codesign --verify --strict "$candidate"
if [[ -d "$app" ]]; then mv "$app" "$stage/previous.app"; fi
if ! mv "$candidate" "$app"; then
  if [[ -d "$stage/previous.app" ]]; then mv "$stage/previous.app" "$app"; fi
  exit 1
fi
