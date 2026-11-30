# SenselApp device interactions

This document consolidates what is known about how the official **SenselApp** talks to a Sensel Morph. The primary evidence is IL-level analysis of the April 2019 Unity/Mono build (`Assembly-CSharp.dll`), cross-checked against firmware disassembly and hardware behavior. It describes the application host, not the public `sensel.h` library — the app has its own device and mapper classes and register primitives.

Confidence markers used below:

- **[IL]** — proven from SenselApp method bodies or call sites.
- **[FW]** — confirmed by firmware disassembly.
- **[HW]** — observed on real hardware.
- **[I]** — inferred from names, structure, or related evidence; not independently proven.

The wire-level register protocol is documented in [protocol.md](protocol.md), the complete register map in [registers.md](registers.md), the overlay flash format in [overlays.md](overlays.md), and the update process in [firmware.md](firmware.md). This file is the app-side index to those details.

## Host-side classes and transport

Known SenselApp entry points and classes include:

- `SenselDevice` — low-level serial transport and frame pump. It owns the register primitives (`ReadRegister`, `ReadRegisterVS`, `WriteRegister`, `WriteRegisterVS`, plus the BLE variants), device enumeration/open/close, scan control, decompression setup, and the background frame queue described below.
- `SenselApp.SenselVisualizer` — Unity consumer that opens a device for visualization, sets frame content, starts scanning, and drains the frame queue into mesh geometry.
- The mapper/map layer (`SenselAppMapper` and related map classes) — device enumeration, open/close, reconnect handling (`mapper.WaitForReconnect`), and overlay flash operations (`FlashMap`, `ReadOverlays`, `ReadMap`, `ClearMaps`).
- `SenselAppUpdate` — main firmware update flow (`FirmwareLocalUpdate`, `FirmwareUpdate`, `VariableWriteLED`) and its BLE-module pass (`FirmwareUpdateBLE`).
- `SenselAppUpdateBLE` — legacy Nordic serial DFU implementation used by that pass.
- `SenselRegisterMap` — the app's register-name/address enum; it contains many registers Sensel never documented publicly.

The app uses the Morph's USB CDC "Sensel Dev Port" serial personality — the same register protocol described in [protocol.md](protocol.md). It does not configure the device's seven USB interfaces; those are fixed by the device descriptor. Register `0xd4` `DEVICE_SERIAL_BLOCK` is also never written by the app, so the device's existing serial-block configuration remains in effect.

For variable-size reads, the app uses the 11-byte random-access form:

```text
host -> device: 81 <reg> 08 <chunksize_le32> <offset_le32>
device -> host: 03 <reg> 00 <lenword_le16> <payload> <chk8>
host -> device: 01                                             (after each chunk)
```

SenselApp requests 32-byte chunks in this mode **[IL]**. The device caps each response at 128 bytes and requires the single `0x01` byte after each consumed chunk; without it, subsequent requests are ignored. For variable-size writes, the app uses the 9- or 13-byte header forms documented in [protocol.md](protocol.md), waits for the `07 <reg>` acknowledgements, and uses the offset form when writing at a nonzero flash-region offset.

## Frame streaming path

Frame data does not go through the generic register primitives. `Sensel.SenselDevice` owns a dedicated poll path **[IL]**:

- `OpenDeviceByID` opens the `SerialPort` stored in `SenselDevice.devices`, reads `_GetFirmwareInfo` (`0x06`, 9 bytes) and `_GetSensorInfo` (`0x40`, `0x12`, `0x10`, `0x14`, `0x18`), allocates `forces[num_rows*num_cols]`, creates the reusable `SenselFrame`, reads `0x1c` `COMPRESSION_METADATA` with `_ReadRegisterVS`, and initializes `SenselDecompress`.
- `SenselApp.SenselVisualizer.Open` gets the device by ID, calls `SetFrameContent(1)`, then `StartScanning`. `SetFrameContent` writes one byte to `0x24`; `SendStartScan` writes `1` to `0x25` under `CommLock`; `StartScanThread` starts `DevicePollThread`.
- Each poll iteration locks `CommLock`, calls `_ReadSensor`, drains `num_buffered_frames` through `_GetFrame`, and enqueues the frame object into `_frame_queue` (cap 1000; overflow logs "Frame dropped. Queue full"). `NotifyFrameAvailable` pulses `syncPrimitive`; `GetNumAvailableFrames` returns the queue count, `GetNextFrame` dequeues, and `WaitForFrame` waits up to 100 ms.
- `_ReadSensor` writes the size-0 read command `81 26 00` (`0x26` `SCAN_READ_FRAME`) directly to the port, consumes the `03 26 00 <len_le16>` response header, reads the payload byte-by-byte, consumes the trailing checksum, then runs `decompressForces(payload, 6, out consumed)` and `SenselDecompress.senselDecompressFrame` → `upsamplePressureMap2` into `frame.Forces`.
- `SenselVisualizer.Update` drains the queue every Unity update, copies `frame.Forces` into its `forces[]` mesh array, and maps force to vertex height/UV. This path only fills the pressure force array; contacts, labels, and accelerometer data are not populated by `_ReadSensor` in this build.

