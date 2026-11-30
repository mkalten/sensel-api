# Changes relative to upstream sensel/sensel-api

This document lists all changes in this repository compared to the original [Sensel API](https://github.com/sensel/sensel-api). The public API and ABI of the library are unchanged — all modifications are internal improvements or purely additive. Existing applications can use the new libraries as drop-in replacements.

## Added battery and baseline control API

Eight additive functions expose device registers previously unreachable without the raw register API: `senselGetBatteryStatus` and `senselGetBatteryPercentage` (read-only charge state), `senselGet/SetBaselineEnabled` (master switch for baseline subtraction, register `0x50`), and `senselGet/SetBaselineIncreaseRate`/`senselGet/SetBaselineDecreaseRate` (adaptation rates, factory 5000/10000). Baseline rate control offers a middle ground between dynamic baselining — which absorbs sustained touches — and disabling it entirely, relevant for held-contact applications such as musical expression. All baseline settings persist on the device. The serial-block register `0xd4` (MIDI co-existence) is exposed as `senselGet/SetSerialBlockEnabled`, and `sensel-tools/disable-serial-block` recreates Sensel's 2021 standalone utility — originally shipped only as prebuilt binaries — as a source-built, verified-write command-line tool with `--enable` and `--status` modes. The tool is installed to `bin/` by all four packages (macOS pkg, Homebrew, deb, rpm). Hardware verification showed the write persists and upstream's 3-second reopen delay is conservative. Python and C# wrappers expose the same functions; the C# additions are compile-unverified. The public API is otherwise unchanged — all additions are new symbols only.

## Unreleased

### Firmware extraction and reverse engineering

The complete 512 KB flash of a production Morph was extracted through the wrapping-offset read primitive and carved into boot/factory, application, calibration, serial, and overlay artifacts under `firmware/` — see [`FIRMWARE.md`](FIRMWARE.md) for the full status. Static analysis (custom Capstone/rizin pipeline under `sensel-tools/firmware-analysis/`) has since identified the MCU as STM32F3, decoded the boot/update state machine including the DFU and read-protection paths, proven there is no secure boot and that update "encryption" is AES-256-ECB obfuscation with a compiled-in key, shown all hash/MAC libraries are dead code, and fully mapped the USB enumeration and register-file protocol — all documented in `firmware/` and `sensel-docs/`.


### Build system

- Added a canonical cross-platform CMake build (`CMakeLists.txt`, `sensel-lib/CMakeLists.txt`, `cmake/SenselConfig.cmake.in`). Previously no CMake build existed at all, and the Windows backend could only be built through the legacy Visual Studio project.
  - Builds shared or static libraries via the standard `BUILD_SHARED_LIBS` option (static by default, matching CMake conventions).
  - Selects the correct serial backend per platform: `sensel_serial_win.c` on Windows, `sensel_serial_mac.c` on macOS, `sensel_serial_linux.c` on Linux.
  - Reproduces the original library artifacts exactly: `libSensel.dylib` with install name `/usr/local/lib/libSensel.dylib` and compatibility/current version 1.0.0 on macOS, `libsensel.so` with plain unversioned soname on Linux, `LibSensel.dll` on Windows.
  - macOS universal binaries (x86_64 + arm64) build from a single configure with `-DCMAKE_OSX_ARCHITECTURES="arm64;x86_64" -DCMAKE_OSX_DEPLOYMENT_TARGET=10.12`; the linker automatically records macOS 10.12 for the x86_64 slice and macOS 11.0 for the arm64 slice.
  - On Unix platforms only the public `SENSEL_API` symbols are exported (`-fvisibility=hidden`), matching upstream's own Linux Makefile. Note: the original macOS binary additionally leaked internal symbols such as `_senselSerialScan`; these were never part of the public API and are no longer exported. The intentionally exported `_senselGetAllLEDBrightness` remains available.
  - Adds install rules mirroring the original installer layout (library in `lib`, public headers flat in `include`) plus a CMake package config, so downstream projects can use `find_package(Sensel)` and link `sensel::sensel`.
- New `build_mac.sh` at the repository root: a thin CMake driver producing universal (x86_64 + arm64) `libSensel.dylib` and `libSenselDecompress.dylib` with a single configure — x86_64 slice minimum macOS 10.12, arm64 slice minimum 11.0, validated with `lipo`/`otool`.
- The legacy `sensel-lib/Makefile` (Linux-only by design) still exists with a deprecation notice but is superseded by the CMake build. The Xcode and Visual Studio projects are maintained as secondary build paths (see "IDE projects" below).
- Public headers (`sensel.h`, `sensel_types.h`, `sensel_protocol.h`, `sensel_device.h`) now test the compiler-defined `_WIN32` macro instead of the project-defined `WIN32` macro. Previously, Windows consumers whose projects did not define `WIN32` were exposed to GCC-style visibility attributes that MSVC cannot compile, and the serial handle in `sensel_device.h` had the wrong type. Export/import handling now also supports static linking via `SENSEL_STATIC_DEFINE`. This is source- and ABI-compatible for all existing consumers.

### Serial backends

Correctness fixes shared across backends — internal only, strictly behavior-compatible: every change only makes operations that previously failed spuriously (or corrupted memory) behave the way the API contract always promised.

- **macOS CDC-ACM byte loss**: the POSIX serial layer now reads through a receive FIFO that always requests large chunks from the kernel. Reading byte-at-a-time loses bytes on macOS USB serial (reproduced: random bytes missing from the middle of responses in ~85% of transactions), which made scanning, opening, and streaming unreliable on macOS even with the original 2017 binary.
- **Register transaction retry**: fixed-size and variable-size register reads and register writes now drain the garbled response and retry (up to 3 attempts) when a response is corrupted. The wire protocol has no framing beyond the ack byte, so a single lost byte previously misaligned every following transaction. Retries are safe because reads are side-effect free and writes are idempotent value writes.
- **Double-free in senselClose/soft reset**: `CHECK_FREE` now nulls the pointer. Previously, if a soft reset failed midway, the close path double-freed `frame_buffer`/`led_array` and crashed the process (reproduced with AddressSanitizer).
- **Soft-reset settle delay**: 100 ms after the soft reset write before the re-initialization register reads; the device reinitializes its firmware state and drops or delays serial bytes while doing so.
- **Frame-loss accounting**: the rolling frame counter is now properly initialized on scan start/reset instead of after the first frame, so the first frame no longer reports a huge false `lost_frame_count` (logic inlined in `sensel.c`, modeled on the DavidPiazza fork).
- **Open-function hardening**: all four `senselOpen*` functions validate the handle argument, null the caller's handle on failure, and close the serial port on partial initialization failure.
- **POSIX serial hardening**: partial-write loop with EINTR retry, larger path buffers, direct com-port open without a prior scan, error-checked termios setup, serial fd initialized to -1.
- **Variable-size read validation**: VS reads now fail on missing ack/size/checksum instead of printing and continuing with garbage data.
- Fixed `senselSerialGetAvailable` on both POSIX backends to include bytes already buffered in the receive FIFO — previously `FIONREAD` alone was consulted, which could stall the async streaming pump.

macOS backend (`sensel_serial_mac.c`), replacing the shared POSIX backend on macOS and merging the MIT-licensed senseless macOS rewrite with this repository's reliability hardening:

- Devices are discovered through IOKit by USB vendor ID (`0x2C2F`) rather than by scanning `/dev` names. Each Morph is enumerated exactly once — the upstream double-listing of `cu.usbmodem*`/`tty.usbmodem*` nodes is gone structurally — and no other USB-serial devices (Arduinos, printers, ...) receive stray probe bytes. `SENSEL_PROBE_ALL=1` opts back into probing every `cu.usbmodem*` node, and `SENSEL_PORT` forces a specific port.
- The port is opened with `TIOCEXCL`, so a second process can no longer interleave traffic on a device in use (verified: concurrent open fails).
- `libSensel.dylib` links `IOKit.framework` and `CoreFoundation.framework` in addition to libSystem — a deliberate, documented deviation from the original binary required for device discovery. Public API/ABI unchanged.
- Reliability measured on hardware: scan-then-open is 5/5 consecutive passes (previously roughly 2/3 due to double-probing the same hardware).

Windows backend (`sensel_serial_win.c`) — the same class of correctness fixes, internal only (compile and runtime verification pending a session with the MSVC toolchain; the machine this was developed on has no Windows):

- COM port names are read with the ANSI registry API (`RegQueryValueExA`) instead of the original byte-picking wide-char conversion, which misread the registry string and could run past its end.
- Port names are normalized: both `COM5` and `\\.\COM5` are accepted (the `\\.\` prefix is required for ports above COM9).
- Handle leaks fixed: the serial handle is closed when serial-number validation fails during scan, the SetupAPI device list is destroyed, and `SetupDiGetClassDevs` failure is detected.
- Repeated scans no longer accumulate stale device entries; device entries are properly null-terminated.
- Writes loop until all bytes are sent instead of failing on partial writes.
- `senselSerialOpenDeviceByComPort` now opens the port directly, matching the POSIX backends (previously it required a prior scan on Windows only).

Linux backend (`sensel_serial_linux.c`): receives the shared POSIX fixes above. Removed dead macOS-only device-name matching (`cu.usbmodem`/`tty.usbmodem` patterns and the double-node dedup) that became unreachable when macOS gained its own backend.

### Device recovery

- Devices left streaming scan frames because a previous client died without stopping scanning are recovered automatically: the probe writes SCAN_ENABLED=0, drains the pending frames, and retries, instead of failing to find the device. The recovery is the same in all three backends: scan-disable is rewritten every 100 ms while draining continuously, and the magic probe only runs after the wire has been quiet for 150 ms (bounded to ~2 s per device). In-flight and USB-buffered frames keep arriving well past a fixed 50 ms wait and corrupt the probe retries. Note: register-write acks cannot be parsed out of a frame flood, so recovery ignores write-transaction results — the command bytes themselves are what reach the device. Regression coverage: `hardware/test_hw_wedged_recovery` wedges the device deliberately (streaming, process exit without stop or close) and verifies scan+open recover it; `test_offline_device` covers the same path against the fake.
- Input flush is now bounded in all three backends (at most 64 reads of 128 bytes per call). It previously waited for 500 ms of silence and never returned against a continuously streaming source, which hung both device opening (wedged-device recovery never engaged) and `senselClose` on a device left scanning. Found with the fake device; not observed on real hardware, where recovery worked before as well — this is a defensive fix.

### Open force-frame decompressor

The original library's force-image decompression lived in a closed-source, x86_64-only binary (`libSenselDecompress`). This repository now builds an open implementation (`sensel-lib/src/sensel_decompress.c`, vendored from the MIT-licensed senseless project with attribution) as a drop-in replacement:

- Built as its own library with the original artifact names (`libSenselDecompress.dylib` / `libsenseldecompress.so` / `LibSenselDecompress.dll`), macOS install name `/usr/local/lib/libSenselDecompress.dylib`, compatibility version 1.0.0, exporting exactly the original four public symbols.
- `libSensel` is compiled with `SENSEL_PRESSURE` and links against it, mirroring the original two-library dependency structure. Raw force images and contact labels therefore work out of the box on all platforms, including Apple Silicon.
- **Verified bit-exact**: decoded pressure and label output is identical to the original closed binary across a synthetic test corpus (validated on macOS x86_64 against the original binary with a differential harness); golden hashes are enforced by the offline `decompress` test. Compiled with `-ffp-contract=off` for cross-platform reproducibility.
- Malformed payloads are rejected without crashing (bounds-checked decoding).
- Can be disabled with `-DSENSEL_ENABLE_PRESSURE=OFF`, which reproduces upstream's default Makefile behavior (no pressure/labels support).

### Robustness

All 39 public API entry points in `sensel.c` now validate their handle before dereferencing it. Previously most functions crashed on NULL or never-opened handles (e.g. `senselClose(NULL)` segfaulted in `senselSerialClose`); they now return `SENSEL_ERROR`. Found by the `api_misuse` test — internal robustness only, API/ABI unchanged.

### Test suite (`sensel-test/`)

New top-level test suite integrated with CTest, covering all 44 public API functions (previously ~13). Offline tests must pass everywhere; hardware tests exit with code 77 when no device is present or the device cannot be used, which CTest reports as SKIP rather than FAIL, so the suite is safe to run on hardware-less machines.

Offline tests:

- `lib/test_decompress` — decompressor regression against golden hashes verified bit-exact with the original closed binary, plus malformed-input and metadata validation. Boundary corpus: every truncation length of a valid frame is rejected, and single-byte corruption at every position decodes without memory errors (verified under AddressSanitizer/UBSan). The decompressor itself has no integrity check, so some corrupted payloads decode; on the wire, corruption is caught earlier by the serial frame checksum.
- `lib/test_serial_probe` — probe/scan logic against a pty-backed fake serial endpoint. On macOS this compiles the Linux backend, since it is the only runtime coverage of that backend's open path available on the development machine.
- `lib/test_api_misuse` — NULL/invalid-handle calls across the whole API surface, operations before scan, repeat-scan stability.
- `lib/test_offline_device` — end-to-end against the register-aware fake device (`sensel-test/lib/testutil/fake_sensel.h`), which implements the wire protocol on a pty: register reads/writes, variable-size registers, streaming controlled by the scan-enable register, survival of host disconnects; while streaming, frame bytes precede every response as on real hardware. Exercises the full public open path (probe, soft reset, ~20-register init, decompressor init), register round-trips, recovery of a device abandoned mid-stream (verifying the scan-disable path actually runs via the fake's event pipe), and `senselClose` on a streaming device — entirely offline.

Hardware tests: `hardware/test_hw_scan` (scan validation), `hardware/test_hw_open_contacts` (open, scan-start, streaming, first-frame loss accounting), `hardware/test_hw_pressure` (pressure+labels streaming and decode sanity), `hardware/test_hw_open_variants` (all four open paths against the same device), `hardware/test_hw_getset` (get/set round-trips with restore: scan detail/mode, frame rate, frame content, buffer control, contacts configuration, dynamic baseline, LED brightness, power button, firmware info, public register API), `hardware/test_hw_accel` (accelerometer magnitude stability), `hardware/test_hw_contacts` (structural invariants), `hardware/test_hw_stress` (repeated scan/open/stream/close, 5/5 cycles green), `hardware/test_hw_wedged_recovery` (wedged-device recovery regression, uses `wedge_util`), `python_hw` (wrapper smoke).

Device facts established by the tests:

- Variable-size register reads must request at least the full register size — the device reports a 16-byte serial number, and smaller requests fail.
- Rapid-fire back-to-back transactions with no pacing lose a few percent of operations at the transport level (the firmware drops commands while busy); millisecond-scale pacing eliminates this. Scan-detail changes are the most fragile operation because they are multi-step internally.
- The accelerometer reports a resting magnitude of ~16800 units (1 g).

### Examples

- The `sensel-examples/sensel-c` examples now stop scanning, free frame data and close the device before exit — upstream never did, which left the device streaming after the process exited and could wedge it until a power cycle. They are integrated into the CMake/CTest build and run non-interactively through `sensel-test/examples/run_example.sh` (stdin EOF exits their waiter thread). Output validation: printed force values must be numeric and within [0, 100000]. This only catches garbage output such as NaN or wildly out-of-range values; an untouched device reports 0.
- The example Xcode projects are updated for modern Xcode: Sensel's signing team removed, and `ONLY_ACTIVE_ARCH=YES` now applies to Release builds as well — modern Xcode otherwise defaults to universal builds that fail to link unless the installed library has matching architecture slices. Verified building against the installed library with xcodebuild. The example Visual Studio projects correctly reference the installed `LibSensel.lib` layout and are unchanged.

### Python wrapper modernization

- The Python wrapper now loads the library from a search-path list per platform (`/usr/local/lib`, `/opt/homebrew/lib` on macOS; `/usr/local/lib` + `/usr/lib` on Linux; the original arch-specific installation directories on Windows) with `SENSEL_LIBRARY`/`SENSEL_LIB` environment overrides — previously only single hard-coded paths were tried, and Linux pointed at `/usr/lib` while the library installs to `/usr/local/lib`.
- Exact ctypes `argtypes`/`restype` declarations for all used entry points.
- Genuine upstream bugs fixed (interface unchanged): `open()` passed a `POINTER()` type constructor argument and never worked at all; `writeRegVS` called the *read* function; the second `getFrameContent` definition shadowed the correct one, called the contacts-mask function and referenced an undefined name.
- The three Python examples are ported to Python 3 (print functions, `input()`, waiter-thread global declaration) with `__file__`-relative wrapper paths.
- Tests: `python_wrapper` (offline ctypes layout/marshalling, struct sizes verified against the C compiler) and `python_hw` (hardware smoke: scan/open/stream/register readback), both wired into CTest.

### C# wrapper modernization (compile verification pending)

- The wrapper project is converted to SDK-style multi-targeting (`netstandard2.0` for .NET Framework/Mono/Unity consumers, `net8.0` for modern .NET) replacing the Windows-only .NET Framework 4.5.2 project. The public API (namespace, `SenselDevice` methods, struct layouts) is unchanged.
- Native library loading is now cross-platform: on net8.0 a `NativeLibrary` resolver maps the logical name to per-platform artifacts and search paths (`/usr/local/lib`, `/opt/homebrew/lib`, `/usr/lib`, original Windows installer directories) with `SENSEL_LIBRARY`/`SENSEL_LIB` environment overrides; netstandard2.0 keeps the legacy Windows preload behavior.
- Marshalling fix: `SenselAccelData` axes are signed `Int32` matching the C ABI — upstream declared them unsigned, so negative accelerations wrapped.
- The three C# examples are converted to SDK-style projects referencing the wrapper project. The .NET Framework-era `App.config` files are removed.
- No .NET SDK was available on the development machine: everything is static-reviewed but not compile-verified — verification is deferred to a session with the .NET SDK installed.

### IDE projects

- The Xcode project (`sensel-lib/Sensel.xcodeproj`) is updated to the current source layout: it compiles the macOS IOKit serial backend instead of the Linux one, builds `libSenselDecompress.dylib` from the vendored open source in a new `SenselDecompress` target (replacing the reference to the closed prebuilt binary), links IOKit/CoreFoundation, and compiles with `SENSEL_PRESSURE`. Both dylibs are produced with the original install names (`/usr/local/lib/...`), compatibility/current version 1.0.0, hidden visibility and public-API-only exports. Verified building with xcodebuild, including a universal `x86_64 + arm64` build. Sensel's signing team was removed from the project.
- The Visual Studio solution gains a `LibSenselDecompress.vcxproj` project that builds the decompressor DLL from source (x86 + x64, Debug + Release), mirroring the original two-DLL installed layout. `LibSensel.vcxproj` now defines `SENSEL_PRESSURE` and references the decompressor project instead of linking the import library from a prior installation of Sensel's own installer. Not compile-verified yet (no MSVC toolchain on the development machine) — verification is deferred to a Windows session.

### Packaging

The stale binary installers (`SenselLibMac0.8.2.pkg`, `SenselLibWin0.8.3.exe`, three Linux `.deb` packages) are removed — they shipped the 2017 binaries and are recoverable from git history. They are replaced by reproducible build scripts:

- `sensel-install/macos/build_pkg.sh` builds the universal libraries and assembles a `.pkg` with the original identifier (`com.sensel.SenselLib`), payload layout (`/usr/local/lib` + `/usr/local/include`; the CMake package config is excluded — it remains available via `cmake --install` into a development prefix) and auth-root install, licensed under the repository's MIT license rather than Sensel's proprietary EULA. The license text is unwrapped when copied into the package so the installer's license pane renders cleanly; the repository `LICENSE` keeps its canonical formatting. Unsigned; `productbuild --sign` can be passed for distribution signing. Verified by expansion inspection: universal slices, correct install names, license. The built package is committed at `sensel-install/macos/SenselLibMac0.9.0.pkg` and is reproducible by re-running the script. Actual install testing requires sudo and is a manual step.
- `sensel-install/homebrew/build_formula.sh` generates a Homebrew formula and source tarball as a local tap (git-archive reproducibility, build verified in the brew sandbox, NULL-robustness test block). Modern Homebrew only accepts formulas from taps, so the script lays out a tap directory and initializes it as a small local git repo.
- `sensel-install/linux/build_deb.sh` builds a `.deb` from a git archive of HEAD with tests and examples off: root-owned files, an ldconfig trigger, the license installed as the package copyright file, and no CMake package config. Untested template — has not been run on Linux.
- `sensel-install/linux/build_rpm.sh` builds a source RPM first and then rebuilds the platform-specific binary RPM from it, so the binary package is provably reproducible from the source package; installs `/etc/ld.so.conf.d/sensel-lib.conf` so the `/usr/local/lib` libraries are found at runtime. Untested template — has not been run on Linux.
- `sensel-install/windows/README.md` — instructions replicating the original `C:\Program Files\Sensel\SenselLib` layout; building requires Windows.

### Documentation

- New `sensel-docs/` directory compiling the device, protocol, and API documentation: Sensel's API guides and API references (redistributed from `sensel/morph-docs` under the MIT license, converted from headerdoc HTML to Markdown), plus serial wire-protocol and register documentation and firmware device/firmware behavior notes that Sensel's original documentation does not cover (from the MIT-licensed Sensel-Morph-Liberation project). See `sensel-docs/README.md` for the index and full source attribution.
- `sensel-docs/morph.md` is reduced to a developer-relevant hardware reference (from the upstream end-user guide); unused images removed.
- The advanced API guide documents measured device behavior established during modernization: transaction pacing guidance, LED state persistence, accelerometer scale (~16800 units per 1 g), VS register read sizing, force-image units (~15x upsampling scale vs per-contact forces), the USB MIDI pause during serial scanning, and device recovery behavior.
- `sensel-docs/notes.md` collects implementation findings that do not belong in the API guides, as a living document.
- Inherited upstream statements that are false for this repository were corrected: the README's "builds without forces by default" and the manual `SENSEL_PRESSURE` instructions (pressure support is on by default via `SENSEL_ENABLE_PRESSURE`), the `sensel-install` "contains installers" claim in `api.md`, and the "missing" decompressor routine in `protocol.md`.

### Compatibility verification (macOS)

- All 44 public API symbols are exported, matching the original binary's intentional exports exactly.
- All unmodified upstream C examples compile and link against the new build.
- Scanning, opening, streaming, and close all pass the test suite against a connected Morph, including correct first-frame loss accounting.
- Open/close stress tests pass repeatedly without the spurious failures the original binary exhibited on the same machine.

### Notes for applications

- The upstream examples never call `senselClose` and comment that the device may need a timeout before reopening; rapid open/close cycling of the device within a few hundred milliseconds remains inherently fragile at the firmware level. Realistic usage (scan once, open once, stream, close once) is now reliable.
- Applications should pace device configuration transactions at the millisecond scale rather than rapid-firing them, and verify critical writes by readback — the firmware occasionally drops commands while busy (see `sensel-docs/notes.md`).
