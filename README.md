# Sensel API

> **This is a community-maintained update** of Sensel's original sensel-api — modernized build system, open decompressor, fixed backends, current platforms. It is not an official Sensel release and is not affiliated with or endorsed by Sensel; the original upstream is [sensel/sensel-api](https://github.com/sensel/sensel-api).

The Sensel API is a cross-platform C library for communicating with Sensel Morph devices over USB — device enumeration, register-level protocol access, contact frames, force frames (via the open decompressor), overlay management, and more. This repository reimplements and extends Sensel's original closed-source release: the same public API and wire protocol, rebuilt on a modern CMake build system, with an open bit-exact force-frame decompressor and backends updated for current macOS, Linux, and Windows.

Everything you need is in this repo:

- **`sensel-lib/`** — the library itself (`libSensel` + `libSenselDecompress`, MIT licensed)
- **`sensel-examples/`** — working examples in C, C#, and Python
- **`sensel-lib-wrappers/`** — Python (ctypes) and C# (P/Invoke) bindings
- **`sensel-docs/`** — device, protocol, and API documentation, including serial wire-protocol details the original guides never covered
- **`sensel-tools/`** — hardware utilities (flash dump, serial-block toggle, firmware update tool) and offline firmware-analysis tooling
- **`firmware/`** + **`FIRMWARE.md`** — the extracted device firmware images and their reverse-engineering findings

Original online documentation: [API Primer](http://guide.sensel.com/api/) · [Lib docs](http://guide.sensel.com/sensel_h/) · [Decompress docs](http://guide.sensel.com/sensel_decompress_h/)

## Getting Started

Before getting started with this API, make sure your device's firmware is up to date. Go to [Sensel's Start Page](http://sensel.com/start) to get the latest version of the SenselApp and update your device.

To run the examples, first build and install the Sensel libraries (`cmake --install build` after a CMake build — see [BUILD.md](BUILD.md) for the full build guide — or the installer package built by `sensel-install/` for your platform). After installing the libraries, you can open one of the Sensel source examples (C, Python and C&#35;).

The source for the central Sensel library can be found in sensel-lib, including the open force-frame decompressor. More information can be found below.

## sensel-install

The sensel-install directory contains scripts that build installer packages for macOS (`macos/build_pkg.sh` — produces a universal x86_64+arm64 `.pkg`) and Linux (`linux/build_deb.sh` and `linux/build_rpm.sh` — untested templates; the rpm script builds a source RPM first and rebuilds the binary package from it), a Homebrew formula generator (`homebrew/build_formula.sh` — produces a local tap; install with `brew tap sensel-community/sensel <path> && brew install sensel`), plus notes for building a Windows installer. The original binary installers were removed; they installed the same library layout these scripts reproduce.

There are two libraries installed on each operating system. LibSensel contains the core functionality for communicating with Sensel devices. LibSenselDecompress allows you to read and decompress force frames from Sensel devices. The source for both libraries is in the sensel-lib directory and is covered under the MIT License; LibSensel can be compiled without pressure support (-DSENSEL_ENABLE_PRESSURE=OFF), in which case it does not link or depend on LibSenselDecompress.

### Windows:

On Windows, the original installer placed the libraries and headers into C:\\Program Files\\Sensel\\SenselLib\\ with the following directories: include for the headers, x86 for 32-bit compiled .dll and .lib, and x64 for 64-bit compiled .dll and .lib. Each test should recognize whether the process being run is 32-bit or 64-bit and reference the appropriate libraries.

### Mac:

The macOS package installs the libraries into /usr/local/lib and the headers into /usr/local/include as universal (x86_64+arm64) binaries. Sensel never shipped prebuilt Apple Silicon libraries, but the library — including force-image decompression — builds natively for arm64 (or as a universal x86_64 + arm64 binary) from source with CMake; see "Building the library" below. The force-frame decompressor, which Sensel only ever published as a closed-source x86_64 binary, is built here from an open, bit-exact reimplementation (libSenselDecompress).

### Linux

The Linux package installs the libraries and headers under /usr/local, plus the sensel-disable-serial-block command-line tool in /usr/local/bin.

## sensel-examples

The sensel-examples directory includes examples for C, C&#35;, and Python to demonstrate how to use the Sensel libraries for each language.

### Sensel Examples

#### example-1-hello-sensel

Example 1 demonstrates how to find Sensel devices, open the device, and request information about from the device.

#### example-2-contacts

Example 2 demonstrates how to connect to a Sensel Device, start scanning for contacts, and read a frame of data for contacts.

#### example-3-forces

Example 3 demonstrates how to connect to a Sensel Device, start scanning for forces, and read a frame of force data. In this example, all the forces are being summed to report the total force.

#### example-4-multi

Example 4 demonstrates how to connect to multiple Sensel Devices, start scanning for contacts, and read a frame of data for contacts.

## sensel-lib

The sensel-lib directory contains the source for the core Sensel library. LibSensel is covered under the MIT license. LibSensel contains the main functionality for communicating with Sensel devices, but does not include force frame decompression, which is contained in LibSenselDecompress. Both libraries are included in the installers found in sensel-install, but LibSensel can be recompiled to be a standalone library (no dependencies on LibSenselDecompress) or to replace the existing LibSensel and support force frames.

### Building the library

The canonical build uses CMake on all platforms and includes force-frame decompression by default:

```sh
cmake -S . -B build -DBUILD_SHARED_LIBS=ON
cmake --build build
```

On macOS this produces `libSensel.dylib` — add `-DCMAKE_OSX_ARCHITECTURES="arm64;x86_64" -DCMAKE_OSX_DEPLOYMENT_TARGET=10.12` for a universal binary supporting both Apple Silicon and legacy Intel Macs (arm64-only builds work with no extra flags) — on Linux `libsensel.so` and on Windows `LibSensel.dll`. `cmake --install build` installs the library and headers into the same locations as the original installers. The Xcode and Visual Studio projects in `sensel-lib/` are updated to the current sources and can be used as secondary build paths; the legacy Makefile is superseded by the CMake build.

The library test suite in `sensel-test/` is built along with the library and can be run with `ctest --test-dir build`. Tests that require a connected Sensel device are reported as skipped when no device is present.

If you want to test this new library then you can either install the library into the appropriate install directory for each operating system or build the tests to reference a library in the same directory as the test.

For a standalone build without force-frame decompression (upstream's default Makefile behavior), configure with `-DSENSEL_ENABLE_PRESSURE=OFF` — LibSenselDecompress is then not built, and LibSensel does not depend on it.