## Device enumeration and app polling

`SenselDevice.GetDeviceList` tries `Directory.GetFiles("/dev", "tty.usb*")`, falling back to `ttyA*` when the first glob is empty. For each candidate it opens `SerialPort(path, 115200)` with 500 ms read/write timeouts, reads register `0x00` size 6, and requires all six bytes to match `sensel_magic` (`53 33 4e 53 33 31`, "S3NS31"). Matches are added to the static `devices` stack; the app then reads register `0x0f` with `_ReadRegisterVS` into a 32-byte `serial_num` buffer and stores the call's return value in `serial_num[0]` **[IL]**.

`SenselAppDevices.CheckSenselAppDevices` is the app's device thread. When the joystick count changes it clears state, calls `GetDeviceList`, sleeps 1 s, re-reads `num_devices`, allocates per-device firmware/overlay/battery/settings arrays, initializes `morph_settings` from `default_settings`, then for each device opens it, reads firmware info, battery (`0x71`), and — for firmware ≥ 0.17 — the `0xf2` hall signature and `ReadOverlays`, then closes it **[IL]**. `WaitForReconnect` polls for up to 30 × 1 s waiting for device/joystick counts to match; `WaitForUnlock` waits up to 50 × 200 ms for the scan lock to clear.

## Normal-operation register inventory

Call-site analysis of all 1,948 app method bodies traced every call to the app's register read/write primitives. This is the complete inventory of registers the app touches in normal operation **[IL]**.

### Reads

| Register(s) | Purpose |
|---|---|
| `0x00` `MAGIC`, `0x06` `FW_VERSION_PROTOCOL` | device-present probe during enumeration |
| `0x0f` `DEVICE_SERIAL_NUMBER` (VS) | device identification |
| `0x06`–`0x0b` firmware version block | firmware information and update gating |
| `0x10`, `0x12`, `0x14`, `0x18` | sensor geometry: columns, rows, active-area width/height |
| `0x40` `CONTACTS_MAX_COUNT` | contact capacity |
| `0x1c` `COMPRESSION_METADATA` (VS) | decompression setup at device open |
| `0x23`, `0x24`, `0x28`, `0x41` | scan/contact settings getters for UI state |
| `0x26` `SCAN_READ_FRAME` (size-0 read) | compressed frame payload; dedicated path, see above |
| `0x82`, `0x84` | LED element size and LED count limits |
| `0x71` `BATTERY_PERCENTAGE` | battery display in the device poll loop |
| `0xf2` `HALL_EFFECT_STATUS` | overlay-signature poll, firmware ≥ 0.17 only |

### Writes

Exactly seven registers are written during normal operation:

| Register | Purpose |
|---|---|
| `0x23` `SCAN_DETAIL_CONTROL` | scan detail: high / medium / low |
| `0x24` `FRAME_CONTENT_CONTROL` | frame-content bitmask |
| `0x25` `SCAN_ENABLED` | start/stop scanning |
| `0x41` `CONTACTS_ENABLE_BLOB_MERGE` | contact blob merging |
| `0x4b` `CONTACTS_MASK` | optional contact fields |
| `0xe0` `SOFT_RESET` | soft reset |
| `0x80` `LED_BRIGHTNESS` (VS) | LED-strip brightness |

This inventory covers the app's register read/write primitives plus the dedicated size-0 `0x26` frame read. It is not proof that the app never streams frames; the frame path is documented separately above and only populates the pressure force array.

### Registers the app never touches in normal operation

The following families have zero call sites in the analyzed app:

