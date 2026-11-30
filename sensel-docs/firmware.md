# Sensel Morph Firmware Update

This document describes the Morph's firmware distribution and update process, documented from the official SenselApp (April 2019 Unity/Mono build, `Assembly-CSharp.dll`) and the extracted device firmware. None of the flash-write behavior has been exercised intentionally on hardware — **the flash registers are the most dangerous in the device** (see the danger-zone warning in [registers.md](registers.md)); this documentation exists for completeness and as a warning, not as an invitation.

Per-image documentation lives in the firmware artifact directory: [`../firmware/boot-factory.md`](../firmware/boot-factory.md) for the boot/factory image and [`../firmware/application.md`](../firmware/application.md) for the application image. Internal hardware identification lives in [hardware.md](hardware.md).

## Firmware release history

Reconstructed from the archived [release-notes thread](https://web.archive.org/web/20240807132514/https://forum.sensel.com/t/morph-release-notes-for-firmware-app-and-software/192) and the per-release announcement posts on the Sensel forum (all captures via the Wayback Machine). Versions 0.15/0.17/0.18 never appear — the public numbering jumped 0.14 → 0.16 → 0.19.

| Version | Date | Notes |
|---|---|---|
| 0.6.20 | 2017-03-01 | **fallback version** used during firmware updates — no overlay support. The extracted boot/factory image at `0x08000000` is the resident fallback implementation; its register defaults self-report 0.6.22, and `0xc7` is only its disabled size-0 window, not a separate golden image |
| 0.6.24 | 2017-03-01 | initial release: QWERTY, Piano, Music Production, Drum Pad overlays |
| 0.7.79 | 2017-03-21 | first Kickstarter-customer release; protocol and LED updates |
| 0.8.82 | 2017-05-11 | Gaming, AZERTY, Dvorak overlay support |
| 0.9.232 | 2017-07-01 | Art Overlay; No-Overlay touchpad/digitizer mode; improved MIDI velocity; Mac driver support |
| 0.10.2 | 2017-07-24 | Bluetooth fixes (Windows/iPad); multi-contact MIDI velocity |
| 0.11.7 | 2017-08-28 | Video Editing Overlay; overlay-dependent trackpad thresholds |
| 0.12.4 | 2017-10-18 | new app map structure support; overlay removal/replace fix; BLE media-keys crash fix |
| 0.12.78 | 2017-11-17 | piano accuracy; Logic/Garageband held-notes fix |
| 0.13.254 | 2017-12-14 | control areas export any event type; alpha MPE |
| 0.14.116 | 2018-02-07 | full MPE with pitch-bend range; battery check via button; touchpad control-area mapping |
| 0.16.78 | 2018-04-23 | Innovator's Overlay (custom); global settings; XYZ MIDI |
| 0.19.152 | 2019-02-28 | slow charge; 96 areas on Innovator's; Buchla Thunder alpha; relative sliders |
| 0.19.162 | 2019-03-04 | aftertouch fix; pressure send-0-on-lift; baseline fixes |
| 0.19.212 | 2019-07-25 | Buchla C/P slider edge fix; keyboard-event registration fix |
| 0.19.216 | 2019-11-25 | CC Innovator's overlay load fix; small-piano threshold. **Later designated the official rollback version** (served on the internal channel) |
| 0.19.295 | 2021-03-11 | improved Jump pitch-rounding for MPE; velocity lower-limit mode (via "Threshold 10"); drum-pad Y scaling; pitch-bend and note-off handling fixes; Buchla refinements |
| 0.19.298 | 2021-03-12 | **final release** — Jump-mode octave-transposition fix |

The device used for the hardware validation in this repository runs **0.19.216** — the rollback-stable release, not the final 0.19.298. Whether the read-protection behavior differs on 0.19.298 is unknown.

## Firmware distribution

Firmware is not bundled with the app. `DownloadFirmware` fetches it over plain HTTP from one of three channels, selected by the presence of marker files in the app's persistent data path:

| Channel | Firmware image | Version file | Marker file |
|---|---|---|---|
| release (default) | `http://senselapp.com/release/encrypted.sensel` | `…/release/version.h` | — |
| firmware (beta) | `http://senselapp.com/firmware/encrypted.sensel` | `…/firmware/version.h` | `Internal.dat` |
| internal (dev) | `http://senselapp.com/internal/encrypted.sensel` | `…/internal/version.h` | `Developer.dat` |

The version files are C headers parsed for `VERSION_MAJOR` / `VERSION_MINOR` / `VERSION_BUILD`; the app compares them against the device's reported firmware version (registers `0x06`–`0x0b`) and prompts when out of date. The BLE module image is `sensel_ble_fjord.senselble` from the same channel directories — "fjord" is the BLE module codename. App updates themselves are checked separately via `app_version.txt`.

The main firmware file is accurately named `encrypted.sensel`: the application flash window is written and read through static-key AES-256-ECB. The host therefore writes ciphertext and verifies ciphertext readback; the plaintext application exists only after the boot image decrypts it for programming. Details and caveats are in [`../firmware/boot-factory.md`](../firmware/boot-factory.md).

**These URLs are dead** — senselapp.com no longer serves the files, and an exhaustive archival search (2026-11) found no copies anywhere: the Wayback Machine CDX index has no captures of any firmware URL in any channel (the whole domain has only 11 archived URLs — download redirectors and the root page); the forum threads on firmware updates and rollbacks never distribute files (everything went through the app's downloader, and the rollback procedure merely switches to the internal channel); Common Crawl has nothing; GitHub (including the official org and the community projects senseless/Liberation) has nothing; archive.org user uploads have nothing. The files were unlinked machine-fetched URLs no crawler ever saw. The app bundle itself was also re-verified to contain no firmware image (no flash-magic/version signatures in any binary or asset) — distribution was purely at runtime. Firmware images survive only in the download caches of machines that ran the SenselApp while the servers were up (the app's persistent-data directory — on macOS `~/Library/Application Support/unity.Sensel.SenselApp/`). Users can also flash a local file through the UI — any file with a `.sensel` extension is accepted.

**The reliable source is the device itself.** Direct reads of `0xc4`/`0xc7` acknowledge commands but deliver zero data in the application firmware's normal command mode (hardware-verified, all protocol variations) — the read protection is **command-scoped, not memory-scoped**: the random-access read primitive performs no bounds checking on its offset, so *wrapping negative offsets* through the overlay window `0xc5` read absolute flash directly, bypassing the protection entirely. **The complete 512KB flash has been extracted** (two-pass bit-exact, `sensel-dump-flash --region fullflash`) and carved into its constituent images — see `../firmware/` and the memory map below. What the protection does accomplish: it crashes cleanly at the flash boundaries (see the safety warning in [protocol.md](protocol.md)).

## The `.sensel` file format

The file has no structure the host interprets. `FirmwareLocalUpdate` reads the entire file into memory and `FirmwareUpdate` uses only `file.Length` — patched as le32 into bytes 24–27 of the `0xc0` header template. The file's own bytes are never inspected: no magic, version, or length field is read from it, and any file with a `.sensel` extension is accepted (other extensions route to the BLE-module update path instead). Combined with the boot firmware's AES-256-ECB `0xc4` decrypt path — static key, no IV, no MAC, no signature (`../firmware/boot-factory.md`) — the format is simply:

> **`.sensel` = raw AES-256-ECB ciphertext of the application image**, length a multiple of 16 bytes. Nothing else.

`sensel-tools/repack-sensel` produces such a file from an extracted plaintext `application.bin` (key extracted from `boot-factory.bin` @ `0x1f42c`, encrypt/decrypt round-trip self-tested).

> **WARNING — `sensel-flash-firmware` is experimental; only part of its write path has touched hardware.** `sensel-tools/flash-firmware/` implements this update sequence in C (`sensel-flash-firmware`). Its default mode is `--dry-run` (no device access); `--simulate` runs an in-memory model of the whole flow; hardware modes are `--probe [--ble]` (read-only — **verified on hardware**, fw 0.19.216), `--enter-boot`/`--exit-boot` (**verified on hardware** — full app→boot→app round-trip with verbatim `0xc0` header backup/restore on `SM01172411850`), `--commit-return` (committed-header write → trial-boot → copy2 seal — **not yet verified**), `--enter-dfu` (STM32 ROM bootloader via register `0xed` — **not yet verified**), and `--flash --yes` (full update incl. the `0xc4` AES stream — **writes the application firmware image, not yet verified**). Verified modes print a one-line notice; unverified modes print a large warning before touching the device — see the tool's README for the verification status and mode ladder. No file checksum exists or is needed — IL audit confirms SenselApp computes **no** file checksum/hash/signature (the only CRC code is PNG tooling and the BLE-module DFU path; analysis journal), and ECB with the fixed key is deterministic anyway. Integrity is the wire frame checksum plus the full-image `0xc4` readback byte-compare. The archive documents no official file size/checksum either, but size is proven transitively: the host patches `file.Length` into header bytes 24–27 and the production header records `0x000312a0` = 201,376 — so the official 0.19.216 `encrypted.sensel` is exactly 201,376 bytes.

## The main-firmware flash sequence (`SenselAppUpdate.FirmwareUpdate`)

The update is implemented with the variable-size register write primitive documented in [protocol.md](protocol.md) — 13-byte frame header, payload streamed in wire-level chunks, the `param` header field carrying the byte offset within the target flash region. IL-verified sequence:

1. **Open the device; slurp the file**: `FirmwareLocalUpdate` wraps the path in `FileStream`/`BinaryReader` and reads `stream.Length` bytes into the `file` field — the whole file, unvalidated.
2. **Write the pre-write flash header**: `WriteRegisterVS(0xc0 FLASH_HEADER, header_data, 0)` — a 36-byte header assembled from the second of two constant templates embedded in the app binary (both extracted, byte-exact):

   ```
   pre-write (uncommitted):  01 23 45 67  24 00 00 00  ff×16  00 00 00 00  ff ff ff ff  ff ff ff ff
   committed:                ed fe fe ca  24 00 00 00  ff×16  00 00 00 00  ff ff ff ff  ff ff ff ff
   ```

   Field decode: bytes 0–3 magic, bytes 4–7 = le32 **36** (the header's own length), bytes 8–23 reserved (`0xff`), bytes 24–27 patched during assembly with the **file length as le32**, bytes 28–35 `0xff`. The pre-write magic `01 23 45 67` (= u32 `0x67452301`) is **not** the boot-valid magic — writing it makes the next reset fall into factory/boot firmware instead of chain-booting the application. This is the host-side half of the app→boot transition: only boot firmware accepts `0xc4` writes (the application rejects them).
3. **Version gate → BLE pass → reset → reconnect**: after ~500 ms the app reads `GetFirmwareInfo` and branches on `fw_version_major`/`fw_version_minor`. Unless the device reports `major == 0 && minor <= 6` (boot/factory firmware — the extracted boot image's register defaults report `0.6.22`; i.e. already in update context), it calls `FirmwareUpdateBLE` (the BLE-module DFU pass described in [app.md](app.md#ble-module-update)), then **`WriteRegister(0xc8 FLASH_APP_RESET, [1])` — the host-initiated reset that drops the device into boot/factory firmware** (the pre-write header's invalid magic is what makes boot fall back rather than chain-boot). It then sleeps ~2 s and calls `mapper.WaitForReconnect`, waiting for the device to re-enumerate in boot context; on failure the update aborts (error state 4). Devices already reporting `major == 0 && minor <= 6` skip the BLE pass and reset entirely and go straight to streaming — the path for updating from factory mode.

Firmware-verified enumeration detail: the boot image carries its **own composite USB device** (config descriptor `0x0801efba` in `boot-factory.bin`) whose **device descriptor is byte-identical to the application's** (VID `0x2c2f`, PID `0x0003`, same string set, same runtime-generated iSerial from the chip UID) — the host cannot tell boot mode from app mode by USB identity, only by the reduced interface count (6 vs 7 — no gamepad HID) and by the firmware-version registers. The CDC data function is again "Sensel Dev Port" (IAD intf 0/1, EP02/EP82 bulk) — the register protocol continues over the same serial channel after re-enumeration. Full decode in [`../firmware/analysis/boot-tables.md`](../firmware/analysis/boot-tables.md).
4. **Stream the application image**: `VariableWriteLED(0xc4 FLASH_APP, file)` — chunks of **2048 bytes** via `WriteRegisterVS(0xc4, chunk, running_offset)`; progress is reported as bytes-written/total and mirrored onto the first 24 LEDs through register `0x80` (24-byte pattern, count = `24 * written / total`).
5. **Verify**: `ReadRegisterVS(0xc4 FLASH_APP, file.Length)` — reads back exactly `file.length` bytes into a fresh buffer and byte-compares the whole image against the host file; **any single mismatch aborts the update** (error state, device closed, no commit). Because `0xc4` is an encrypted view in boot firmware, this verifies ciphertext transport round-tripping. Wire detail (boot disassembly): boot implements only the autonomous `81 c4 00` chunk stream for window reads — the stream length is the header's `+0x18` app-size field gated on `magic != 0xffffffff`, so the pre-write header's size field determines the readback length; see [protocol.md](protocol.md) "Boot-image stream specifics".
6. **Write the committed flash header**: `WriteRegisterVS(0xc0, header_data, 0)` — the `ed fe fe ca` (= u32 `0xcafefeed`, the boot-valid magic) template, written only after verification passes.
7. **Reset:** `WriteRegister(0xc8 FLASH_APP_RESET, [1])` — a plain system reset in both images (boot write-engine entry special `0x08014454`, file `0x144a0` → reset helper `0x08013058`); the device reboots, the boot decision re-runs, sees the committed `0xcafefeed` header, trial-boots the new application once (writing validation copy 1), and the application seals copy 2 on successful startup. The device handle is then closed.

### The captured production header — the confirmed state

The live `0xc0` region extracted from a production Morph (firmware 0.19.216, `sensel-dump-flash --region header`, bit-exact across passes) is 52 bytes, of which the meaningful header is exactly the 36 bytes the length field promises (the trailing 16 bytes are adjacent unwritten `0xff` flash — random-access reads are not bounded by logical region sizes):

```
ed fe fe ca  24 00 00 00  ff×16  a0 12 03 00  ed fe fe ca  ed fe fe ca  | ff×16
```

It matches **neither** template verbatim — it is the post-update state plus the validation copies the boot/app firmware wrote afterward:

- bytes 24–27 = `0x000312a0` = **201,376 bytes** — the exact size of the firmware image that was flashed, confirming the field decode and the capture's consistency
- the `ed fe fe ca` magic appears at byte 0 **and repeated at +28 and +32** — byte 0 is the committed template's magic; +28/+32 are validation copy 1 (`+0x1c`) and copy 2 word 0 (`+0x20`), both `0xcafefeed` after a confirmed boot

The state machine is now fully accounted for:

| state | +0 magic | +0x1c/+0x20 | written by |
|---|---|---|---|
| update in progress | `01 23 45 67` | erased/`ff` | the app, before the image (forces boot firmware on reset) |
| host-verified, committed | `ed fe fe ca` | erased/`ff` | boot firmware, after `0xc4` readback verify |
| trial-booted once | `ed fe fe ca` | copy 1 = `ed fe fe ca`, copy 2 erased | boot image, when it finds copy 1 erased |
| **device-confirmed valid** | `ed fe fe ca` | `ed fe fe ca` both | application startup writes copy 2 after a successful boot |

The boot side is documented in [`../firmware/boot-factory.md`](../firmware/boot-factory.md). Boot accepts only header magic `ed fe fe ca` at `+0x00`; it does not recognize `01 23 45 67` as bootable — which is exactly what makes the pre-write header divert the device into factory firmware. If copy 1 is erased it trial-boots the application once after writing copy 1. Application startup then writes copy 2 (see [`../firmware/application.md`](../firmware/application.md#boot-confirmation-and-flash-writes)), making the image permanently valid. If the application fails before that write, the next boot falls back to factory firmware — anti-brick, not anti-rollback.

The same reset register `0xc8` finalizes overlay uploads (see [overlays.md](overlays.md)) — the variable-write path has already programmed flash, so the reset makes the new overlay content take effect on the next boot. It remains dangerous in context: resetting after a partial or corrupt flash write leaves that corruption in place.

## The production flash header — byte-exact layout

From the extracted dump (file `0x29000` = flash `0x08029000`):

```
+0x00  ed fe fe ca   magic (state: confirmed-valid)
+0x04  24 00 00 00   header length = 36 bytes
+0x08  ff...         (padding, never written)
+0x18  a0 12 03 00   application size = 201,376 bytes (le32)
+0x1c  ed fe fe ca   validation copy 1
+0x20  ed fe fe ca   validation copy 2
+0x24  ff...         end of header — everything after is empty flash
```

The gap from `0x29024` to the application base `0x2b000` (8,156 bytes) is entirely unwritten. In particular, validation copy 2 `+4` at `0x29024` is erased `0xffffffff`; boot never inspects it, although application startup oddly compares it against zero (see [`../firmware/application.md`](../firmware/application.md#boot-confirmation-and-flash-writes)). No hash or signature is stored adjacent to the header, and the boot image performs no cryptographic verification of the application; see [`../firmware/boot-factory.md`](../firmware/boot-factory.md).

Exhaustive reference scans of both images show the header page is touched in exactly six places: boot's chain-decision function reads `+0x00`/`+0x1c`/`+0x20` only (never `+0x18`, `+0x04`, or `+0x24`); each image's dynamic-length function reads `+0x18` exactly once, solely to size the autonomous `81 <reg> 00` stream read of region `0xc4` (and `+0x04` own-len for `0xc0` in boot); and the application seal writer touches `+0x20`. A wrong `+0x18` therefore cannot affect boot decisions or sealing — it only changes `0xc4` stream-read length.

## The memory map — full flash extraction (hardware-validated)

The complete 512KB flash (STM32-style layout, base `0x08000000`, 64KB RAM at `0x20000000`) extracted from a production Morph running 0.19.216:

| flash range | content |
|---|---|
| `0x08000000`–`0x0801ffff` | **boot/factory image** (128KB, sector-aligned) — vector table at flash base (SP `0x2000fff8`, reset `0x0801a7f5`); the device boots here. Detail: [`../firmware/boot-factory.md`](../firmware/boot-factory.md) |
| `0x08020000`+ | **calibration region** (`cali` magic) — per-device factory calibration data |
| `0x08028000`+ | **serial-info region** (`snv1` magic + ASCII serial, e.g. `SM01172411850`) |
| `0x0802b000`–`0x0805c29f` | **application image** — exactly 201,376 bytes, matching the size field in the `0xc0` header. Its tail `0x08057000`–`0x0805c29c` is the compiled-in data bank (mode descriptor table, factory overlay records, USB descriptors, GPIO pin descriptors, mode preset records — see `../firmware/analysis/data-tables.md` and `data-usage.md`). Detail: [`../firmware/application.md`](../firmware/application.md) |
| `0x0805c2a0`–`0x0806fff0` | **code cave — confirmed all-`0xff` in the fullflash extraction** (~79 KiB free for patched-in code); live `0xc5` reads above `0x08060000` remain session-unstable (`00` vs `ff` — both mean unwritten) |
| `0x08070000`–`0x0807ffff` | **overlay region** (the `0xc5` window base; 17,408 bytes used — the window's declared `0x15000` bound overshoots the 512KB flash end by `0x5000`, nominal only) |

Notable structural facts: the application image base `0x2b000` is *not* sector-aligned (the update erases whole sectors around it); vector-table scan of the image shows additional vector-table-like patterns inside the application span — the firmware uses multiple vector tables (probably relocates for the boot chain). The carved artifacts, hashes, and metadata live in `../firmware/`.

## The BLE module update (`SenselAppUpdateBLE`)

The Morph's BLE module (never productized, normally dormant) is a Nordic Semiconductor chip updated with the **legacy Nordic serial DFU protocol**. The method inventory is the standard Nordic DFU state machine: `initPacket` / `sendInitPacket` (the init packet with device requirements), `sendStartDfu`, `bleSendFirmware` (the image transfer), plus `calcCrc16` (CRC-16-CCITT framing integrity) and SLIP encoding helpers (`slipEncodeEscChars` — standard SLIP: `0xc0` end / `0xdb` escape, `0xc0`→`0xdb 0xdc`, `0xdb`→`0xdb 0xdd`, payload bytes regrouped four at a time per `slipPartsToFourBytes`).

The Morph-side transport for the tunneled DFU traffic is the BLE register family on USART2 (115200 8N1, DMA, 144-byte RX ring — the full wire protocol is in [hardware.md](hardware.md#ble-module--nordic-nrf51822)):

1. write `0xb5` `BLE_DFU` — firmware-side this emits **no UART frame**: the write-engine special tail-calls `0x0803861c`, a ~300 ms GPIO strobe on PD2 (GPIOD `0x48000c00`) that resets/enters the module's DFU mode;
2. write SLIP-encoded DFU packets to `0xb6` `BLE_FIRMWARE` — the extended-write handler streams the payload bytes raw to USART2 via `0x08038398` (byte-at-a-time with status polling), waits for >5 bytes in the 144-byte RX ring, reads a 6-byte module reply, and forwards it verbatim into the host response — the end-to-end match for SenselApp's `WriteRegisterVSBLE(0xb6, …, response6)` SLIP decode;
3. `BLE_ACTIVATE_FIRMWARE` (`0xb7`-family, see [registers.md](registers.md)) presumably activates the transferred image, mirroring Nordic's two-stage apply — note the analyzed SenselApp build has no `0xb7` call site, so activation is module/firmware-side completion after the DFU stop packet [IL, see app.md](app.md#ble-module-update).

Normal (non-DFU) BLE traffic uses the same link: register queries are `0x81 <reg>` (helper `0x08038420`; `0xb0`/`0xb1` return 1-byte versions, `0xb9` returns a 4-byte serial), framed commands are `{0x01, 0xb2, cmd, len, payload…, 0x00}` (`0x080383e0`) or `{0x01, cmd, len, payload…, tail}` (`0x08038444`), and the raw tunnel `0x08038398` also serves `0xb9` writes. The `{0x01, 0xb2, …}` frames carry **live sensor data**, not just control: cmd1 = 8-byte HID report staging buffer (`0x200013d4`), cmd2 = 19-byte USB HID EP3 report buffer (`0x2000c6fc`), cmd3 = ≤64-byte chunks drained from the USB-MIDI IN ring `0x2000c5dc` (EP `0x84`) — the BLE module mirrors the HID report and the full MIDI output stream — all gated by BLE claim flag `0x200013c1`, set on `0xb3` write success and managed by the TIM7 autonomous handshake/pump (`0x080386b0`). Module→host frames need no dedicated parser: the transport dispatcher `0x0802ff8c` polls USART2 (channel 1) alongside the other serial channels and feeds `{0x01,0xb2,…}` module frames into the same command parser, where they land as writes to register `0xb2` (`BLE_EVENT`). There is no AT command set, no HCI, and no SLIP framing on the live module link — SLIP exists only inside the `0xb6` DFU payload tunnel. Hardware evidence for the module identity is in [hardware.md](hardware.md).

## DFU-mode registers

`0xd1` `DEVICE_FW_MODE` is a **read-only status flag** (firmware nibble-0 entry; host writes are rejected with status 3) reporting the application/DFU personality — it does not switch anything itself, and no firmware code reads it back. The actual mode transitions are firmware-internal plus `0xed` `DFU_RESET`, which arms the reset-to-bootloader path (`0xdeadbeef` → AIRCR SYSRESETREQ after comms idle). Neither is written anywhere in the normal update flow above (which performs the update in-application via the flash registers); they belong to the recovery path. **Never write either.**
