# Building libSensel, examples, and tools

This repository is a clean-room reimplementation and reverse-engineering
workspace for the Sensel Morph API. It contains:

- **`sensel-lib/`** — the core C library (`libSensel` + `libSenselDecompress`)
- **`sensel-examples/`** — example applications in C, C#, and Python
- **`sensel-lib-wrappers/`** — Python (ctypes) and C# (P/Invoke) bindings
- **`sensel-tools/`** — hardware tools (C) and offline Python utilities
- **`sensel-test/`** — offline + hardware test suite (CTest)
- **`sensel-install/`** — packaging scripts for end-user installers

The canonical build system is **CMake ≥ 3.16** on all platforms. A legacy
Linux-only `sensel-lib/Makefile` is kept for reference but is superseded —
it does not build the decompressor itself.

## Prerequisites

| component | requirement |
|---|---|
| Library | CMake ≥ 3.16, a C99 compiler (clang/gcc/MSVC) |
| Library on macOS | Xcode CLT; IOKit + CoreFoundation frameworks (linked automatically) |
| Library on Linux | POSIX serial layer; udev rules may be needed for device access |
| Library on Windows | MSVC or MinGW; `setupapi`/`advapi32` linked automatically |
| Python tools | Python 3; `capstone` for `firmware-analysis/`; `dnfile` + `dncil` for `sensel-app-il/` |
| C# examples/wrapper | .NET SDK (`dotnet`) |
| Hardware tools/tests | A connected Sensel Morph on USB |

## Building the library

The repository root `CMakeLists.txt` builds `sensel-lib` plus the CMake
hardware tools. Tests and examples are gated behind `BUILD_TESTING`
(default ON via `include(CTest)`):

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j"$(nproc)"        # or: cmake --build build --config Release
```

Useful options:

| option | default | effect |
|---|---|---|
| `BUILD_SHARED_LIBS` | OFF (static) | ON produces shared libraries |
| `SENSEL_ENABLE_PRESSURE` | ON | Builds `libSenselDecompress` (open force-frame decompressor) and compiles `libSensel` with `SENSEL_PRESSURE`; OFF gives a smaller lib without pressure/labels support |
| `BUILD_TESTING` | ON | Builds `sensel-test` suite and the four `sensel-c` example binaries |
| `CMAKE_INSTALL_PREFIX` | `/usr/local` | Install location |

### Produced artifacts

| platform | shared | static |
|---|---|---|
| macOS | `libSensel.dylib`, `libSenselDecompress.dylib` | `libSensel.a`, `libSenselDecompress.a` |
| Linux | `libsensel.so`, `libsenseldecompress.so` | `libsensel.a`, `libsenseldecompress.a` |
| Windows | `LibSensel.dll`, `LibSenselDecompress.dll` | `LibSensel.lib`, `LibSenselDecompress.lib` |

On macOS the dylibs carry the original install name
(`/usr/local/lib/libSensel.dylib`, version 1.0.0); on Linux the soname is
the unversioned `libsensel.so`. Public headers (`sensel.h`,
`sensel_types.h`, `sensel_device.h`, `sensel_protocol.h`,
`sensel_decompress.h`) install flat into `include/`, and a CMake package
config (`sensel::sensel`, `sensel::senseldecompress`) is exported for
`find_package(Sensel)` consumers.

### macOS universal binary (x86_64 + arm64)

To reproduce Sensel's original universal dylibs (macOS 10.12 floor for
x86_64, 11.0 for arm64):

```sh
cmake -S . -B build-mac \
  -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_SHARED_LIBS=ON \
  -DCMAKE_OSX_ARCHITECTURES="arm64;x86_64" \
  -DCMAKE_OSX_DEPLOYMENT_TARGET=10.12