- pressure-map and signal-conditioning registers (`0x30`–`0x33`, `0x3b`);
- position/force filters (`0x34`–`0x37`);
- contacts thresholds and tuning (`0x42`–`0x4a`, `0x4c`–`0x4e`, `0x55`);
- the entire PTP tuning family (`0x38`–`0x3a`, `0x90`–`0x96`);
- baseline registers (`0x50`, `0x51`–`0x52`, `0x53`–`0x54`, `0x56`–`0x57`);
- accelerometer, battery-status/voltage, power-button, speaker, haptics, and factory self-test registers;
- unit-shift registers (`0xa0`–`0xa4`).

Those values are factory-configured or managed through overlay/flash machinery rather than normal app settings.

## Overlay detection, maps, and device settings

### Overlay signature

The app reads `0xf2` `HALL_EFFECT_STATUS` in its device poll loop on firmware ≥ 0.17 **[IL]**. Firmware-side, this is a cached 16-bit digital signature from the SPI3 GPIO expander: `GPIOA | GPIOB<<8`. The low byte identifies the member/layout variant and the high byte identifies the product family; the app's `OVERLAY_REGS` table is the host-side mirror of the same signatures **[FW]**.

The device itself selects the overlay mode from that signature. The app does not write a mode-select register; it reads the signature for display/detection state while firmware performs mode selection and hot-swap handling.

`OVERLAY_REGS` is a 10×2 byte table indexed by the app's overlay-list position. The observed pairs are **[IL]**:

| Index | Overlay | `(low, high)` |
|---:|---|---|
| 0 | No Overlay | `00 00` |
| 1 | Piano | `02 34` |
| 2 | Music Production | `04 38` |
| 3 | Drum Pad | `04 34` |
| 4 | Buchla Thunder | `04 32` |
| 5 | Innovator's | `01 38` |
| 6 | QWERTY Keyboard | `02 38` |
| 7 | Gaming | `01 32` |
| 8 | Video Editing | `02 32` |
| 9 | Art | `01 34` |

`CheckSenselAppDevices` reads `0xf2` as two bytes and stores the matching index in `overlay_id`; firmware `< 0.17` (`major == 0 && minor < 17`) skips the hall/overlay read entirely **[IL]**.

### Reading overlays

`ReadOverlays` allocates 17,408 bytes and calls `ReadRegisterVS(0xc5, buffer)` **[IL]**. Presence bytes in the directory header select which fixed slots are parsed; any value other than `0xff` creates the corresponding `SenselAppMapData` object and calls `ReadMap` at that byte offset:

| Presence-byte offset | Slot type |
|---:|---|
| 12 | `SenselAppKeyboard` (QWERTY Keyboard) |
| 16 | `SenselAppPiano` |
| 20 | `SenselAppMusicProduction` |
| 24 | `SenselAppDrumpad` |
| 28 | `SenselAppArt` |
| 32 | `SenselAppGame` |
| 40 | `SenselAppVideo` (Video Editing) |
| 44 | `SenselAppInnovator` ("Innovator's") |
| 48 | `SenselAppNoOverlay` (No Overlay) |
| 52 | `SenselAppBuchla` (Buchla Thunder) |

Offset 36 is the presence byte for the device-settings block, not a contact-map overlay. When set, the app reads a version byte at `0x1c00`, skips a 4-byte header, validates `MAP_VERSION_START <= version <= MAP_VERSION_END`, and copies `default_settings.Length` (9) bytes into `morph_settings[device, :]`. In this build `MAP_VERSION_START` and `MAP_VERSION_END` are both 19 **[IL]**.

`ReadMap(buffer, slot_offset, map)` computes `offset = (slot_offset - 8) << 8`, except for `Innovator's` and `Buchla Thunder`, where `offset = slot_offset << 8`. It reads a version byte at `offset`, advances by 4, accepts only version 19, then fills `values[i][j]` and `led[i][j]` one byte per cell; for `Innovator's` it skips 8 additional bytes per row **[IL]**. The user-level interchange format is the text `.senselmap` format documented in [overlays.md](overlays.md).

### Writing overlays

`SenselAppMapper.FlashMap` uses this sequence **[IL]**:

1. Read the first 96 bytes of `0xc5` and merge them into the header template, preserving directory entries for overlays already stored on the device.
2. Write the overlay map data with `WriteRegisterVS(0xc5, map_data, param)`, where `param` is the byte offset of the slot's data page (`page × 256`).
3. Write the 96-byte header with `WriteRegisterVS(0xc5, header, 0)` — deliberately **after** the map data, so an interrupted upload leaves an invalid header rather than a half-written valid image.
4. Write `1` to `0xc8` `FLASH_APP_RESET`.
5. Close the device and wait about 2 seconds for re-enumeration; the new overlay state is then active.

