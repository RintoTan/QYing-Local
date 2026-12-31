#!/bin/bash
# 构建 macOS 启动器：launcher/macos/build.sh → app/QYingLocal.app（菜单栏 App）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
APP="$ROOT/app/QYingLocal.app"
SRC="$HERE/QYingLocal.swift"
CORE="$HERE/QyUpdateCore.swift"
ENTRY="$HERE/main.swift"
ICON_PNG="$ROOT/app/static/apple-touch-icon.png"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "== 编译 Swift（arm64 + x86_64，能编出来就做通用二进制）"
ARM="$TMP/QYingLocal-arm64"; X86="$TMP/QYingLocal-x86_64"
swiftc -O -swift-version 5 -target arm64-apple-macos12.0 -framework Cocoa -o "$ARM" "$CORE" "$SRC" "$ENTRY"
BIN="$ARM"
if swiftc -O -swift-version 5 -target x86_64-apple-macos12.0 -framework Cocoa -o "$X86" "$CORE" "$SRC" "$ENTRY" 2>/dev/null; then
  lipo -create "$ARM" "$X86" -output "$TMP/QYingLocal-universal"
  BIN="$TMP/QYingLocal-universal"
  echo "   universal ✓"
else
  echo "   x86_64 编译失败，仅 arm64"
fi

echo "== 组装 app bundle"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BIN" "$APP/Contents/MacOS/QYingLocal"
chmod +x "$APP/Contents/MacOS/QYingLocal"
cp "$HERE/Info.plist" "$APP/Contents/Info.plist"

ICON1024="$TMP/icon1024.png"
if swift "$HERE/makeicon.swift" "$ICON1024" >/dev/null 2>&1; then
  echo "== 生成图标 AppIcon.icns（矢量绘制 1024，Big Sur 圆角）"
  IS="$TMP/AppIcon.iconset"; mkdir -p "$IS"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$ICON1024" --out "$IS/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$ICON1024" --out "$IS/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$IS" -o "$APP/Contents/Resources/AppIcon.icns" || true
elif [ -f "$ICON_PNG" ]; then
  echo "== 矢量化失败，回退 apple-touch-icon.png"
  IS="$TMP/AppIcon.iconset"; mkdir -p "$IS"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$ICON_PNG" --out "$IS/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$ICON_PNG" --out "$IS/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$IS" -o "$APP/Contents/Resources/AppIcon.icns" || true
fi

echo "== 生成菜单栏图标 menubar.png / @2x / @3x（模板字形）"
if swift "$HERE/makemenubar.swift" "$TMP" >/dev/null 2>&1; then
  cp "$TMP"/menubar*.png "$APP/Contents/Resources/"
fi

echo "== ad-hoc 签名"
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
codesign --verify --verbose=2 "$APP" 2>&1 | tail -2 || true
echo "== 完成：$APP"
ls -la "$APP/Contents/MacOS" "$APP/Contents/Resources" | sed -n 1,12p
