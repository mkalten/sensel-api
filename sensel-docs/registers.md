# Sensel Morph Register Reference

This document is the consolidated reference for every register known in the Sensel Morph firmware, combining three sources:

1. **The official Sensel API** (`sensel-lib/src/sensel_register_map.h` and the upstream SDK) — register addresses and sizes that Sensel shipped in code.
2. **The Sensel-Morph-Liberation project** — community reverse-engineering measured against real hardware, including framing, defaults, and observed behavior (see [protocol.md](protocol.md) for the wire protocol itself).
3. **The official SenselApp** (April 2019 Unity/Mono build) — the application's `SenselRegisterMap` enum contains 121 register names with addresses, including many registers Sensel never documented publicly. Call-site analysis of all 1,948 method bodies traced every call to the app's register read/write primitives, establishing exactly which registers the application software actually uses (see "What the SenselApp reads and writes" below).

Registers are byte-wide addresses in the Morph's serial register protocol. Multi-byte values are little-endian unless noted.

## Confidence legend

- **[API]** — shipped in the official library, semantics documented or implemented.
- **[HW]** — verified on real Morph hardware during the library modernization (firmware 0.19.216).
- **[APP]** — name and address extracted from the SenselApp binary; size and semantics *inferred from the name only, not verified*. Treat as unknown until measured.
- **[LIB]** — measured/documented by the Sensel-Morph-Liberation project.
- **[FW]** — established from firmware disassembly.

## Danger zones — read this first

**Do not write to any register in the ranges below. Writing them can erase calibration, overwrite firmware, or leave the device in a boot mode with no serial interface to recover through.**

| Range | Registers | Risk |
|---|---|---|
| `0xc0`–`0xc9` | `FLASH_*` | direct flash memory access: factory calibration, overlay storage, read-protection. **Writing can permanently erase factory calibration.** |
| `0xd1` | `DEVICE_FW_MODE` | firmware *mode* flag (application vs. DFU/bootloader). **Read-only in both firmware images** (nibble-0 table entries) — the mode is set by firmware-internal paths, not host writes; never referenced in the SenselApp binary, so it belongs to a recovery/factory path. Not a USB-interface control — no such control exists. |
| `0xed` | `DFU_RESET` | **proven bootloader entry**: writing value `1` arms a post-reply reset that stores `0xdeadbeef` at the top of SRAM and resets; early boot code then jumps into the STM32F3 ROM system-memory bootloader — the device re-enumerates as an ST DFU/UART bootloader, not as a Morph. Never referenced anywhere in the SenselApp binary. |
| `0xb0`–`0xb9` | `BLE_*` | Bluetooth module control including `BLE_DFU` (firmware update of the BLE module). The Morph's BLE hardware is normally dormant; the USART2 wire protocol is firmware-decoded — see the Bluetooth section below. |
| `0xd3` | `DEVICE_DIGITIZER_MAC` | writable u8 flag (file `0x88`); despite the name, firmware semantics = async contact-event frame enable — latched to `0x2000140b`, consumed by emitter `0x803d924` to stamp contact records TT `0x09` vs `0x03`. Unused in SenselApp. |

**Reading** `0xc5` is routine and tooling-supported (`sensel-tools/dump-flash`); reading `0xc0` is verified working. Reading `0xc4`/`0xc7` directly is blocked in the application firmware's normal command mode — but the protection is **command-scoped only**: the random-access read primitive's unchecked wrapping offsets make the entire flash readable through window `0xc5` (hardware-verified — the full 512KB has been extracted; see [firmware.md](firmware.md)). Boot firmware exposes `0xc4` as an AES-encrypted view for the update readback path. The calibration (`0xc1`), serial-info (`0xc2`), and metadata (`0xc3`/`0xc6`) regions are all readable — `sensel-tools/dump-flash` exposes them as targeted regions (`cali`/`serial`/`meta-a`/`meta-b`) and they carve byte-identical to the fullflash extraction. The flash region is how the SenselApp writes overlay maps and firmware — it is documented here for completeness and as a warning, not as an invitation.

## Complete register map

Sorted by address. Sizes are byte counts where known; "?" means unverified. Access is R/W as implemented by the official API or inferred from use; "?" means unverified.

### Device identity and firmware information

| Addr | Name | Size | Access | Observed / default | Notes |
|---|---:|---:|---|---|---|
| `0x00` | `MAGIC` | 6 | R | `S3NS31` | [API][HW][LIB] device-present probe; the library scans for this |
| `0x06` | `FW_VERSION_PROTOCOL` | 1 | R | `1` | [API][LIB] |
| `0x07` | `FW_VERSION_MAJOR` | 1 | R | `0` | [API][LIB] |
| `0x08` | `FW_VERSION_MINOR` | 1 | R | `19` (0.19.216 measured; Liberation saw 0.16.78) | [API][HW][LIB] |
| `0x09` | `FW_VERSION_BUILD` | 2 | R | `216` measured | [API][HW] |
| `0x0b` | `FW_VERSION_RELEASE` | 1 | R | `1` | [API][LIB] |
| `0x0c` | `DEVICE_ID` | 2 | R | `3` | [API][LIB] |
| `0x0e` | `DEVICE_REVISION` | 1 | R | `1` | [API][LIB] |
| `0x0f` | `DEVICE_SERIAL_NUMBER` | VS | R | 16-byte register | [API][LIB] VS reads must request the full register size |
| `0x10` | `SENSOR_NUM_COLS` | 2 | R | `185` | [API][HW][LIB] |
| `0x12` | `SENSOR_NUM_ROWS` | 2 | R | `105` | [API][HW][LIB] |
| `0x14` | `SENSOR_ACTIVE_AREA_WIDTH_UM` | 4 | R | `230000` µm = 230 mm | [API][HW][LIB] little-endian `70 82 03 00` |
| `0x18` | `SENSOR_ACTIVE_AREA_HEIGHT_UM` | 4 | R | `130000` µm = 130 mm | [API][HW][LIB] little-endian `d0 fb 01 00` |
| `0x1c` | `COMPRESSION_METADATA` | 6 | R | — | [APP][HW] pressure-frame compression header: format version major/minor, active coarse columns/rows, column/row interpolation factors; see notes.md and [sensel_decompress.md](sensel_decompress.md) |
| `0xd2` | `DEVICE_UID` | 12 | R | — | [APP][FW] unique chip ID — nibble-3 read special replies `0c` + 12 bytes from a literal-pool buffer (`0x0802f2de`); never used by the app. Untested |

### Scan control

| Addr | Name | Size | Access | Observed / default | Notes |
|---|---:|---:|---|---|---|
| `0x20` | `SCAN_FRAME_RATE` | 2 | R/W | `2000` | [API][LIB] factory default **125** (decompile-verified defaults block); rewritten per-mode by the descriptor config tail {125,300,250,2000} and by `calibration_apply` — the observed value is mode/calibration dependent |
| `0x22` | `SCAN_BUFFER_CONTROL` | 1 | R/W | `0` | [API][LIB] number of frame buffers the device stores |
| `0x23` | `SCAN_DETAIL_CONTROL` | 1 | R/W | `1` (medium) | [API][LIB] 0=high, 1=medium, 2=low; lower detail scans a submatrix and scales positions |
| `0x24` | `FRAME_CONTENT_CONTROL` | 1 | R/W | `0x07` | [API][LIB] bitmask: `0x01` pressure, `0x02` labels, `0x04` contacts, `0x08` accelerometer |
| `0x25` | `SCAN_ENABLED` | 1 | R/W | `0` | [API][HW] writing 0 + draining recovers a wedged streaming device |
| `0x26` | `SCAN_READ_FRAME` | 1 | **R** | — | [API][FW] read-only (nibble-3 write-rejected → status 3); read special emits the frame payload on channel-1 reads or sets flag `0x20001370` (`0x0802f1e2`) |
| `0x27` | `SCAN_DYNAMIC` | 1 | R/W | — | [APP][FW] **live register**: read in the scan pipeline (`0x08037450`, `0x0802d398`) and written 0/1 by three widget-mode switch functions (`0x08042a84`/`0x080429f0`/`0x080429f2`); gates the `0x08036a28` post-scan pass in `overlay_init_b` |
| `0x28` | `FRAME_CONTENT_SUPPORTED` | 1 | R | `0x0f` | [API][LIB] bitmask of supported frame content |

### Pressure map and signal conditioning