`ClearMaps` erases overlays by writing 512 `0xff` bytes at offset 0, followed by the same reset **[IL/HW]**.

Important correction to older descriptions: `0xc8` is a plain system reset in both firmware images. The variable-write path programs flash immediately; there is no staged commit that `0xc8` applies. The reset simply makes the already-written flash content take effect on the next boot **[FW]**.

### Device settings slot

The "Morph" slot is not a contact map. It stores nine device-setting bytes inside the same overlay region. `default_settings` is the 9-byte blob `00 00 01 0f 01 01 01 20 00`; `morph_settings` is a `byte[num_devices,9]` array initialized from it and updated by the Morph inspector **[IL]**. `SenselAppMorphEvent.SetValues` and its change callbacks map the bytes as follows:

| Byte | Meaning |
|---:|---|
| 0 | OS dropdown value |
| 1 | keyboard layout dropdown value |
| 2 | MPE start channel |
| 3 | MPE end channel |
| 4 | absolute X mode toggle (0/1) |
| 5 | absolute Y mode toggle (0/1) |
| 6 | low nibble preserved; high nibble = round dropdown value (`round << 4`) |
| 7 | low nibble = range dropdown value; bit 4 (`0x10`) = range enabled; bit 5 (`0x20`) = LED strip toggle; other high bits preserved |
| 8 | low-power toggle (0/1) |

`SenselAppBottomPanel.SetTitle` reads the nine bytes and calls `SetValues` in the order `[0,2,3,1,4,5,6,7,8]`. When flashing the `Morph` slot, `SenselAppMapper.FlashMap` writes `MAP_VERSION_END,0,0,0` followed by the nine `morph_settings` bytes for `current_morph`; other overlays serialize their map values/LED/strings instead **[IL]**. Firmware consumes selected bytes for runtime configuration; see [overlays.md](overlays.md) and [`../firmware/overlays.md`](../firmware/overlays.md).

## Main firmware update

### Firmware acquisition

`DownloadFirmware` fetches firmware over plain HTTP from release, firmware, or internal channels, selected by marker files in the app's persistent-data directory. Version files are C headers parsed for `VERSION_MAJOR`/`VERSION_MINOR`/`VERSION_BUILD` and compared with the device's `0x06`–`0x0b` version registers. A local file with a `.sensel` extension can also be flashed through the UI. Distribution details and the dead-URL status are in [firmware.md](firmware.md).

### `.sensel` file format

The app treats `.sensel` as opaque ciphertext:

- `FirmwareLocalUpdate` reads the entire file into memory.
- `FirmwareUpdate` never inspects the file contents; it uses only `file.Length`.
- The format is raw AES-256-ECB ciphertext of the application image, with no container, magic, MAC, signature, or embedded checksum **[IL/FW]**.
- The only file-level length signal is `file.Length`, patched as little-endian into bytes 24–27 of the `0xc0` header template.
- IL audit found no checksum/hash/signature verification in SenselApp; integrity rests on wire checksums, the full-image `0xc4` readback compare, and the boot trial-boot/seal mechanism **[IL]**.

### IL-verified update sequence

`SenselAppUpdate.FirmwareUpdate` performs the following sequence **[IL/FW]**:

1. Open the device and slurp the `.sensel` file.
2. Write the pre-write `0xc0` header with `WriteRegisterVS(0xc0, header_data, 0)`:

   ```text
   01 23 45 67  24 00 00 00  ff×16  <file_length_le32>  ff×8
   ```

   The magic `01 23 45 67` is intentionally not boot-valid; the next reset falls into boot/factory firmware.
3. Sleep about 500 ms, read `GetFirmwareInfo`, and apply the version gate. The reset path is taken unless the device already reports boot/factory firmware (`major == 0 && minor <= 6`). The gate condition is therefore `major > 0` or `major == 0 && minor > 6`.
4. Unless already in boot context, call `FirmwareUpdateBLE`, write `1` to `0xc8` `FLASH_APP_RESET`, sleep about 2 seconds, call `mapper.WaitForReconnect`, sleep about 3 seconds, and recreate the device handle. Failure to reconnect aborts the update.
5. Stream the application image with `VariableWriteLED(0xc4, file)`: logical chunks of 2,048 bytes are sent with `WriteRegisterVS(0xc4, chunk, running_offset)`. Progress is mirrored onto the first 24 LEDs through register `0x80`.
6. Verify by calling `ReadRegisterVS(0xc4, file.Length)` and byte-comparing the entire returned image against the host file. Any mismatch aborts the update before the committed header is written.
7. Write the committed `0xc0` header with `WriteRegisterVS(0xc0, header_data, 0)`:

   ```text
   ed fe fe ca  24 00 00 00  ff×16  <file_length_le32>  ff×8
   ```

