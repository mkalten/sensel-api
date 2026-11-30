#!/bin/sh
# Build a .deb package of libsensel for Debian/Ubuntu systems.
# UNTESTED TEMPLATE — build and verify on a Linux machine before distribution
# (requires cmake, a C compiler, git and dpkg-deb >= 1.19).
#
# The package is built from a git archive of HEAD: uncommitted changes are
# not included. It is always built for the architecture of the build machine.
#
# Usage on Linux: ./build_deb.sh [version]     e.g. ./build_deb.sh 0.9.0
# Output (next to this script): sensel-lib_<version>_<arch>.deb
set -e
umask 022

SRC_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
OUT_DIR="$(cd "$(dirname "$0")" && pwd)"
VERSION="${1:-0.9.0}"

if ! command -v dpkg-deb > /dev/null 2>&1; then
    echo "error: dpkg-deb not found (this script must run on a Debian-based system)" >&2
    exit 1
fi
ARCH="$(dpkg --print-architecture)"
DEB="sensel-lib_${VERSION}_${ARCH}.deb"

WORK="$(mktemp -d /tmp/sensel-deb.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

echo "==> archiving source from HEAD"
git -C "$SRC_DIR" archive --format=tar --prefix=src/ HEAD | tar -x -C "$WORK"

echo "==> building"
# Tests and examples are not part of the package. The library directory is
# pinned so the payload layout does not depend on the distribution.
cmake -S "$WORK/src" -B "$WORK/build" \
      -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX=/usr/local \
      -DCMAKE_INSTALL_LIBDIR=lib \
      -DBUILD_SHARED_LIBS=ON \
      -DBUILD_TESTING=OFF \
      -DSENSEL_ENABLE_PRESSURE=ON
cmake --build "$WORK/build" -j"$(nproc)"

echo "==> assembling payload"
DESTDIR="$WORK/pkg" cmake --install "$WORK/build"
# the package mirrors the library+header layout plus the serial-block tool; the CMake package config
# stays available via cmake --install into a development prefix
rm -rf "$WORK/pkg/usr/local/lib/cmake"

# the MIT license requires the notice to accompany binary copies
mkdir -p "$WORK/pkg/usr/share/doc/sensel-lib"
cp "$WORK/src/LICENSE" "$WORK/pkg/usr/share/doc/sensel-lib/copyright"

mkdir -p "$WORK/pkg/DEBIAN"
cat > "$WORK/pkg/DEBIAN/control" <<XEOF
Package: sensel-lib
Version: $VERSION
Architecture: $ARCH
Section: libs
Priority: optional
Depends: libc6
Maintainer: sensel-api maintainers
Description: Sensel Morph device API library
 Cross-platform library for communicating with Sensel Morph devices,
 including the open force-frame decompressor. Community-maintained update
 of Sensel's original sensel-api. MIT licensed.
XEOF

# refresh the linker cache when the libraries are installed or removed
echo "activate-noawait ldconfig" > "$WORK/pkg/DEBIAN/triggers"

echo "==> building package"
# --root-owner-group: files are owned by root in the package, not by the
# user who happened to build it
dpkg-deb --root-owner-group --build "$WORK/pkg" "$OUT_DIR/$DEB"
echo "==> wrote $OUT_DIR/$DEB"