| Addr | Name | Size | Access | Observed / default | Notes |
|---|---:|---:|---|---|---|
| `0x30` | `PRESSURE_MAP_MAX_VALUE` | 2 | R? | `4095` | [APP][HW] exactly 2^12−1 — consistent with a 12-bit ADC full scale, strong semantic validation |
| `0x32` | `PRESSURE_MAP_COMPRESSION_THRESHOLD` | 1 | R? | `3` | [APP][HW] reads 3 |
| `0x33` | `PRESSURE_MAP_CALIBRATED` | 1 | R | `1` | [APP][HW] reads 1 on a factory Morph — consistent with a calibrated flag |
| `0x34` | `FILTER_XY_BETA` | 1 | R/W | `90` | [APP][HW] position filter coefficient — **behaviorally validated**: median jitter of a stationary contact is 0.000 mm at factory settings vs 0.192 mm with both coefficients zeroed; write+restore verified, runtime config |
| `0x35` | `FILTER_XY_FCMIN` | 1 | R/W | `75` | [APP][HW][FW] position filter coefficient; same validation as `0x34` — the two coefficients interact non-monotonically (255/255 yields 0.072 mm). Consumed by filter-bank rebuild `0x08047450` → cascaded-EMA configs at `0x2000d978` |
| `0x36` | `FILTER_FORCE_DISTANCE` | 1 | R? | `60` | [APP][HW][FW] reads 60, units unknown. **No firmware consumer found** — stored but unused on this hardware (shared-codebase register) |
| `0x37` | `FILTER_FORCE_MODIFIER` | 1 | R? | `175` | [APP][HW][FW] reads 175, units unknown. Same — no consumer found |
| `0x3b` | `PRESSURE_MAP_SEND_RAW` | 1 | R/W | `0` | [APP][HW] writes succeed and readback verifies, **but no measurable effect**: force magnitudes during a held press differed by less than finger-pressure drift (~3% vs ~2%), and the untouched noise floor is exactly zero in both modes. Either a no-op in firmware 0.19 or an effect below these methods sensitivity. Not suitable for API adoption |

### Touchpad (PTP) behavior tuning

The USB precision-touchpad personality's parameters. Semantics validated on hardware by the hysteresis signature: every press threshold reads exactly 5 units (10 g) above its paired release threshold, across three independent button pairs — random data would not produce that relationship. Writes with readback and restore verified for `0x38`/`0x90`; values are runtime (RAM) config, see the persistence note below.

| Addr | Name | Size | Observed | Notes |
|---|---:|---:|---|---|
| `0x38` | `PTP_CLICK_FORCE_G_DIV_2` | 1 | `55` = 110 g | [APP][HW] click press force; write+restore verified |
| `0x39` | `PTP_EDGE_TAP_REJECTION_MM` | 1 | `0` | [APP][HW] edge tap rejection; 0 = disabled. Activation write+restore verified — the feature can be turned on; behavioral effect untested |
| `0x3a` | `PTP_XY_SCALE_FACTOR` | 1 | `150` | [APP][FW] cursor scaling (1.5x?). **Firmware: stored-but-unused** — written by defaults/`0xe0` blob only, zero consumers in the app image (same status as `0x36`/`0x37`/`0x3b`) |
| `0x90` | `PTP_CLICK_FORCE_G_DIV_2_UP` | 1 | `50` = 100 g | [APP][HW] click release force; write+restore verified |
| `0x91`/`0x92` | `PTP_3HB_CLICK_FORCE_LEFT_G_DIV_2{,_UP}` | 1 | `40`/`36` = 80/72 g | [APP][HW] left strip-button press/release |
| `0x93`/`0x94` | `PTP_3HB_CLICK_FORCE_RIGHT_G_DIV_2{,_UP}` | 1 | `40`/`36` = 80/72 g | [APP][HW] right strip-button press/release |
| `0x95`/`0x96` | `PTP_3HB_CLICK_FORCE_MIDDLE_G_DIV_2{,_UP}` | 1 | `50`/`45` = 100/90 g | [APP][HW] middle strip-button press/release |

### Contacts computation

**Factory defaults vs observed values:** the `0xe0` SOFT_RESET defaults
block (decompile-verified in `0802f608_write_engine.c`) is immediately
followed by `calibration_apply` (`0x080479dc`), which recomputes
`contacts_min_value`, `contacts_min_force`, `contacts_min_peak`,
`contacts_area_threshold`, `contacts_max_move_dist`, `scan_frame_rate`,
and the `0x58`/`0x59` companion **from the device's `cal1` calibration
block**. "Observed" values below are therefore this device's
post-calibration values, not factory defaults — they are expected to
differ across devices.

| Addr | Name | Size | Access | Observed / default | Notes |
|---|---:|---:|---|---|---|
| `0x40` | `CONTACTS_MAX_COUNT` | 1 | R | `16` | [API][LIB] |
| `0x41` | `CONTACTS_ENABLE_BLOB_MERGE` | 1 | R/W | `1` | [API][LIB] |
| `0x42` | `CONTACTS_AREA_THRESHOLD` | 1 | R? | `8` | [APP][HW] minimum contact area; factory 8, recomputed by `calibration_apply` |
| `0x43` | `CONTACTS_MIN_PEAK` | 1–2 | R? | `40` | [APP][HW] minimum peak force for contact creation; byte 1 reads `00`; factory 40, recomputed by `calibration_apply` |
| `0x45` | `CONTACTS_MIN_VALUE` | 1–2 | R? | `7` | [APP][HW] minimum force value (compare `CONTACTS_MIN_FORCE` = 24); byte 1 reads `00`; **factory default 2**, observed value is `calibration_apply`-derived |
| `0x47` | `CONTACTS_MIN_FORCE` | 2 | R/W | `24` | [API][LIB] **factory default 160** (`0xa0`); observed 24 is `calibration_apply`-derived (`cal1` block, ×8 scaling when `PRESSURE_MAP_CALIBRATED`) |
| `0x49` | `CONTACTS_MAX_MOVE_DIST` | 1–2 | R? | `1875` (bytes `53 07`) | [APP][HW] contact tracking radius? units unclear — as fixed-point with 8 fractional bits it would be ~7.3 sensels, which is plausible; factory 1875, recomputed by `calibration_apply` |
| `0x4b` | `CONTACTS_MASK` | 1 | R/W | `1` | [API][LIB] contact ellipse content mask: `0x01` ellipse, `0x02` deltas, `0x04` bounding box, `0x08` peak |
| `0x4c` | `CONTACTS_FILTER_ENABLED` | 1 | R/W | `1` | [APP][HW][FW] write+restore verified, runtime config. **Firmware shows it is a bitfield mode selector**, not a boolean: the per-record dispatcher `0x8046a60` bit-tests it (`<<30` bits0-1, `#5`, `#9`, `#0x40`) plus mode-index==6 to pick processing variants: `0x8046518` dt-scaled position EMA (default), `0x80466c0` iterative position solver, `0x8046018` motion estimator, `0x8046408` deadzone/gain/jump filter — see `firmware/analysis/sensor-pipeline.md` |
| `0x4d` | `CONTACTS_PALM_AREA_MM_2` | 1 | R/W | `0` | [APP][HW] palm rejection by area; 0 = disabled. Activation write+restore verified; behavioral effect untested |
| `0x4e` | `CONTACTS_PALM_ELLIPSE_MM_2` | 1 | R/W | `0` | [APP][HW] palm rejection by ellipse size; 0 = disabled. Activation write+restore verified; behavioral effect untested |
| `0x55` | `CONTACTS_DEBOUNCE_PERCENT` | 1 | R/W | `25` | [APP][HW] write+restore verified; **RAM-only — reverts to factory value on soft reset** |

### Baseline control

The firmware subtracts a per-sensel resting offset (the baseline) from raw readings; reported force is relative to it. See [api_adv.md](api_adv.md) for the full discussion.

| Addr | Name | Size | Access | Observed / default | Notes |
|---|---:|---:|---|---|---|
| `0x50` | `BASELINE_ENABLED` | 1 | R/W | `1` | [API][HW] master switch for baseline subtraction; persists across soft resets; does **not** mirror `0x57` |
| `0x51` | `BASELINE_INCREASE_RATE` | 2 | R/W | `5000` | [API][HW] adaptation rate, units undocumented; persists across soft resets |
| `0x53` | `BASELINE_DECREASE_RATE` | 2 | R/W | `10000` | [API][HW] adaptation rate, units undocumented; the 1:2 asymmetry with `0x51` is factory default |
| `0x56` | `BIAS_SUBTRACT_ENABLED` | 1 | R/W | `1` | [APP][FW] writable u8, factory default 1; **stored-but-unused** — zero consumers in the app image. Distinct from baseline? unknown |
| `0x57` | `BASELINE_DYNAMIC_ENABLED` | 1 | R/W | `1` | [API][HW] continuous baseline adaptation (the classic "dynamic baselining" toggle) |