8. Write `1` to `0xc8` `FLASH_APP_RESET` and close the device. The device resets, boot sees the committed `0xcafefeed` magic, trial-boots the new application once, and application startup seals the validation copies.

Because `0xc4` is an encrypted view in boot firmware, step 6 verifies ciphertext transport round-tripping, not plaintext correctness. A corrupted ciphertext block can still pass that compare; the boot trial-boot/seal mechanism is the final anti-brick protection.

Full header-state details and the boot-side state machine are in [firmware.md](firmware.md) and [`../firmware/analysis/boot-update-state-machine.md`](../firmware/analysis/boot-update-state-machine.md).

## BLE module update

`FirmwareUpdateBLE` implements the legacy Nordic serial DFU protocol for the Morph's dormant BLE module **[IL]**. `SenselAppUpdate.FirmwareUpdateBLE` constructs `SenselAppUpdateBLE`, sets update state, calls `bleSetDFU(fileBLE)`, then `bleSendFirmware(fileBLE)`, and finally sets BLE progress to 1.0. The method inventory includes `initPacket`, `sendInitPacket`, `sendStartDfu`, `bleSendFirmware`, `calcCrc16` (CRC-16-CCITT), and SLIP encode/decode helpers.

The Morph-side transport is **[IL]**:

1. `sendStartDfu(file.Length)` writes `1` to `0xb5` `BLE_DFU` through `WriteRegisterBLE` (fire-and-forget; no acknowledgement read), sleeps 1 s, sends a 20-byte DFU start packet through `sendPacket`, and sleeps another 1 s. The packet has type byte `3` (`DFU_START_PACKET`), update-mode byte `4` (`DFU_UPDATE_MODE_APP`) at offset 4, and the firmware length as little-endian bytes at offsets 16–19.
2. `bleSetDFU` computes `crc = calcCrc16(file, 0xffff)` and calls `sendInitPacket(crc)`. `sendInitPacket` sends the 20-byte init template with type byte `1` (`DFU_INIT_PACKET`) and the CRC-16 at offsets 16–17, then sleeps 1 s.
3. `bleSendFirmware` splits the file into 512-byte chunks, wraps each in a packet with type byte `4` (`DFU_DATA_PACKET`), and sends every packet through `sendPacket`, updating progress as `i/count`. It finishes by sending a packet with type byte `5` (`DFU_STOP_DATA_PACKET`).
4. `sendPacket` writes each `HciPacket.data` through `WriteRegisterVSBLE(0xb6, data, 0, response6)`, SLIP-decodes the 6-byte response, and checks the embedded sequence number; it retries failed transmissions and logs "Three failed tx attempts encountered on packet" after repeated failures. `initPacket` assigns `sequence = (sequence + 1) % 8`, prepends the four packed header bytes, appends the payload CRC-16, SLIP-encodes the result, and frames it with `0xc0` delimiters.

IL audit found **no call site that writes `0xb7` `BLE_ACTIVATE_FIRMWARE`** in this build; activation is therefore not performed by an explicit app register write and is best treated as module/firmware-side completion after the init/data/stop sequence. The register enum still contains `BLE_ACTIVATE_FIRMWARE` and `BLE_ADVERTISING_SERIAL`, but they are unused by `SenselAppUpdateBLE`.

The init packet template embedded in the app is the classic legacy-DFU format and is consistent with an nRF51-era module; the nRF51822 identity remains inferred rather than firmware-confirmed. Details are in [firmware.md](firmware.md) and [hardware.md](hardware.md).

