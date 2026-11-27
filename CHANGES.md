# Changes relative to upstream sensel/sensel-api

This document lists all changes in this repository compared to the original
[Sensel API](https://github.com/sensel/sensel-api). The public API and ABI of
the library are unchanged — all modifications are internal improvements or
purely additive. Existing applications can use the new libraries as drop-in
replacements.

## Unreleased

### Build system

- Added a canonical cross-platform CMake build (`CMakeLists.txt`,
  `sensel-lib/CMakeLists.txt`, `cmake/SenselConfig.cmake.in`):
  - Builds shared or static libraries via the standard `BUILD_SHARED_LIBS`
    option (static by default, matching CMake conventions).
  - Selects the correct serial backend per platform (`sensel_serial_win.c`
    on Windows, the POSIX backend on macOS/Linux). Previously no CMake build
    existed at all, and the Windows backend could only be built through the
    legacy Visual Studio project.
  - Reproduces the original library artifacts exactly: `libSensel.dylib`
    with install name `/usr/local/lib/libSensel.dylib` and
    compatibility/current version 1.0.0 on macOS, `libsensel.so` with plain
    unversioned soname on Linux, `LibSensel.dll` on Windows.
  - macOS universal binaries (x86_64 + arm64) build from a single configure
    with `-DCMAKE_OSX_ARCHITECTURES="arm64;x86_64"
    -DCMAKE_OSX_DEPLOYMENT_TARGET=10.12`; the linker automatically records
    macOS 10.12 for the x86_64 slice and macOS 11.0 for the arm64 slice.
  - On Unix platforms only the public `SENSEL_API` symbols are exported
    (`-fvisibility=hidden`), matching upstream's own Linux Makefile. Note:
    the original macOS binary additionally leaked internal symbols such as
    `_senselSerialScan`; these were never part of the public API and are no
    longer exported. The intentionally exported `_senselGetAllLEDBrightness`
    remains available.
  - Adds install rules mirroring the original installer layout (library in
    `lib`, public headers flat in `include`) plus a CMake package config,
    so downstream projects can use `find_package(Sensel)` and link
    `sensel::sensel`.
- The legacy build files (`sensel-lib/Makefile`, `Sensel.xcodeproj`,
  `LibSensel.vcxproj`) still exist but are superseded by the CMake build.

### Bug fixes

- Public headers (`sensel.h`, `sensel_types.h`, `sensel_protocol.h`,
  `sensel_device.h`) now test the compiler-defined `_WIN32` macro instead of
  the project-defined `WIN32` macro. Previously, Windows consumers whose
  projects did not define `WIN32` were exposed to GCC-style visibility
  attributes that MSVC cannot compile, and the serial handle in
  `sensel_device.h` had the wrong type. Export/import handling now also
  supports static linking via `SENSEL_STATIC_DEFINE`. This is source- and
  ABI-compatible for all existing consumers.

### Compatibility verification (macOS)

- All 44 public API symbols are exported, matching the original binary's
  intentional exports exactly.
- All unmodified upstream C examples compile and link against the new build.
- Drop-in replacement of `/usr/local/lib/libSensel.dylib` shows behavior
  identical to the original 2017 binary (including pre-existing upstream
  quirks, which will be addressed in later changes).