### Accelerometer

| Addr | Name | Size | Access | Observed / default | Notes |
|---|---:|---:|---|---|---|
| `0x60` | `ACCEL_X` | 2 | R | signed | [API][HW] magnitude ≈16800 units per 1 g on a resting device |
| `0x62` | `ACCEL_Y` | 2 | R | signed | [API][HW] |
| `0x64` | `ACCEL_Z` | 2 | R | signed | [API][HW] |

### Haptics and speaker — undocumented on the Morph

These registers exist in the shared firmware codebase (the SenselApp supports other/unreleased hardware). Product docs do not list any haptic or speaker hardware on the Morph, but firmware shows GPIOB PB6 is pulsed on ordinary touch/key events across the emitters — consistent with an undocumented piezo/buzzer (see [hardware.md](hardware.md)). **Live-verified on `SM01172411850` (fw 0.19.216)**: writing `0xf4` produces an audible tone, so a piezo is physically populated. `0xf4` helper `0x0804313c` is an arm/disarm pair — the write engine passes `value==1` (`speaker_pwm_arm(uStack_2c == 1)`), so **only value `1` arms** the TIM8 PWM tone and the output **latches until a `0` write** disarms it. `0x66` `SPEAKER_TRIGGER` is gated on value==1 and fires the PB6 pulse generator `0x08043074` with a hardcoded 8×~200 µs burst pattern (2.5 kHz) — **live-verified: faint high-pitched clicks** on `SM01172411850`; `0x68` is only a timestamp latch (`0x0804304c`, no peripheral) and `0x6e` is a no-op. **No pitch/effect/volume control exists**: `0x67 SPEAKER_EFFECT` is stored but has no post-store hook and is never consumed; `0x08039754` (timer-PWM config) has exactly one caller — the `0xf4` helper with hardcoded args — and PB6 is driven only by `0x08043074` with fixed patterns. The complete hooked-register set (`0xe0`/`0xed`/`0x68`/`0x66`/`0xf4`/`0x25`/`0xc9`/`0x6e`/`0x33`/`0x34`–`0x37`) contains nothing audio-config-shaped.

| Addr | Name | Notes |
|---|---:|---|
| `0x66`–`0x67` | `SPEAKER_TRIGGER`, `SPEAKER_EFFECT` | [APP] |
| `0x68`–`0x6e` | `HAPTICS_TRIGGER`, `HAPTICS_EFFECT_DOWN/UP`, `HAPTICS_INTENSITY_DOWN/UP`, `HAPTICS_TEST_MODE`, `HAPTICS_ENABLED` | [APP] |
| `0xf4` | `SPEAKER_TEST` | [APP] |

### Battery and power

| Addr | Name | Size | Access | Observed / default | Notes |
|---|---:|---:|---|---|---|
| `0x70` | `BATTERY_STATUS` | 1 | R | `0` on charged USB-connected Morph | [API][HW] value meanings undocumented |
| `0x71` | `BATTERY_PERCENTAGE` | 1 | R | `0`–`100` | [API][HW] read-only |
| `0x72` | `POWER_BUTTON_PRESSED` | 1 | R | — | [API] |
| `0xf0` | `BATTERY_VOLTAGE_MV` | 2 | R | `5000` exactly | [APP][FW] **real measurement, not a constant**: `fn_039b6c` (`0x08039b6c`) runs a GPIOC pin-12 ADC sequence (`0x0804585c`), result ×2 → mV; `0x70` status = power-source boolean, `0x71` percentage = tiered 0–100. The exactly-5000 reading is a genuine ADC result (consistent with VBUS/charger while USB-powered), not a fixed value |

### LED control

| Addr | Name | Size | Access | Observed / default | Notes |
|---|---:|---:|---|---|---|
| `0x80` | `LED_BRIGHTNESS` | VS | R/W | — | [API][HW] variable-size array, one element per LED; state persists across soft resets — restore explicitly |
| `0x81` | `LED_BRIGHTNESS_SIZE` | 1 | R | — | [API][LIB] bytes per array element; query before writing |
| `0x82` | `LED_BRIGHTNESS_MAX` | 2 | R | — | [API][LIB] maximum brightness value |
| `0x84` | `LED_COUNT` | 1 | R | — | [API][LIB] Morph strip documented as 24 white LEDs |

### Unit shifts

Reported values are scaled by powers of two; divide by `2^shift` to reach SDK units.

| Addr | Name | Size | Observed | Notes |
|---|---:|---:|---|---|
| `0xa0` | `UNIT_SHIFT_DIMS` | 1 | `8` | [API][LIB] |
| `0xa1` | `UNIT_SHIFT_FORCE` | 1 | `3` | [API][LIB] force divides by `2^3 = 8` |
| `0xa2` | `UNIT_SHIFT_AREA` | 1 | `0` | [API][LIB] |
| `0xa3` | `UNIT_SHIFT_ANGLE` | 1 | `4` | [API][LIB] |
| `0xa4` | `UNIT_SHIFT_TIME` | 1 | `0` | [API][LIB] |

### Bluetooth — dormant hardware, firmware-update capable

The Morph contains a BLE module that was never productized — a Nordic Semiconductor chip (codename "fjord"), updated over these registers with the legacy Nordic serial DFU protocol as documented in [firmware.md](firmware.md). These registers control it, including firmware update of the module (`BLE_DFU`). **Do not use — see the danger-zone warning.**

| Addr | Name | Wire behavior (firmware-verified) |
|---|---|---|
| `0xb0`–`0xb1` | `BLE_VERSION_MAJOR`, `BLE_VERSION_MINOR` | read → `0x81 <reg>` query on USART2, 1-byte reply, ~7.5 s window — **claim-gated**: the query is only emitted when `ble_claimed()` (`0x0803836c`) returns nonzero; otherwise reads fall through to the shadow byte |
| `0xb2` | `BLE_EVENT` | module→host event source — unsolicited `{0x01,0xb2,…}` module frames are parsed by the shared transport dispatcher as ordinary writes to this register; module-bound `{0x01,0xb2,cmd,…}` frames also carry live data mirrors: cmd1 = 8-byte HID report staging, cmd2 = 19-byte USB HID EP3 buffer, cmd3 = ≤64-byte USB-MIDI ring (`0x2000c5dc`/EP `0x84`) chunks (claim-flag gated) |
| `0xb3` | `BLE_PAIR` | write → `{0x01, 0xb3, len, payload…, tail}` passthrough (`0x08038444`); success sets BLE claim flag `0x200013c1` |
| `0xb4` | `BLE_RESET` | **inert shadow storage** [FW]: no write path exists — write-engine specials cover only `0xb3`/`0xb5`/`0xc8`, and the stored byte has zero readers in the app corpus (same status as `0xb7`/`0xb8`) |
| `0xb5` | `BLE_DFU` | write → **no UART frame**: ~300 ms GPIO strobe on PD2 (`0x0803861c`) enters module DFU mode |
| `0xb6` | `BLE_FIRMWARE` | write → raw payload bytes streamed to USART2 (`0x08038398`); carries SLIP-encoded legacy Nordic DFU packets; 6-byte module reply expected |
| `0xb7` | `BLE_ACTIVATE_FIRMWARE` | presumably activates the transferred image; implemented file-backed register with zero regfile readers — inert shadow storage, no firmware consumer |
| `0xb8` | `BLE_DEBUG` | debug channel; same inert-shadow-storage status as `0xb7` |
| `0xb9` | `BLE_ADVERTISING_SERIAL` | read → `0x81 0xb9` query, **4-byte** serial reply; write path streams via `0x08038398` with 1-byte reply |