cmake --build build-mac --config Release -j"$(sysctl -n hw.ncpu)"
lipo -info build-mac/sensel-lib/libSensel.dylib
```

### Installing

```sh
cmake --install build            # default prefix /usr/local; use sudo if needed
```

Installing is **required** before using the Python examples/wrapper or the
per-example Makefiles, because they load/link against the installed
library, not the build tree.

## Examples

### C examples (`sensel-examples/sensel-c`)

Four examples: `example-1-hello-sensel`, `example-2-contacts`,
`example-3-forces`, `example-4-multi`.

- **As CTest smoke tests**: built automatically with `BUILD_TESTING=ON`
  and run via `ctest` (each exits 77 → skipped when no device is
  attached). They link an internal static lib so they always test the
  code under build.
- **For real use / IDE**: each example directory has its own `Makefile`
  (`make` in `example-N-*/`) and there is a `SenselC.xcworkspace` for
  Xcode. These link the **installed** `libSensel` — install first, and on
  Linux ensure `/usr/local/lib` is on the linker path.

### C# examples (`sensel-examples/sensel-cs`)

Visual Studio solution (`SenselCS.sln`) with three examples. They P/Invoke
into `LibSensel` via `sensel-lib-wrappers/sensel-lib-cs`; the resolver
checks the Sensel install locations and standard library paths, so the
native library must be installed (or otherwise discoverable).

### Python examples (`sensel-examples/sensel-python`)

Three scripts (`example_1_hello_sensel.py`, `example_2_sensel_contacts.py`,
`example_3_sensel_forces.py`). They import the ctypes wrapper from
`sensel-lib-wrappers/sensel-lib-python/sensel.py`, which loads
`libSensel.dylib`/`libsensel.so`/`LibSensel.dll` from the install
locations — **install the library first** (`cmake --install build`).

## Tests

```sh
cd build && ctest --output-on-failure
```

- **Offline tests** (always run): `serial_probe`, `decompress`,
  `api_misuse`, `offline_device`, `chunked_read`, `fullflash`,
  `carve_flash`, `python_wrapper`.
- **Hardware tests** (auto-skip): `hw_scan`, `hw_open_contacts`,
  `hw_pressure`, `hw_open_variants`, `hw_getset`, `hw_accel`,
  `hw_contacts`, `hw_stress`, `hw_wedged_recovery`, `python_hw`, and the
  four `example_*` binaries. They exit with code 77 when no device is
  present; CTest reports them as skipped.

## Tools (`sensel-tools/`)

Full catalog in [`sensel-tools/README.md`](sensel-tools/README.md). Summary:

### CMake hardware tools (need a connected Morph)

```sh
cmake -S sensel-tools -B sensel-tools/build
cmake --build sensel-tools/build
```

Builds `sensel-dump-flash` (read-only flash extraction),
`sensel-disable-serial-block`, `sensel-flash-firmware`
(**experimental — never run `--flash` on hardware**; mode ladder starts
at `--dry-run`/`--simulate`/`--probe`), and `sensel-probe` (register
polling + actuator hook tests for the firmware-analysis open
questions). These are also built by the top-level configure.

### Offline Python tools (no device needed)

All are plain `python3 script.py` invocations; only two have third-party
dependencies:

| tool | deps |
|---|---|
| `carve-flash/carve-flash.py` | stdlib |
| `extract-factory-maps/extract-factory-maps.py` | stdlib |
| `extract-overlays/extract-overlays.py` | stdlib |
| `repack-sensel/repack-sensel.py` + `simulate-flash.py` | stdlib |
| `firmware-analysis/` (`fwanalyze.py` etc.) | `pip install capstone` |
| `sensel-app-il/sensel-app-il.py` | `pip install dnfile dncil` |
| `sensel-ble/sensel-ble.py` | `pip install bleak` (a `.venv` is provided in `sensel-ble/`) |

`firmware-analysis/` is the Capstone suite that produced the findings in
`firmware/analysis/`; entry point `python3 fwanalyze.py analyze <repo_root>`.
`sensel-app-il` inspects the official SenselApp's `Assembly-CSharp.dll`
(default: the installed macOS app bundle; override with `--dll` or
`SENSEL_APP_DLL`).

## Installers (`sensel-install/`)

Packaging scripts for distributing the built library, kept separate from
the library build:

- `macos/build_pkg.sh` — builds the `.pkg` installer
- `homebrew/build_formula.sh` — Homebrew formula
- `linux/build_deb.sh`, `linux/build_rpm.sh` — Debian/RPM packages
- `windows/README.md` — Windows packaging notes

## Quick verification

```sh
# library only
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
cmake --build build -j

# full build + offline tests
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
cd build && ctest --output-on-failure
```

Hardware tests report as skipped (exit 77) without a device; everything
else should pass.
