#!/usr/bin/env bash
# Builds dist/ClipperLocal-Setup.exe and dist/ItalyBox-Setup.exe: compiles the Windows app, stages the files, runs makensis.
# On GitHub Actions (windows-latest, see .github/workflows/release.yml) it runs with TARGET=x86_64-pc-windows-msvc.
# On Linux it cross-compiles (default target x86_64-pc-windows-gnu; needs mingw-w64).
# Needs: rust with that target, nsis (makensis), and installer/uv.exe (from https://github.com/astral-sh/uv/releases).
set -euo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1   # Git Bash on Windows: hand paths to makensis untouched
abs() { cygpath -m "$1" 2>/dev/null || echo "$1"; }
VERSION=$(grep -m1 '"version"' desktop/src-tauri/tauri.conf.json | sed 's/.*: "\(.*\)".*/\1/')
TARGET=${TARGET:-x86_64-pc-windows-gnu}
echo "==> Windows app $VERSION"
(cd desktop/src-tauri && cargo build --release --target $TARGET)
REL=desktop/src-tauri/target/$TARGET/release
[ -f installer/uv.exe ] || { echo "installer/uv.exe missing: download uv-x86_64-pc-windows-msvc.zip from https://github.com/astral-sh/uv/releases and put uv.exe in installer/"; exit 1; }

STAGE=dist/stage
rm -rf "$STAGE" && mkdir -p "$STAGE/tools" "$STAGE/installer"
# app code (what git tracks, minus things Windows doesn't use)
git ls-files -co --exclude-standard \
  | grep -v -E '^(\.github/|\.gitattributes|\.gitignore|tests/|setup\.sh|run\.sh|installer/(build_installer\.sh|clipperlocal\.nsi|uv\.exe)|italy-box/(proxy/|italybox\.nsi)|desktop/src-tauri/(icons|capabilities|Cargo\.|build\.rs|gen/))' \
  | while read -r f; do [ -f "$f" ] && mkdir -p "$STAGE/$(dirname "$f")" && cp "$f" "$STAGE/$f"; done
cp "$REL/clipperlocal.exe" "$STAGE/ClipperLocal.exe"
[ -f "$REL/WebView2Loader.dll" ] && cp "$REL/WebView2Loader.dll" "$STAGE/WebView2Loader.dll"  # only the gnu build needs it; msvc links it in
cp installer/uv.exe "$STAGE/tools/uv.exe"
cp desktop/src-tauri/icons/icon.ico "$STAGE/installer/icon.ico"
find "$STAGE" -name __pycache__ -prune -exec rm -rf {} +
echo "==> Installer"
makensis -V2 -DVERSION="$VERSION" -DSTAGE="$(abs "$PWD/$STAGE")" -NOCD installer/clipperlocal.nsi
mv ClipperLocal-Setup.exe dist/

echo "==> Italy box installer"
(cd italy-box/proxy && cargo build --release --target $TARGET)
IB=dist/italybox-stage
rm -rf "$IB" && mkdir -p "$IB"
cp italy-box/proxy/target/$TARGET/release/italybox-proxy.exe italy-box/setup-italy-box.ps1 italy-box/README.md "$IB/"
cp desktop/src-tauri/icons/icon.ico "$IB/icon.ico"
makensis -V2 -DSTAGE="$(abs "$PWD/$IB")" -NOCD italy-box/italybox.nsi
mv ItalyBox-Setup.exe dist/
ls -la dist/*.exe
