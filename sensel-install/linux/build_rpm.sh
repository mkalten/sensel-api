#!/bin/sh
# Build RPM packages of libsensel for Fedora/RHEL/openSUSE systems.
# UNTESTED TEMPLATE — build and verify on an RPM-based Linux machine
# before distribution (requires rpm-build: dnf install rpm-build).
#
# Two-stage build as is conventional for RPM: first a source RPM (.src.rpm)
# containing the pristine source tarball and the spec file, then the
# platform-specific binary RPM rebuilt from that source RPM — so the binary
# package is provably reproducible from the published source package.
#
# The source tarball is a git archive of HEAD: uncommitted changes are not
# included.
#
# Usage on Linux: ./build_rpm.sh [version]     e.g. ./build_rpm.sh 0.9.0
# Output (next to this script; <dist> is the distribution tag, e.g. fc41):
#   sensel-lib-<version>-1.<dist>.src.rpm        source RPM
#   sensel-lib-<version>-1.<dist>.<arch>.rpm     binary RPM
set -e

SRC_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
OUT_DIR="$(cd "$(dirname "$0")" && pwd)"
VERSION="${1:-0.9.0}"

if ! command -v rpmbuild > /dev/null 2>&1; then
    echo "error: rpmbuild not found (install the rpm-build package)" >&2
    exit 1
fi

WORK="$(mktemp -d /tmp/sensel-rpm.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

for dir in BUILD BUILDROOT RPMS SOURCES SPECS SRPMS; do
    mkdir -p "$WORK/$dir"
done

echo "==> archiving source from HEAD"
git -C "$SRC_DIR" archive --format=tar.gz --prefix="sensel-${VERSION}/" \
    -o "$WORK/SOURCES/sensel-${VERSION}.tar.gz" HEAD

CHANGELOG_DATE="$(LC_ALL=C date '+%a %b %d %Y')"

echo "==> writing spec file"
cat > "$WORK/SPECS/sensel-lib.spec" <<XEOF
Name:           sensel-lib
Version:        ${VERSION}
Release:        1%{?dist}
Summary:        Sensel Morph device API library
License:        MIT
URL:            https://github.com/sensel/sensel-api
Source0:        sensel-%{version}.tar.gz

BuildRequires:  cmake >= 3.16
BuildRequires:  gcc
BuildRequires:  make

%description
Cross-platform library for communicating with Sensel Morph devices,
including the open force-frame decompressor. Community-maintained update
of Sensel's original sensel-api. MIT licensed.

%prep
%setup -q -n sensel-%{version}

%build
# The library directory is pinned to lib: GNUInstallDirs would otherwise
# pick lib64 on 64-bit RPM distributions. The distribution's compiler flags
# are passed through so the debuginfo packages can be generated. Tests and
# examples are not part of the package.
cmake -S . -B build \
      -DCMAKE_BUILD_TYPE=Release \
      -DCMAKE_INSTALL_PREFIX=/usr/local \
      -DCMAKE_INSTALL_LIBDIR=lib \
      -DCMAKE_C_FLAGS="%{optflags}" \
      -DBUILD_SHARED_LIBS=ON \
      -DBUILD_TESTING=OFF \
      -DSENSEL_ENABLE_PRESSURE=ON
cmake --build build %{?_smp_mflags}

%install
DESTDIR=%{buildroot} cmake --install build
# the package mirrors the library+header layout plus the serial-block tool; the CMake package config
# stays available via cmake --install into a development prefix
rm -rf %{buildroot}/usr/local/lib/cmake
# /usr/local/lib is not in the default linker search path on every RPM
# distribution; register it so the libraries are found at runtime
mkdir -p %{buildroot}%{_sysconfdir}/ld.so.conf.d
echo /usr/local/lib > %{buildroot}%{_sysconfdir}/ld.so.conf.d/sensel-lib.conf

# refresh the linker cache for the new libraries and search path entry
%post -p /sbin/ldconfig
%postun -p /sbin/ldconfig

%files
%license LICENSE
%{_sysconfdir}/ld.so.conf.d/sensel-lib.conf
/usr/local/bin/sensel-disable-serial-block
/usr/local/lib/libsensel.so
/usr/local/lib/libsenseldecompress.so
/usr/local/include/sensel.h
/usr/local/include/sensel_types.h
/usr/local/include/sensel_device.h
/usr/local/include/sensel_protocol.h
/usr/local/include/sensel_decompress.h

%changelog
* ${CHANGELOG_DATE} The Sensel community - ${VERSION}-1
- community-maintained update of sensel-api
XEOF

echo "==> building source RPM"
rpmbuild -bs --define "_topdir $WORK" "$WORK/SPECS/sensel-lib.spec"

SRPM="$(find "$WORK/SRPMS" -name '*.src.rpm' | head -1)"
if [ -z "$SRPM" ]; then
    echo "error: source RPM not produced" >&2
    exit 1
fi

echo "==> rebuilding binary RPM from the source RPM"
rpmbuild --rebuild --define "_topdir $WORK" "$SRPM"

cp "$SRPM" "$OUT_DIR/"
# debuginfo/debugsource packages are a by-product, not a deliverable
find "$WORK/RPMS" -name '*.rpm' ! -name '*-debuginfo-*' ! -name '*-debugsource-*' \
    -exec cp {} "$OUT_DIR/" \;
echo "==> wrote:"
ls "$OUT_DIR"/*.rpm 2>/dev/null | sed 's/^/    /'
