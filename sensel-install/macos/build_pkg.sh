#!/bin/sh
# Build a universal (x86_64 + arm64) SenselLib installer package for macOS.
#
# Produces SenselLibMac<version>.pkg with the same payload layout and package
# identifier as Sensel's original installer (com.sensel.SenselLib, auth root,
# payload in /usr/local), but built reproducibly from this repository and
# licensed under the repository's MIT license — NOT Sensel's proprietary EULA.
#
# Usage: ./build_pkg.sh [version]     (default: 0.9.0)
# The package is written next to this script and is unsigned. To sign:
# pass --sign "Developer ID Installer: ..." to the productbuild invocation
# at the bottom.
set -e

SRC_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
WORK="$(mktemp -d /tmp/sensel-pkg.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

VERSION="${1:-0.9.0}"
IDENTIFIER="com.sensel.SenselLib"
PKGNAME="SenselLibMac${VERSION}.pkg"
OUT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "==> building universal libraries"
cmake -S "$SRC_DIR" -B "$WORK/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_SHARED_LIBS=ON \
  -DCMAKE_OSX_ARCHITECTURES="arm64;x86_64" \
  -DCMAKE_OSX_DEPLOYMENT_TARGET=10.12 > /dev/null
cmake --build "$WORK/build" --config Release -j "$(sysctl -n hw.ncpu)" > /dev/null

echo "==> assembling payload"
cmake --install "$WORK/build" --prefix "$WORK/payload/usr/local" > /dev/null

# The package mirrors the original Sensel installer layout — libraries and
# headers — plus the sensel-disable-serial-block command-line tool in bin/. The CMake package config (lib/cmake/) is useful for
# cmake --install into a development prefix but does not belong in the
# installer payload.
rm -rf "$WORK/payload/usr/local/lib/cmake"

if [ ! -f "$WORK/payload/usr/local/lib/libSensel.dylib" ]; then
    echo "error: payload assembly failed — libSensel.dylib missing" >&2
    exit 1
fi

echo "==> payload contents:"
find "$WORK/payload" -type f | sed "s|$WORK/payload||"

echo "==> building component package"
pkgbuild --root "$WORK/payload" \
         --identifier "$IDENTIFIER" \
         --version "$VERSION" \
         --install-location / \
         "$WORK/core.pkg"

echo "==> building product archive"
cat > "$WORK/distribution.xml" <<XEOF
<?xml version="1.0" encoding="UTF-8"?>
<installer-script minSpecVersion="1.0">
    <title>Sensel Library</title>
    <license file="LICENSE"/>
    <choices-outline>
        <line choice="choice1"/>
    </choices-outline>
    <choice id="choice1" title="SenselLib">
        <pkg-ref id="$IDENTIFIER"/>
    </choice>
    <pkg-ref id="$IDENTIFIER" version="$VERSION" auth="Root">#core.pkg</pkg-ref>
</installer-script>
XEOF
# The installer license pane wraps text itself, so the hard-wrapped
# repository LICENSE renders ragged. Unwrap paragraphs into flowing lines
# for the package only; the repository file keeps its canonical formatting.
# Copyright lines stay on their own lines.
python3 - "$SRC_DIR/LICENSE" "$WORK/LICENSE" <<'PYEOF'
import sys
NL = chr(10)
lines = open(sys.argv[1]).read().splitlines()
out, para = [], []
for line in lines:
    stripped = line.strip()
    if stripped == '':
        if para: out.append(' '.join(para)); para = []
        out.append('')
    elif stripped.startswith('Copyright'):
        if para: out.append(' '.join(para)); para = []
        out.append(stripped)
    else:
        para.append(stripped)
if para: out.append(' '.join(para))
open(sys.argv[2], 'w').write(NL.join(out).rstrip(NL) + NL)
PYEOF

productbuild --distribution "$WORK/distribution.xml" \
             --resources "$WORK" \
             --package-path "$WORK" \
             "$OUT_DIR/$PKGNAME"

echo "==> wrote $OUT_DIR/$PKGNAME"