The wire-behavior column is **[FW]** — decoded at instruction level from the application firmware image, not measured on hardware: USART2 (`0x40004400`) query helper `0x08038420`, framed-write helpers `0x080383e0`/`0x08038444`, raw payload tunnel `0x08038398`, the `0xb5` GPIO strobe `0x0803861c`, and the TIM7 link pump `0x080386b1` (claim flag `0x200013c1`, ~7.5 s window). Full decode: [`../firmware/analysis/journal.md`](../firmware/analysis/journal.md) entry `ble-uart-wire-detail`, summarized in [hardware.md](hardware.md#ble-module--nordic-nrf51822). The "no app call site" note for `0xb7` is **[APP]** (SenselApp IL analysis, see [app.md](app.md#ble-module-update)).

### Flash access — factory calibration and firmware storage

Direct access to the device's flash memory regions: headers, **factory calibration**, factory settings, statistics, application firmware, overlay storage, error logs, read protection. This is the mechanism the SenselApp uses to upload overlay maps and update firmware. The danger is region-specific:

- **Overlay region (`0xc5`)**: writes are hardware-verified survivable and reversible — the senseless project flashed maps on firmware 0.19.216 with byte-exact readback, other slots untouched, and ships backup/restore tooling. With a full-region backup, mistakes here are recoverable. Without one, a bad write costs the stored maps but not the device.
- **Firmware regions (`0xc0`/`0xc4`)**: the proven recovery path is better than a hard brick for the *application image* — a corrupt or interrupted `0xc4` write fails trial-boot and the device falls back to factory firmware (recoverable via `0xed` ROM DFU or a corrected update). But this is **not** a safety margin to write casually: an interrupted write during the window between pre-header and commit still leaves the device in factory mode, and writes to the boot image's own regions or malformed `0xc0` headers are untested territory. Never write outside a deliberate, verified update flow.
- **`sensel-flash-firmware` (sensel-tools/flash-firmware)**: an experimental, community-built implementation of the firmware-update sequence — **partially hardware-verified on `SM01172411850` (fw 0.19.216)**: `--probe`, and the `--enter-boot`/`--exit-boot` round-trip (app-context `0xc0` header write, `0xc8` reset, boot-context `0xc0` restore write, verbatim backup/restore → `CHAIN-BOOT`) are proven. **Not yet verified**: `--commit-return` (committed-header → trial-boot → copy2 seal), the `0xc4` AES stream, `--flash` end-to-end, and `--enter-dfu` (`0xed`). Unverified modes print a large warning; verified modes print a one-line notice. See the tool's README for the mode ladder.
- **Calibration/factory regions (`0xc1`/`0xc2`)**: writing can permanently destroy factory calibration, which cannot be recreated outside the factory. Never write.
- **Option/read-protect control (`0xc9`)**: this register toggles the STM32F3 readout-protection (RDP) option byte at `0x1ffff800`: writing value `1` programs `0xbb` = **RDP level 1** (flash readout protected); writing value `0` programs `0xaa` = **RDP level 0**. The write erases the entire option block, reprograms only the RDP halfword, and force-reloads option bytes (immediate system reset). **Reverting from level 1 to level 0 mass-erases the whole 512KB flash array in hardware** — writing `0` to this register on a protected device wipes all firmware, calibration, and overlays irrecoverably. Never write.
- **The reset register (`0xc8`)**: in both firmware images it performs a delayed plain system reset (AIRCR) **without** any commit machinery: the variable-write path programs flash immediately, so nothing is "staged" for `0xc8` to apply. It is still dangerous in context: resetting immediately after a partial or corrupt flash write leaves that corruption in place, and the boot validity state machine decides what the device boots into next.

In the application, overlay upload (`FlashMap`/`ClearMaps`): write overlay data to `0xc5` `FLASH_OVERLAYS` via variable-size write, then write `1` to `0xc8`. Overlay readback (`ReadOverlays`): variable-size read of `0xc5`. The firmware update flow is documented in [firmware.md](firmware.md). The variable-write path programs flash **immediately** (there is no staging buffer awaiting a commit), so the `0xc8` write at the end of the upload is simply the device reset that makes the new content take effect — matching its `FLASH_APP_RESET` name. During firmware update the app also animates the LED strip (`0x80`) as a progress indicator.

| Addr | Name | App usage |
|---|---:|---|
| `0xc0` | `FLASH_HEADER` | **hardware-verified readable**: 36-byte boot-validity header (capture is 52 bytes incl. adjacent unwritten flash) decoded in [firmware.md](firmware.md) — le32 own-length at +4, **firmware image size at bytes 24–27**, magic at +0/+0x1c/+0x20 encoding a confirm-before-commit anti-brick state machine (`ed fe fe ca` in-progress / `01 23 45 67` host-verified-transient / triple-`ed fe fe ca` device-confirmed — the captured production state); boot checks copy 2 `+0` only |
| `0xc1` | `FLASH_CALIBRATION` | **never referenced in the app binary** — factory-only |
| `0xc2` | `FLASH_FACTORY` | never referenced — factory-only |
| `0xc3` | `FLASH_STATS` | never referenced — factory-only |
| `0xc4` | `FLASH_APP` | firmware image region. **Read-protected in application normal command mode** — reads are acknowledged but deliver zero data (hardware-verified, fw 0.19.216); the application logical-window writer rejects `0xc4` writes. Boot firmware accepts `0xc4` with AES-256-ECB encrypt-on-read/decrypt-on-write. SenselApp reaches that path by writing the uncommitted `0xc0` header, resetting into boot/factory firmware, streaming/verifying `0xc4` there, then writing the committed header and resetting again — see [firmware.md](firmware.md) |
| `0xc5` | `FLASH_OVERLAYS` | overlay region, **17408 bytes** (68 × 256-byte pages): slot-directory header + per-overlay map bodies; written data-first/header-last, read back by `ReadOverlays`. See [overlays.md](overlays.md). Window bounds are **not firmware-enforced**: the boot region table `0x08018690` stores only `{base, base+4}` pairs and the app write-staging fn `0x08038a14` computes raw VA = host offset + `0x08000000` + region base with no size check — the nominal `0x15000` span is a host/tooling assumption, not a device limit |
| `0xc6` | `FLASH_ERRORS` | never referenced — factory-only |
| `0xc7` | `FLASH_FACTORY_APP` | boot-image mapping points at `0x08000000`, but the size function returns zero, so the normal size-checked interface effectively disables it; encryption special-case support appears vestigial/manufacturing-only. **Instruction-verified:** app staging fn `0x08038a14` memcpy's `0xc7` data into the page buffer then returns literal length 0 (write dropped, reads empty); boot handler `0x08018718` does route `0xc7` into the AES pipeline `0x080186c4`, but the inner size check rejects it. No enable path exists in either image |
| `0xc8` | `FLASH_APP_RESET` | plain system reset in **both** images: replies, then resets via AIRCR after a short delay (~2 s re-enumeration); no commit/finalization logic — flash writes are already complete by then. In the boot image it is a write-engine entry special (`0x08014454` file `0x144a0` → reset helper `0x08013058`); it is the reset that ends a firmware update after the committed header is written |
| `0xc9` | `FLASH_READ_PROTECT` | **Proven RDP control**: value `1` programs option byte `0xbb` = readout protection level 1; value `0` programs `0xaa` = level 0, which **mass-erases all 512KB of flash** when transitioning from level 1. Both boot and application implement the `0xbb` arm — in the app via post-store hook `0x08038898` gated on value==1 (reads return live `FLASH_OBR & 6` state via refresh hook `0x0804f5c8`); the `0xaa` arm exists only in boot. **Device confirmed RDP level 1** (`rd c9 1` → `0x01` on `SM01172411850`) |

#### Firmware write-capability matrix

The application and boot/factory images do **not** expose the same logical flash-write surface:

| Register | Application writer | Boot/factory writer | Notes |
|---:|---|---|---|
| `0xc0`–`0xc3`, `0xc5`, `0xc6` | accepted | accepted | logical-window erase/program path; page-staged |
| `0xc4` | rejected | accepted with AES special handling | application command-mode reads return zero data; boot exposes the AES-encrypted view used by update readback |
| `0xc7` | rejected | special path exists, but static size is zero | effectively disabled through the normal size-checked interface; possibly vestigial/manufacturing-only |

This matrix describes the firmware paths, not permission to use them. All writes remain dangerous. Hosts must additionally enforce the write-bounds, page-locality, and pacing rules in [protocol.md](protocol.md#host-side-write-guards-must); no complete firmware-side `offset + length` guard or per-chunk page-crossing guard exists.

The application dispatcher also contains non-flash variable-write cases for `0x80` LED data and BLE-family values `0xb6`/`0xb9`, plus the decoded-but-undocumented cases `0xca` (flash page-0 writer) and `0xe2`/`0xe3`/`0xe4` (tagged-blob fetch family); those are implementation details of the same framing layer, not proof that undocumented addresses are safe to probe. **The `0xca` case is fully decoded and is as dangerous as `0xc9`**: it is explicitly dispatched to the flash-window writer `0x08038abc`, which has no `0xc0`–`0xc7` region case for it and falls into a generic path that erases and reprograms **flash page 0 at `0x08000000`** — the boot/factory image's vector table and entry code — using up to 2 KB of host-controlled staging data, with no offset/length bounds check (and up to ~30 KB of unchecked SRAM overwrite for oversized chunks). On the boot image the symmetric path rewrites its own page 0. A single well-formed chunk can therefore persistently replace the bootloader's first page or brick the device. Reads of `0xca` return an empty response. Never write it.

#### Register-write dispatch in firmware

Both images implement multi-register writes through a shared dispatcher structure. Recognized special cases in the write chains:

| Addr | Application | Boot/factory | Notes |
|---:|---|---|---|
| `0xb5` | entry-special → `0x0803861c` | — | `BLE_DFU` start per app enum; decoded as a ~300 ms GPIO strobe on PD2 (GPIOD `0x48000c00`) that resets/enters the BLE module's DFU mode — emits no UART frame |
| `0xb3` | entry-special → bus-transaction passthrough `0x08038378`/`0x08038444` | — | `BLE_PAIR` framed write `{0x01, 0xb3, len, payload…, tail}` to the module |
| `0xc8` | reply + delay + plain AIRCR reset | reply + delay + AIRCR reset (write-engine special → `0x08013058`) | `FLASH_APP_RESET` — reboot into normal chain decision; the firmware-update commit reset |
| `0xed` | value 1 → DFU arm: `0xdeadbeef`→`0x2000fff8`, AIRCR SYSRESETREQ | same mechanism | see DFU entry mechanism below |
| `0xe0` | value 1 → writes ~160 factory-default bytes over register file + re-init = `SOFT_RESET` | config-structure reinitialization when written `1` | the defaults block is the authoritative register-defaults source |
| `0x68` / `0x66` / `0xf4` / `0x6e` | post-store hooks → `0x0804304c`/`0x08043074`/`0x0804313c`/`0x08043048` | **resolved + live-verified**: `0x68`=timestamp latch (silent by design, arg ignored); `0x66`=PB6 pulse gated on value==1 → fixed 8×~200 µs burst (other values ignored); `0xf4`=TIM8 PWM arm/disarm latch (value==1 only); `0x6e` hook = literally empty `reg6e_noop()` — **but the stored byte is consumed** as a haptics-enable gate (`field56_0x52[7]`==1) at ~5 call sites incl. `0x08043600` contact haptic feedback |
| `0x25` | value **0** → mutex-wrapped scan-engine trigger | helper call | scan-enable family; hook fires on the disable edge |
| `0xc9` | value 1 → `0x08038898` RDP arm | `0xbb` (value 1) / `0xaa` (value 0) arms | see danger zones |
| `0x33` | post-store hook → `0x080479dc` re-init/apply | post-write hook after value copy | commit/apply-style callback for uploaded data |
| `0x34`–`0x37` | group hook → `0x08047450` | — | **filter-bank rebuild**: reads `0x34`/`0x35` (file +0x2b/+0x2c), normalizes ÷10000/÷10 → f32, rebuilds 16×296 B channel configs at `0x2000d978`, registers blobs `0x40`–`0x42` |
| other values | copied into register file `0x2000179c + off` after bounds check | copied into RAM config structure | ordinary runtime configuration |

**DFU entry mechanism (proven in both images)**: writing register `0xed` value `1` sets an arm flag; after the reply bytes are emitted the firmware waits for serial transmit completion, delays ~100 ms, stores `0xdeadbeef` at the top-of-SRAM word `0x2000fff8`, and system-resets through the AIRCR register. On the next reset the boot firmware's earliest decision logic finds `0xdeadbeef`, replaces it with `0xcafefeed`, and vectors into the STM32F3 system-memory bootloader through its reset vector at `0x1fffd804` — the device is then an ST ROM bootloader (USB DFU / UART), no longer Morph firmware, until reflashed or power-cycled into valid flash. Note the boot chain-decision logic consumes the flag by overwriting it, so the entry is one-shot.

**Reset register (`0xc8`)**: implemented in both images — each replies, waits, and performs a plain AIRCR system reset **without** the `0xdeadbeef` flag, so the device simply reboots into the normal boot-chain decision (app: `0x0802d6a4`; boot: write-engine special → `0x08013058`).

#### Register-file write engine (instruction-verified)

The application write path is fully decoded. Host command `01 <reg> <size> <payload> <checksum>` (byte2 `!= 0`) is dispatched by the transport loop `0x0802ff8c` into the write/commit engine **`0x0802f608`** (`conn, start_reg, byte_count, data_buf, trailing_checksum`); command byte2 `== 0` takes the read path `0x0802e82c` instead. Entry specials run before any table work: `0xb5` → `0x0803861c` (BLE-module DFU-entry GPIO strobe on PD2, ~300 ms, no UART frame), `0xb3` → bus-transaction passthrough `0x08038378`/`0x08038444` (`BLE_PAIR` framed write to the module), `0xc8` → reply + delay + plain AIRCR reset (`FLASH_APP_RESET`; implemented in both images — in boot it is the write-engine entry special ending a firmware update).

Dispatch algorithm, proven instruction-by-instruction:

1. **Checksum**: `sum(data[0..count-1]) mod 256` (SWAR byte-sum loop) is compared against the trailing checksum byte. On mismatch the firmware reports error code 6 via `0x080313fc`/`0x08031588` **but continues writing anyway** — the checksum is advisory, not enforced.
2. **Slot index = register number, directly.** The engine walks the 256-entry table at `0x08057738` starting at `start_reg`, consuming **one data byte per slot** and advancing one entry per byte (`fp` overflow past `0xff` → status 1 + abort). Multi-byte registers are written as consecutive host addresses (one byte per address), matching the public protocol.
3. **Entry decode**: `class = (entry>>6)&3` → storage width {0:1B, 1:2B, 2:4B}; `lane = (entry>>4)&3` = byte lane within the value; `off = (entry>>8)&0xff` = offset into the register file; `meta = (entry>>16)&0xff` = offset into the bounds tables.
4. **Lane assembly**: the accumulator is preloaded with the **current** stored value (1/2/4 bytes at `register_file + off`), the incoming byte is merged at its lane position, and consecutive slots sharing the same `off` skip the rebuild — so a host may write any subset of a multi-byte register's bytes and the unwritten lanes keep their values.
5. **Range check on completion** (last lane of a register, or last data byte): `min`/`max` are read little-endian, `width` bytes each, from `tbl_A` (`0x08057698`) / `tbl_B` (`0x080576e8`) at byte offset `meta`. `value < min || value > max` → **status 2**. `tbl_A` is effectively all zeros (every minimum is 0), so `tbl_B` carries the real upper bounds.
6. **Store**: class-3 entries assemble the value but never store; other writable entries copy `width` bytes into `register_file + off`. Result codes are written to the status register (`0xec`, file offset `0x90`): **1** = slot-walk ran past `0xff`, **2** = range violation, **3** = write to a non-writable register.
7. **Post-store hooks** fire per register after the range check (verified addresses): `0xe0` value 1 → writes ~160 factory-default bytes over file offsets 2–159 and re-initializes (`0x08039e04`+`0x080479dc`) — **this block is the authoritative register-defaults table**; `0xed` value 1 → arms DFU reset (see below); `0x25` value **0** → mutex-wrapped scan-engine trigger (`0x08031278`/`0x08031454`); `0xc9` value 1 → `0x08038898` RDP arm; `0x33` → `0x080479dc` re-init/apply; `0x34`–`0x37` → `0x08047450` filter-bank rebuild (see actuator/filter note above); `0x68`/`0x66`/`0xf4`/`0x6e` → mode/control helpers `0x0804304c`/`0x08043074`/`0x0804313c`/`0x08043048` (semantics resolved — see actuator note above).

**Register file**: a 256-byte array at **`0x2000179c`** (`register_file + off`). The `off` field — not the host register number — is the storage offset; they diverge where read-only scan/frame data and packed multi-byte registers share the file. Status register `0xec` lives at file offset `0x90` (`0x2000182c`).

**Nibble classes** (flags bits 0–3), resolved against both dispatch engines — write `0x0802f608`, read-command handler `0x0802e82c` + table read engine `0x0802f06e`. Metadata table: **`0x08057738`**, one u32 per register — bits 0–3 = nibble class, bits 8–15 + bits 4–5 = register-file offset (`file[(meta>>8)&0xFF + ((meta>>4)&3)]`). Census: lane 0 = 62 regs, lane 2 = 77, lane 3 = 6, **lane 4 = exactly one register (`0xb2`)**, lane 5 = 13, lane 1 = none:

| nib | write | read | meaning |
|---:|---|---|---|
| 0 | status 3 | `value[valoff+lane]` | read-only array byte — scan/frame/sensor outputs, u32 regs `0x14`–`0x17`/`0x18`–`0x1b`, `0xd1` |
| 1 | range-check + store | status 3 | write-only (no app-table entries) |
| 2 | range-check + store | `value[valoff+lane]` | normal read/write with `meta` bounds |
| 3 | status 3 | windowed-engine chain | read-only special — exactly {`0x0f`, `0x1c`, `0x26`, `0xd2`, `0xd5`, `0xee`} |
| 4 | range-check + store | status 3 | write-only shadow slot (`0xb2`) |
| 5 | shadow byte stored at `valoff` | packet dispatcher `0x0802e82c` | **virtual registers** — the nibble-5 set {`0x80`, `0xb6`, `0xb9`, `0xc0`–`0xc7`, `0xca`, `0xe2`} is exactly the `0x0802e82c` dispatch set: LED data (`0x80`→`0x0804d980`), BLE firmware (`0xb6`/`0xb9`→`0x08038398`), flash-window ops (`0xc0`–`0xc7`/`0xca`→`0x08038abc` memcpy+ack, `0xe2`→`0x0804c698`) |

Read-side quirks: an absent table entry (zero) still answers with `value[0]`; the `0xec` status byte is itself readable and clears on read.

**Read engine `0x0802f068`** (`0x802f06e` is instruction 2; called once from `0x080302ce` under opcode dispatcher **`0x08030132`**: opcode bit7 set → read, opcode<`0x80` with size byte `0` → extended handler `0x0802e82c`, else normal write). Reply framing `01 <reg> <size_le16> <payload> <chk>`: the header is emitted **before** checksum begin, so `chk` = additive u8 Σ of payload bytes only. Fixed-size reads (`size` 1–7) then emit **one byte per consecutive register address** — each address reads `register_file[off+lane]` independently, so multi-byte registers are read as consecutive single-byte reads and non-contiguous/holey ranges emit per-entry stubs. Per-register intercepts fire refresh hooks before the table lookup (`0xc9`→`0x0804f5c8` RDP state, `0x60`/`0x62`/`0x64`→`0x0803a5d4`, `0xf2`→`0x08044b48` hall, `0xf5`/`0xf6`→`0x08045494(0)`, `0xf7`/`0xf8`→`0x08045494(1)`, `0xf9`/`0xfa`→`0x08045604(0)`, `0xfb`/`0xfc`→`0x08045604(1)` — self-test rows/cols). Write-only registers (nibble 1/4) answer a zero byte and set status 3; reading `0xec` with size 1 clears the status byte; reading `0x72` clears register-file byte `+0x5d`.

**Variable/special read path** (`size` 0 or 8 → dispatch at `0x802f176`; `size==8` reads a host offset/size pair, `size==0` routes purely by register — `count` doubles as a mode selector): the flash-window family `0xc0`–`0xc7`, `0xca`, `0xe2` tail-calls the windowed read engine **`0x0802ee3c`**; the nibble-3 specials get individual handlers — `0x0f`→`0x802f290`, `0x1c`→`0x802f378`, `0x26`→`0x802f1e2` (sets flag byte at `0x20001370`), `0xd2`→`0x802f2de`, `0xd5`→`0x802f332` (streams ~158 B ASCII device info from flash `0x08057b38`), `0xee`→`0x802f34c`; `0x80`→`0x802f470`, `0xb9`→`0x802f3b4`; anything else gets error reply byte `4`. Registers `0xb0`/`0xb1` get a pre-step (`0x08038420`) that emits a sub-address request and reads one argument byte when `0x0803836c()` permits. Windowed reads with `len==0` answer `03 <reg> 00`; extended-write out-of-bounds answers `07 <reg>`.

Refresh-hook identities (mostly HIGH confidence): `0x08039b6c` = version/serial refresh → file bytes `+0x5b`/`+0x5c`/`+0x93`; `0x0804f5c8` = read `0x4002201c & 6` (flash option/PWR status) → `+0x83`; `0x0803a5d4` = IMU/accel refresh via callback check `*(0x2000c418)==0x08039ae0`; `0x08044b48` = **SPI3** device `0x27` registers `0x12`/`0x13` (MCP23S17-class GPIO expander, `spi3_read`) → hall/button u16 at `+0x95`; `0x08045494(ch)`/`0x08045604(ch)` = analog-measure sequences (GPIO strobe `0x5e`/`0x5f`, settle, float→u16 ADC readings — voltage/temp pairs) → `+0x98`/`+0x9a` and `+0x9c`/`+0x9e`.

**Per-register bounds** (decoded from `tbl_A`/`tbl_B`; min is 0 for every register):

| Regs | Width | Max | Meaning (inferred) |
|---|---|---:|---|
| `0x20`–`0x21` | u16 | 2000 | frame/scan timing (nonzero min 1) |
| `0x22` | u8 | 50 | — |
| `0x23` | u8 | 2 | scan detail |
| `0x24` | u8 | 15 | frame content control |
| `0x25` | u8 | 2 | scan enable (hook fires on 0) |
| `0x27` | u8 | 1 | boolean |
| `0x32` | u8 | 100 | — |
| `0x33` | u8 | 1 | boolean, re-init hook |
| `0x34`–`0x3a` | u8 | 255 | filter/timing family |
| `0x3b` | u8 | 1 | boolean |
| `0x3e`–`0x41` | u8/u16 | 16/2/8/65535 | contact/PTP family |
| `0x43`–`0x4a` | u16 | 65535 | contact thresholds (four u16 pairs) |
| `0x4b` | u8 | 255 | contact mask |
| `0x50`–`0x59` | u8/u16 | 1–65535 | baseline family (`0x50`/`0x56`/`0x57` bools) |
| `0x66`, `0x6e` | u8 | 1 | booleans with hooks |
| `0x67`–`0x6d`, `0x73` | u8 | 255 | — |
| `0x90`–`0x96` | u8 | 255 | PTP family |
| `0xb0`–`0xb8` | u8 | 255 | BLE family |
| `0xc8`, `0xc9`, `0xd0`–`0xd4`, `0xd3` | u8 | 1/255 | device control (`0xc8`/`0xc9`/`0xd0`/`0xd4` bounded, `0xd3` writable bool at file `0x88`) |
| `0xe0`, `0xe1`, `0xed` | u8 | 1 | booleans — reset/DFU triggers |
| `0xe3`–`0xe4` | u16 | 65535 | blob tag select for `0xe2` fetch (valoff `0x8e`, lanes 0/1) |
| `0xf4` | u8 | 255 | hook register |
| nibble 4/5 regs | u8 | shadow byte | virtual/write-only family — meta=0 gives degenerate bounds {0,0}: the fixed-size write path accepts only value 0 (status 2 otherwise); all real functionality is in the extended/variable handler `0x0802e82c` with its own per-register gates |

**Boot image**: same table format (146 implemented registers at `0x0801e5b4`), same lane/bounds architecture through its own handler chain (`0x08014454` write → `0x08013d50` lookup → `0x080187c4` region writer), including the byte-sum checksum on block transfers. Boot register file is the 256-byte array at **`0x200007f4`** with status at `+0x84`, and its bounds tables sit at `0x0801e550`/`0x0801e581`. Boot accepts the flash-window registers (`0xc0`–`0xc7`, `0xca`) that the application rejects, and lacks the app-only specials `0x6e` and `0x34`–`0x37`.

#### Register-file implementation table format

Both images implement the register file as a **256-entry `u32` table indexed directly by register address** — application table at flash `0x08057738` (159 implemented registers), boot table at `0x0801e5b4` (146). Entry format, proven via the boot lookup function `0x08013d50`:

```
entry = { u8 flags, u8 valoff, u8 meta, u8 0 }
flags bits 6-7 : access size class  ->  {0: 1 byte, 1: 2 bytes, 2: 4 bytes}
flags bits 4-5 : byte lane within a multi-byte register
flags bits 0-3 : nibble class — see nibble semantics above
valoff        : byte offset into the 256-byte register file at 0x2000179c
meta          : byte offset into per-register bounds metadata
                 (application: tbl_A 0x08057698 = minimums, tbl_B 0x080576e8 = maximums)
```

Multi-byte registers occupy **consecutive addresses that share one `off`** and differ only in the lane bits — e.g. `0x14`–`0x17` are four entries for a single 32-bit register. Zero table entries are unimplemented addresses.

**`0xd1`**: `DEVICE_FW_MODE` **is** a real register in both firmware images — but as a **read-only** entry (nibble 0): application table `0x00008600` → file offset `0x86` (`0x20001822`), boot offset `0x81`. Writes are rejected with status 3; the mode flag is set by firmware-internal paths, not by host writes. (A separate writable boolean at file offset `0x88` belongs to register `0xd3`, not `0xd1`.) Its exact mode-switch semantics remain unproven — no firmware code reads file `+0x86` (only the defaults blob and one bulk restore write it), so it is a host-visible status byte with no internal consumer.

### Device-level control

| Addr | Name | Size | Access | Observed / default | Notes |
|---|---:|---:|---|---|---|
| `0xd0` | `DEVICE_OPEN` | 1 | R/W | — | [API][FW] device-open flag — consumed as `device_open != 0xff` (`0x080302ce`): `0xff` appears to mean closed/inactive rather than a boolean |
| `0xd1` | `DEVICE_FW_MODE` | 1 | R | — | [FW][APP] firmware mode flag; **read-only in firmware** (write → status 3), set by internal paths only. Never referenced in the host SenselApp — recovery/factory path |
| `0xd2` | `DEVICE_UID` | 12 | R | — | [APP][FW] see identity section — nibble-3 read special, 12-byte reply |
| `0xd3` | `DEVICE_DIGITIZER_MAC` | 1 | R/W | — | [APP][FW] **unused in SenselApp; firmware semantics now known**: writable u8 bool at file `0x88` read by the contact pipeline (`0x803e6d0`/`0x803eac0`/`0x803f12e`), latched to shadow byte `0x2000140b` via `0x803d918` — an **async contact-event frame selector**: latched to `0x2000140b` and consumed by emitter `0x803d924`, which stamps emitted contact-event records TT `0x09` (async) when set vs `0x03` when clear — not a MAC address |
| `0xd4` | `DEVICE_SERIAL_BLOCK` | 1 | R/W | `1` | [HW] serial-block mode: when enabled (factory default), serial use blocks USB-MIDI/HID output. Write persists on device; close and wait ~3 s before reopening (0.5 s sufficed on tested hardware). Exposed as `senselGet/SetSerialBlockEnabled`; see [api_adv.md](api_adv.md) |
| `0xe0` | `SOFT_RESET` | 1 | W | — | [API][HW] soft reset; write acknowledgement takes ~105 ms |
| `0xe1` | `FORCEPAD_ENABLE` | 1 | R/W | `1` | [APP][FW] writable u8 bool (valoff `0x8c`, factory default 1) — **live personality gate, not dead storage**: read in ≥4 places gating PTP/widget emit paths (`0x08044718` cb4-leave, `0x08043c70` cb2-frame, `0x080401fe`/`0x080401f0`): `if (forcepad_enable == 0 || fn_039ca4() != 0) { …alternate path… }` |
| `0xec` | `ERROR_CODE` | 1 | R | `0` | [API][HW][FW] register write-engine status: 1 = slot-walk overflow, 2 = range violation, 3 = rejected register; readable and clears on read |
| `0xed` | `DFU_RESET` | ? | W | — | [APP][FW] **DANGER: proven ROM-bootloader entry** — value `1` in either image writes retention flag `0xdeadbeef` to `0x2000fff8` and system-resets; boot then vectors into the STM32 system-memory bootloader at `0x1fffd804`. Never referenced in the app binary — factory/recovery path |
| `0xe2`–`0xe4` | blob fetch family | 2/1 | R/W | — | [FW] undocumented: `0xe3`/`0xe4` = writable u16 blob **tag** (register-file `0x8e`/`0x8f`); `0xe2` = tagged-blob **fetch** via `0x0804c698` → RAM ring `0x2000f884` (cap 30 × `{u16 tag, u16 size, u32 ptr}`; fetcher bounds-checks offset+size vs the entry's size field, memcpy's the **live** cell). Producers: registrar `0x0804c660` — tags `0x16`–`0x19` (1 B = u8 tuning bytes `0x20000320/322/323/324` = {20,150,30,100}, written once by per-mode init `0x08044728`, consumed as gain/deadzone bytes in the contact→mm decode path), `0x40`–`0x42` (4 B = position-normalization scalars `0x20000390/94/98` from filter-bank rebuild `0x08047450`, consumed by position solver `0x80466c0`), `0x43`–`0x46` (4 B **f32** = auto-ranging normalization state `0x200001BC/158/110/10C` — divisors in the contact-normalization fn; companion gains `0x20000154/15C/178` are EMA'd with ×5 boost/reset-1.0 and applied per-channel to config block `0x2000179C`). Read-only host diagnostics — nothing internal consumes the ring. Do not probe unregistered tags |
| `0xf2` | `HALL_EFFECT_STATUS` | 2 | R | — | [APP][FW] **semantics proven (firmware 0.19.x)**: returns the cached 16-bit overlay signature = `GPIOA | GPIOB<<8` read from SPI3 GPIO expander dev `0x27` (MCP23S17-class, all inputs, inputs inverted). Edge-triggered — re-read only after an expander change-interrupt (INT→PF10/EXTI10), not polled. Low byte = member/variant id, high byte = product family (e.g. QWERTY `0x02`/`0x38`, DVORAK `0x22`/`0x38`, AZERTY `0x12`/`0x38`); matched verbatim against mode-descriptor signatures to auto-select the overlay mode. firmware reads them as a digital bitmask only. **Live-verified on `SM01172411850` (fw 0.19.216)**: bare surface `0x0000`; Inventors overlay seated → `0x3801` (family `0x38`, member `0x01`); removal shows discrete per-bit drop-out; **magnet sweep with no overlay toggles individual bits → magnetically actuated hall array confirmed** (name is accurate). **Position map** (directed magnet swipes, journal `hall-array geometry` — CORRECTED): two rows on the long edges — top edge 12 dense sensors L→R `A0–A7 B0–B3`, bottom edge 4 sparse sensors `B4 B6 B7 B5` clustered under top positions A1–B2; bit = `0x01<<pos` (A0=bit0 … B7=bit15) |

### Factory self-test

Factory production self-test measurements. No use outside manufacturing.

| Addr | Name | Size |
|---|---|---:|
| `0xf5`/`0xf6` | `SELF_TEST_ROWS_FLOAT_MV` | 2 |
| `0xf7`/`0xf8` | `SELF_TEST_ROWS_GROUND_MV` | 2 |
| `0xf9`/`0xfa` | `SELF_TEST_COLS_FLOAT_MV` | 2 |
| `0xfb`/`0xfc` | `SELF_TEST_COLS_GROUND_MV` | 2 |

Each is a u16 at register-file `0x98`/`0x9a`/`0x9c`/`0x9e` (high byte at
the even address); refresh hooks `0x08045494(ch)`/`0x08045604(ch)` fire
on the low/high byte pairs [FW].

## Notes on gaps and unknowns

- **No USB-interface configuration exists.** The Morph's seven USB interfaces (CDC control + CDC data "Dev Port", HID trackpad, USB-MIDI, HID digitizer, HID PTP, HID gamepad) are fixed in the enumeration descriptor. The SenselApp contains no method, UI element, or string for configuring them, and `DEVICE_FW_MODE`/`DEVICE_DIGITIZER_MAC` are not interface controls. `0xd4` serial-block is the only interface-related setting, and it gates *output*, not enumeration.
- **Addresses with no known register**: `0x02`–`0x05`, `0x0a`, `0x0d`, `0x11`/`0x13`/`0x15`–`0x17`/`0x19`–`0x1b` (odd bytes of multi-byte registers are not separate registers), `0x1d`–`0x1f`, `0x29`–`0x2f`, `0x3c`–`0x3f`, `0x44`, `0x46`, `0x48`, `0x4a`, `0x52`, `0x54`, `0x5a`–`0x5f`, `0x74`–`0x7f`, `0x85`–`0x8d`, `0x97`–`0x9f`, `0xa5`–`0xaf`, `0xba`–`0xbf`, `0xcb`–`0xcf`, `0xd6`–`0xdf`, `0xe5`–`0xeb`, `0xef`, `0xf1`, `0xf3`, `0xfd`–`0xff`. Do not probe them; unimplemented addresses in a firmware register file have undefined behavior. Implemented-but-undocumented exceptions carved out of those ranges [FW]: `0x58`/`0x59` = u16 at register-file `0x4a` (factory default 160, rewritten by `calibration_apply` `0x080479dc`, read back via `0x080479cc` as a float scaling companion to `contacts_min_force` — working name: contacts force-scale companion); `0x73` = u8 ≤255 per bounds table, file `0x5e`, zeroed at init, no consumer found (stored-unused); `0x6f` = probable u8 (file `0x5a`, 9th byte of the `0x67`–`0x6f` register-file span) — undocumented; `0xd5` = read special streaming ~158 B ASCII device-info (`BUILD_INFO_BLOCK`/`BUILD_TIME`/`BUILD_USER`/`BUILD_BRANCH`/`BUILD_COMMIT`) from flash `0x08057b38` (`0x0802f332`→`0x0802e4a8`); `0xee` = read special answering 6 zero bytes (`0x0802f34c`); `0xfc` = high byte of `SELF_TEST_COLS_GROUND_MV`. `0xca` is excluded from that gap list because it is a real implemented register — an undocumented raw flash-page-0 writer (see the `0xc0`–`0xc9` section) — and `0xe2`/`0xe3`/`0xe4` because they form the tagged-blob fetch family: `0xe3`/`0xe4` are the writable u16 tag (register-file `0x8e`/`0x8f`) and `0xe2` fetches the matching blob via `0x0804c698` → RAM ring `0x2000f884` (cap 30 entries of `{u16 tag, u16 size, u32 ptr}`). Registrar `0x0804c660` has three call-site families registering tags `0x16`–`0x19` (1 B u8 tuning bytes {20,150,30,100} at `0x20000320`+{0,2,3,4}), `0x40`–`0x42` (4 B, from the `0x34`–`0x37` filter rebuild `0x08047450`), and `0x43`–`0x46` (4 B f32 auto-ranging normalization state — see the table row); all tag semantics now decoded [FW].
- **Persistence is register-dependent.** Baseline registers (`0x50`–`0x57`) and LED state survive soft resets; tuning registers in the filter/contacts/PTP families are RAM-only runtime config reloaded from flash at boot — `0x55` was observed reverting to its factory value after a soft reset. A bad write to the RAM-only family therefore self-heals on reset, but persistence was only measured for `0x55`; treat persistence as unknown per register until tested.
- **Baseline rate units** (`0x51`/`0x53`) and the exact interaction between `0x50` and `0x57` remain undocumented; only the measured behavior in [api_adv.md](api_adv.md) is certain.
- See the next section for the ground truth on application usage: the tuning registers (`0x34`–`0x3b`, `0x4c`–`0x4e`, `0x55`, PTP range) are never read or written by the application software at all.

## What the SenselApp reads and writes

Call-site analysis of `Assembly-CSharp.dll` (April 2019 build): all 1,948 method bodies were scanned for calls to the application's register read/write primitives (including the BLE variants), and every call site was resolved to its register argument. This is the complete inventory of what the official application software actually does with the register interface; the dedicated frame-poll path is documented in [app.md](app.md#frame-streaming-path).

### Reads in normal operation

| Register | Where | Purpose |
|---|---|---|
| `0x00` `MAGIC`, `0x06` `FW_VERSION_PROTOCOL` | device enumeration | device-present probe |
| `0x0f` `DEVICE_SERIAL_NUMBER` (VS) | device enumeration | identification |
| `0x06`–`0x0b` firmware version block | firmware info query | version display and feature gating |
| `0x10`/`0x12`/`0x14`/`0x18` sensor geometry, `0x40` max contacts | sensor info query | device information |
| `0x1c` `COMPRESSION_METADATA` (VS) | device open | decompressor setup |
| `0x23`/`0x24`/`0x28`/`0x41` scan/contact settings | settings getters | UI state |
| `0x26` `SCAN_READ_FRAME` | frame poll (`81 26 00`) | compressed frame payload |
| `0x82`/`0x84` LED limits | LED setup | brightness scaling |
| `0x71` `BATTERY_PERCENTAGE` | device poll loop | battery display |
| `0xf2` `HALL_EFFECT_STATUS` | device poll loop, firmware ≥ 0.17 only | overlay detection |

### Writes in normal operation

Exactly seven registers: `0x23` scan detail, `0x24` frame content, `0x25` scan enable, `0x41` blob merge, `0x4b` contact mask, `0xe0` soft reset, and `0x80` LED brightness — the same set the official API exposes. Everything else the application writes goes through the flash machinery (overlay upload, firmware update) or the BLE update path (`0xb5` `BLE_DFU` start, then SLIP-encoded firmware packets to `0xb6` `BLE_FIRMWARE`; the analyzed app has no `0xb7` `BLE_ACTIVATE_FIRMWARE` call site).

### Significant negative results

- **The tuning registers are never touched by application software**: `0x34`/`0x35` position filter, `0x36`/`0x37` force filter, `0x4c`–`0x4e` and `0x55` contacts filter/palm/debounce, `0x42`–`0x4a` contacts thresholds, the entire PTP family (`0x38`–`0x3a`, `0x90`–`0x96`), `0x30`–`0x33` and `0x3b` pressure-map control. Zero call sites anywhere in the host app. These are factory-configured values — write-once-at-factory or written through overlay configuration, not runtime controls. (Firmware-side, writes to `0x34`–`0x37` do trigger the filter-bank rebuild `0x08047450`, which consumes `0x34`/`0x35` — see the post-store hook table.)
- **`0xd4` `DEVICE_SERIAL_BLOCK` is never written by the application** — it is persistent device configuration outside application management, consistent with the observed on-device persistence.
- **No USB-interface configuration exists anywhere in the code**, confirming the enumeration-descriptor finding beyond the string/UI level.
- The unit-shift registers (`0xa0`–`0xa4`) are never read either; the application hard-codes the SDK scaling conventions.


## Register names from the SenselApp enum

The full register enumeration from the app binary, supplementing the table above: `LED_COUNT`, the PTP click-force family (`PTP_CLICK_FORCE_G_DIV_2`, `PTP_3HB_CLICK_FORCE_LEFT/MIDDLE/RIGHT_G_DIV_2` + `_UP` variants), `UNIT_SHIFT_DIMS/FORCE/AREA/ANGLE/TIME` (the `0xa0`–`0xa4` family), the BLE family (`BLE_VERSION_MAJOR/MINOR`, `BLE_EVENT`, `BLE_PAIR`, `BLE_RESET`, `BLE_DFU`=`0xb5`, `BLE_FIRMWARE`=`0xb6`, `BLE_ACTIVATE_FIRMWARE`, `BLE_DEBUG`, `BLE_ADVERTISING_SERIAL`), the flash family (`FLASH_HEADER`=`0xc0`, `FLASH_CALIBRATION`, `FLASH_FACTORY`, `FLASH_STATS`, `FLASH_APP`=`0xc4`, `FLASH_OVERLAYS`=`0xc5`, `FLASH_ERRORS`, `FLASH_FACTORY_APP`=`0xc7`, `FLASH_APP_RESET`=`0xc8`, `FLASH_READ_PROTECT`=`0xc9`), device/diagnostic (`DEVICE_OPEN`, `DEVICE_FW_MODE`=`0xd1`, `DEVICE_UID`, `DEVICE_DIGITIZER_MAC`, `DEVICE_SERIAL_BLOCK`=`0xd4`, `SOFT_RESET`, `FORCEPAD_ENABLE`, `ERROR_CODE`, `DFU_RESET`=`0xed`, `BATTERY_VOLTAGE_MV`, `HALL_EFFECT_STATUS`, `SPEAKER_TEST`, `SELF_TEST_ROWS_FLOAT_MV`, `SELF_TEST_ROWS_GROUND_MV`, `SELF_TEST_COLS_FLOAT_MV`, `SELF_TEST_COLS_GROUND_MV`). Notable: `HALL_EFFECT_STATUS` confirms the hall-sensor overlay auto-detection path (see overlays.md); the `SELF_TEST_*` family exposes factory self-test measurements of the sensor rows/columns; `FLASH_APP_RESET` (`0xc8`) is the reset control used at the end of the update sequence, while `FLASH_READ_PROTECT` is `0xc9`.