**Firmware-side verification [FW]**: the app-side sequence above matches the device decode instruction-for-instruction — `0xb5` is a ~300 ms PD2 GPIO strobe (no UART frame), `0xb6` streams payload bytes raw to USART2 and returns a 6-byte module reply verbatim in the host response (the `response6` buffer), and there is no `0xb7` write anywhere. The same USART2 link also carries live (non-DFU) traffic the app never touches: `{0x01,0xb2,cmd,…}` frames mirroring the HID report (8-byte staging `0x200013d4`, 19-byte EP3 buffer `0x2000c6fc`) and the USB-MIDI IN ring `0x2000c5dc` (≤64-byte chunks), all gated by firmware claim flag `0x200013c1` and driven by a TIM7 autonomous pair/poll/reset handshake; module→host frames land as writes to `0xb2` `BLE_EVENT` via the shared transport dispatcher `0x0802ff8c`. App-side call-site inventory **[IL, `sensel-app-il.py calls` full-body scan]**: the only callers of `WriteRegisterBLE`/`_WriteRegisterBLE`/`WriteRegisterVSBLE`/`_WriteRegisterVSBLE` are inside `SenselAppUpdateBLE` (`sendPacket`→`WriteRegisterVSBLE(0xb6)`, `sendStartDfu`→`WriteRegisterBLE(0xb5)`); the app never reads `0xb0`/`0xb1`/`0xb9`, writes `0xb3`/`0xb4`/`0xb8`, or polls `0xb2` — all normal-operation BLE traffic is autonomous on the device.

The file-extension gate is important: `.sensel` routes to the main firmware path, while other update files route to the BLE-module path.

## What SenselApp does not do

The negative results are as important as the register inventory:

- It never writes `0xd1` `DEVICE_FW_MODE`, `0xed` `DFU_RESET`, or `0xd3` `DEVICE_DIGITIZER_MAC`; those belong to recovery/factory paths.
- It never writes `0xc9` `FLASH_READ_PROTECT`; the `0xaa` arm of that register can mass-erase flash.
- It never writes the calibration/factory/statistics flash windows `0xc1`, `0xc2`, `0xc3`, or `0xc6`; `0xc7` `FLASH_FACTORY_APP` is not part of the documented app update path and is effectively disabled through the normal size-checked interface.
- It does not write tuning registers; factory values are preserved.
- It does not read or write `0xd0` `DEVICE_OPEN` in the analyzed register-primitive call sites.
- It does not write `0xd4` `DEVICE_SERIAL_BLOCK`.
- It does not configure USB interfaces or USB personality selection.
- It does not checksum, hash, or cryptographically verify `.sensel` files.
- It does not write `0xc4` while the application firmware is running; the update first transitions into boot/factory firmware, the only context that accepts `0xc4` writes.

## Operational implications

- Treat `0xc5` overlay writes and `0xc0`/`0xc4` firmware writes as dangerous flash operations. The app uses them only inside the sequences above; do not generalize them into arbitrary register writes.
- `0xc8` is a reset, not a commit. It is safe only after the intended flash writes have completed successfully.
- Overlay uploads preserve other slots by read-modify-writing the 96-byte directory header. Backup the full `0xc5` region before replacing maps.
- Firmware updates rely on re-enumeration. `mapper.WaitForReconnect` is part of the proven flow; host tools should expect the device to disappear and return as a boot-context device.
- The analyzed app is the April 2019 build. Later SenselApp releases may differ, and firmware-version differences can change register behavior.
- For any reimplementation, follow the host-side write guards in [protocol.md](protocol.md#host-side-write-guards-must): the firmware's flash write path has incomplete bounds and page-crossing checks.

## Remaining unknowns

- SenselApp's general serial retry/timeout policy is only partially mapped: enumeration uses 500 ms timeouts, reconnect waits are fixed polls, and the BLE packet path retries SLIP ACKs, but there is no unified retry policy for ordinary register traffic; frame-poll exceptions close the device rather than retrying.
- `ReadMap`'s binary layout is now IL-mapped for the built-in overlays, but the complete `.senselmap` text upgrade/migration paths (`SenselAppMap.UpgradeValues`, `CheckVersion`) are not exhaustively recorded.
- Firmware-side consumption of the nine Morph settings bytes is now mapped at the register-file level (bytes land at `0x200002f8` via `0x08038bdc`; see `firmware/overlays.md`): `[2],[3]`→XY-range pair, `[4]`→`0x20000231`, `[5]`→`0x20000254`+aftertouch reset, `[6]` hi-nibble→`0x2000140a`, `[7]` bitfield→curve index+flag, `[8]`→GPIOB pin13 at boot; `[0],[1]` unread by firmware. Human-facing parameter names for the mapped bytes remain host-side.
- BLE activation has no app-side `0xb7` write in this build; the exact module/firmware-side completion condition after the DFU stop packet remains inferred.
