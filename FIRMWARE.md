# Firmware extraction and analysis — status

Current state of the Sensel Morph firmware extraction and static
reverse-engineering effort, organized by firmware component. This is the
canonical status document; detailed evidence lives in the linked
analysis files and the
[`firmware/analysis/journal.md`](firmware/analysis/journal.md) hypothesis
log. Device-facing protocol documentation lives in
[`sensel-docs/`](sensel-docs/README.md).

## Extraction — complete

The full 512 KB flash of a production Morph (serial `SM01172411850`,
firmware 0.19.216) was extracted through the wrapping-offset read
primitive documented in `sensel-docs/protocol.md` — the read protection
on regions `0xc4`/`0xc7` is command-scoped only, and window `0xc5` with
negative offsets reads absolute flash. `sensel-dump-flash --region
fullflash` performed a two-pass bit-exact extraction;
`sensel-tools/carve-flash/carve-flash.py` split it into artifacts
(verified bit-identical against an independent streaming-mode read,
and re-verified end-to-end on hardware: a fresh fullflash dump carves
to byte-identical artifacts). `sensel-dump-flash` also exposes
targeted regions (`header`, `overlays`, `cali`, `serial`, `meta-a`,
`meta-b`) for seconds-fast per-artifact reads in both application and
boot/factory contexts (boot context uses the stream-read primitive;
`0xc4` there yields the AES ciphertext view), and carve-flash
handles pre-write headers, emits populated metadata windows, and
locates the overlay blob by magic+size-field with the table offset
as primary expectation.
`sensel-tools/extract-overlays/extract-overlays.py` converts overlay
flash dumps into `.senselmap` interchange files,
`sensel-tools/extract-factory-maps/extract-factory-maps.py` carves the
factory contact maps embedded in `application.bin`, and
`sensel-tools/repack-sensel/repack-sensel.py` re-encrypts a plaintext
application image into a `.sensel` update file (AES-256-ECB, static key
from `boot-factory.bin`, round-trip self-tested),
`sensel-tools/repack-sensel/simulate-flash.py` runs a `.sensel` file
through an in-memory model of the host update flow + boot chain-boot
state machine (header magics, trial-boot/seal, anti-brick fallback,
vector-table sanity) without hardware, and
`sensel-tools/flash-firmware/` builds `sensel-flash-firmware` — an
experimental update tool implementing the IL-verified SenselApp sequence
(pre-header → 0xc8 → 2048B-chunked 0xc4 stream → ciphertext readback
verify → committed header → 0xc8 → reconnect check). Dry-run is the
default; hardware access is gated behind --probe / --enter-boot /
--flash --yes.

> **WARNING: `sensel-flash-firmware` has never been run on hardware.**
> `--flash` rewrites the application firmware image in flash; `--probe`
> is read-only; `--enter-boot`/`--commit-return` write the flash header
> and reset the device. All hardware modes print a prominent warning
> before touching the device. Do not use on a device until the staged
> evaluation (probe → boot transition → same-version sidegrade) is
> deliberately performed.

| artifact | flash range | content |
|---|---|---|
| `firmware/fullflash.bin` | `0x08000000`–`0x0807ffff` (512 KB) | raw two-pass-verified flash dump (file offset 0 = flash base; `[458624,458752)` is the `0xff`-filled unreadable boundary zone); SHA-256 identical to the original extraction — flash content is bit-stable across sessions |
| `firmware/boot-factory.bin` | `0x08000000`–`0x0801ffff` (128 KB) | boot/factory image — self-contained factory/update firmware whose register defaults report 0.6.22, with chain-boot arbitration; not a minimal bootloader |
| `firmware/application.bin` | `0x0802b000`–`0x0805c29f` (201,376 B) | application firmware 0.19.216 (`release/v0.19`, build 2019-11-25, commit `21a94c4`) |
| `firmware/calibration.bin` | `cali` region | per-device factory calibration (176-byte length field, 52 populated bytes on this unit; first 72 B copied to RAM by loader `0x080479dc`, cubic LUT coefficients decoded; `+0x44` = per-pixel correction-table pointer into the window) |
| `firmware/serial-info.bin` | `snv1` region | serial-number blob — no firmware consumer in either image; host-read-only factory data |
| `firmware/overlays.bin` | `0x08070000`+ | overlay-contact-map region (header + slot directory decoded) |

## Analysis infrastructure

A purpose-built pipeline lives in
[`sensel-tools/firmware-analysis/`](sensel-tools/firmware-analysis/):
Capstone recursive-descent/xref analyzer (`fwanalyze.py`), jump-table
and indirect-call recovery (`fwflow.py`), gap byte classification
(`fwclassify.py`), GNU-objdump differential regression tooling,
rizin bootstrap/annotation export, peripheral-access reporting, a
const-propagation RAM-access/blx scanner (`fwramscan.py`), fragment
census/labelling and data-island scans for the unresolved mass
(`fragcensus.py`/`fraglabel.py`/`dataislands.py`), and an
end-to-end `validate_phase1.py` check. Ground truth: canonical memory
map, vector tables, and a SQLite xref database under
[`firmware/analysis/`](firmware/analysis/README.md). Code coverage:
application **78.34%** / boot 76.48% classified (boot 789 + app 832
functions) — both figures reflect seed passes that fed
prologue-, TBB-case-, branch-target-, and pointer-table-callback-
recovered entries into the analyzer (`EXPLICIT_SEEDS`), cascading
`bl`-target discovery through the formerly-truncated fragments;
remaining unresolved is the decoded data bank + element table +
~3.9 KB (app) / ~21.6 KB (boot, mostly proven-dead + data)
residual (`app-code-map.md`, `boot-code-map.md`).

## Component status

### Boot / factory image — complete

Chain-boot decision order, hardcoded-MSP vectoring, application
validation seal, host-triggered transitions, and the DFU/RDP controls
are fully mapped in
[`firmware/analysis/boot-update-state-machine.md`](firmware/analysis/boot-update-state-machine.md)
and [`firmware/boot-factory.md`](firmware/boot-factory.md).

- **No secure boot** — chain-boot checks magic/state words only; no
  signature, digest, or anti-rollback on the application image.
- **Standalone USB personality** — the boot image carries its own
  composite device (CDC virtual COM + HID mouse/consumer + USB-MIDI
  + 2 vendor HID, config descriptor `0x0801efba`) for the host
  update tool, plus GPIO pin-init tables for board power-management
  pins — decoded in
  [`firmware/analysis/boot-tables.md`](firmware/analysis/boot-tables.md).
- **MCU is STM32F3** (F303xE-class, ~0.93 confidence).
- DFU entry proven (`0xed`=1 → `0xdeadbeef` sentinel at `0x2000fff8` →
  system reset → ROM bootloader); `0xc9`=1 arms RDP level 1.
- `.data`/`.bss`/SP map recovered; dispatch tables at `0x200003dc` /
  `0x200003f8` are compile-time `.data`.

### Application image core — complete

Startup, C-runtime memory model, and the dispatch architecture are
fully recovered.

- Both `Reset_Handler`s set SP `0x2000fff8` (doubling as the DFU
  sentinel), copy `.data` from flash (app `0x0805af70`→`0x20000000`
  size `0x1328`; boot `0x0801f2a0`→`0x20000000` size `0x4e4`), zero
  `.bss` (app to `0x2000fbbc`, boot to `0x2000d26c`).
- **Every dispatch table is compile-time `.data`** — overlay
  descriptors `0x2000039c` (17×0x28), USB EP callbacks
  `0x20001218`/`0x20001238`, boot tables. The only runtime
  registration found is the IMU context pointer `0x2000c418`→
  `0x200017e8`.
- All indirect control flow is classified: 7 jump tables decoded,
  73 `blx` sites traced to their RAM structures.

### Crypto subsystem — complete

- **Update "encryption" is obfuscation**: AES-256-ECB with a
  compiled-in key for `0xc4`/`0xc7` flash reads/writes; boundary-mapped
  (key size 32, strict 16-byte-multiple length contract, error codes
  `0xc1d`/`0xc20`). The key is recoverable from readable boot flash.
- **All hash/MAC libraries are provably dead code** — MD5, SHA-1,
  SHA-256, HMAC exist in boot but exhaustive sweeps found zero
  reachable references; the application contains no crypto at all.
  A second dead module sits at `0x08004968`–`0x08007000`: a fully
  decoded CMAC-style firmware-authentication island (MAC verify
  `0x0800567a`, alg-select 0x18/0x20→AES-192/256 encrypt, errors
  `0xc1e`/`0xc20`) whose only entry is called solely from the dead
  crypto cluster — production updates never run it.
- No cross-image calls except the documented `0x0802b004` chain-boot
  vector load.

### USB device stack — complete

7-interface IAD composite (CDC "Sensel Dev Port" + MIDI + 4 HID
functions) on the ST STM32F3 USB-FS-Device library; **no EP0 vendor
path** — all protocol traffic is CDC bulk or HID reports. EP interrupt
dispatch, the `DEVICE_PROP` table, descriptor getters, and the init
chain are mapped (details in the analysis journal, phase-6 entries).
The full compiled-in descriptor bank is mapped in
[`firmware/analysis/usb-descriptors.md`](firmware/analysis/usb-descriptors.md):
249-byte config descriptor `0x0805a8a4` (all 7 interfaces +
endpoints), string table with runtime-generated iSerial
(`0x200011f0`), three live HID report descriptors covering report
IDs {1–9}, class-ops/EP callback tables at `0x0805bf00`–`0x0805c29c`,
a ~1.2 KB dead alternate HID descriptor set at `0x080580ba` (incl.
ten identical 75-byte gamepad descriptors — abandoned per-instance
pool), and the keyboard keymap `0x08057f00`–`0x08058088`.

### Serial transport protocol — complete

Dev Port framing, opcode dispatch (`0x08030132`: bit7→read,
`<0x80`+byte2==0→extended handler `0x0802e82c`, else write), and the
checksum semantics are decoded; see [`sensel-docs/protocol.md`](sensel-docs/protocol.md).

### Register protocol — complete

256-entry table indexed by register address (app `0x08057738`/159 regs,
boot `0x0801e5b4`/146), register file = 256-byte array at `0x2000179c`,
write engine `0x0802f608` with lane assembly, per-register bounds, and
status via `0xec`; read engines `0x0802f068`/`0x0802e82c` with refresh
hooks; special-register hooks (`0xe0` soft-reset defaults, `0xed` DFU,
`0xc9` RDP, `0xc8` app-only reset). Special-case semantics: `0xd1` is
a read-only status flag (writes rejected — real mode transitions go
through `0xed`/internal paths); `0xd3` is the async contact-event
frame enable described above; `0xe1` FORCEPAD_ENABLE is a stored-but-
unused flag with zero firmware readers; `0xe2` is the tagged-blob
fetch whose tag is written via `0xe3`/`0xe4` (u16 at file `0x8e`) —
identified tag families `0x16`–`0x19` config constants, `0x40`–`0x42`
solver normalization scalars, `0x43`–`0x46` auto-ranging
normalization state (f32 divisors + EMA'd gains — host-readable
AGC telemetry). See
[`sensel-docs/registers.md`](sensel-docs/registers.md).

### Overlay / mode system — complete

- **Mode descriptor table decoded**: 17 records at `0x0805b30c`
  (stride 0x28) — name pointer, flag, u32 overlay signature, four
  lifecycle callbacks, 15-byte config tail.
- **All five embedded factory maps carved**: ART ×20, QWERTY ×79,
  DVORAK ×79, AZERTY ×80, BUCHLA ×315 at `0x080588d0`–`0x08059f36`,
  emitted as `.senselmap` by `extract-factory-maps`.
- **Compiled-in data bank fully mapped** (`0x08057000`–`0x0805c29c`):
  per-mode factory record tables — MIDI_PIANO 19×20 B key records
  `0x08057c60`, GAMEPAD cb3 blob `0x08058498` (22×10 B presets +
  config header), MEDIA 33×20 B Innovator's records `0x08058590` +
  86×28 B element table `0x08054c98`, keyboard HID keymap
  `0x08057f00`, GPIO pin descriptors `0x08058470` (PB6/PD13/PF10),
  scan configs, build-info index — location map in
  [`data-tables.md`](firmware/analysis/data-tables.md), per-table
  consumers + host-use angles in
  [`data-usage.md`](firmware/analysis/data-usage.md).
- Flash overlay region (`0xc5`) header, slot directory, and on-device
  contents decoded; extraction tooling produces `.senselmap` files.
- Callback slot roles proven (boot-init / per-frame / mode-enter /
  mode-leave); `+4` = auto-detect flag, `+5..+8` = u32 overlay
  signature, 15-byte config tail = per-mode register defaults + two
  f32 channel coefficients — details in the overlay-engine decode
  below.
- **Overlay auto-detect decoded**: signature = 16-bit GPIO state of
  an MCP23S17-class SPI GPIO expander (dev `0x27`, GPIOA/B regs
  `0x12`/`0x13` read by `0x08044b48`; all-pin change-interrupt →
  EXTI10 re-arms the one-shot latch `0x20001458`); byte+5 = member
  slot | keyboard-layout id, byte+6 = product family; the same u16
  surfaces to host as reg `0xf2` HALL_EFFECT_STATUS. Hall-array
  geometry verified on hardware: two rows — top edge 12 sensors
  `A0 A1 A2 A3 A4 A5 A6 A7 B0 B1 B2 B3` left→right, bottom edge 4
  sparse sensors `B4 B6 B7 B5` clustered under top positions A1–B2.
- **Widget hit-test engine decoded**: `0x08040694` tests `{f32 x,y,
  w,h, u8 shape, u8 rot}` records (rotation-aware, shape dispatch
  2/3/4/default→rounded-rect). Flash element tables: `0x08057058`
  = Buchla Overlay mode idx16 — 35×28B records (34 widgets +
  background catch-all); `0x08053e60` = MIDI_PIANO — 38×28B records
  encoding piano-key geometry (white/black key layout); and the
  element-descriptor region `0x08054000`–`0x08057000` — per-mode
  28B `{x,y,w,h mm, 0, elem-obj ptr, grid-cell ptr}` records,
  including three 79-record keyboard blocks (`0x08055650`/
  `0x08055ef4`/`0x08056798`) carrying verified ANSI geometry per
  layout (QWERTY/DVORAK/AZERTY; spacebar 69.99×34.33 mm).
  Type-5
  widgets are live LED emitters via dispatcher `0x8040a54` case 5 →
  `0x08042ed0` (iterates 5-byte records, publishes effect params
  `0x20001428`–`0x20001434`, drives LED strip buffer `0x2000c3dc`).
  MIDI_PIANO cb3 `0x0803fe4c` copies 19×20-byte records verbatim
  from flash `0x08057c60` to the shared widget grid `0x2000cc18` —
  each 20-byte record is two 10-byte key sub-records
  `{type, key-group, modifier, MIDI note, index, tag}` covering the
  38 piano keys (10 black, 15 white, non-pitched controls); a dir
  overlay at offset `0x26` applies ≤16 user note-remaps before the
  flash geometry table `0x08053e60` is committed.

### Flash storage subsystem — complete

All logical windows (`0xc0`–`0xc7`, `0xca`, `0xe2`), static/dynamic
region size tables, and the windowed read/write engines are mapped,
including proven write-path weaknesses (missing bounds/page guards,
advisory checksums, error swallowing). Calibration and serial-info
structures are decoded. `0xca` is an undocumented raw flash-page-0
writer hitting the boot image with no bounds check — never-probe,
documented in `sensel-docs/registers.md`.
The 9 device-settings bytes are fully mapped: copied to
`0x200002f8` by `0x08038bdc`; bytes [2],[3] → `0x20000278/9`
(XY-range pair), [4] → `0x20000231` + subtype-0x11 cell seeds,
[5] → `0x20000254` + aftertouch-accumulator reset + subtype-0x12
cell seeds, [6] high nibble → `0x2000140a` (0–15 selector),
[7] bitfield → curve-table index `0x200013dc` + flag `0x20000232`,
[8] → GPIOB pin13 drive at boot; bytes [0],[1] have no firmware
readers. `0xe2` blob fetch decoded:
tag written via `0xe3`/`0xe4` (u16 at file `0x8e`) → RAM ring `0x2000f884`
(cap 30); identified tag families `0x16`–`0x19` config constants,
`0x40`–`0x42` solver normalization scalars, `0x43`–`0x46` f32
auto-ranging normalization state. The
`.senselmap` parser `0x08038d28` reads the flash overlay window
`0x08070000` (LE-word magic `0xedfefeca`), emitting 20-byte source records →
28-byte geometry at `0x20000644` + 10-byte events at `0x2000cc18`.
Slot-directory entries are raw little-endian flash pointers
dereferenced with no bounds check (only `!= -1` and first-word
version `> 0x10` are tested);
second flash parser `0x08038f20` handles 16-byte records. All 11
overlay slots have exactly one consumer family with proven
mode→slot→parser→commit routing (QWERTY/Piano/MusicProd/DrumPad/
Art/Gaming/VideoEditing/Buchla via dir-readers, CUSTOM via the
dual-dst parser, NoOverlay via boot-init `0x200002e8` subtype
dispatch, Morph settings via `0x08038bdc`); missing/corrupt slots
silently fall back to the factory map in `0x2000cc18` — except
CUSTOM, which goes inert (count 0 gates the scan engine). Slot
validation is thin by design: sentinel magic + non-`0xffffffff`
dir/version words only; the settings reader alone adds a loose
slot-pointer window check, and no consumer validates slot length
or dst bounds. The window-`0xc5` write path (host `.senselmap`→flash) is the
generic engine `0x08038abc`: immediate per-page erase+program at
`0x08070000+` with no format validation on write — validity is
enforced consume-side only (`0xedfefeca` magic, slot version gates).
Boot AES paths proven: `0xc4` decrypt-then-program, `0xc1`
encrypt-on-read, `0xc7` vestigial; app writer `0x08038abc` returns 0
for `0xc4`/`0xc7` with unbounded u32 window offset.

### Sensor acquisition / contact pipeline — complete

Full path mapped in
[`firmware/analysis/sensor-pipeline.md`](firmware/analysis/sensor-pipeline.md):
TIM2-paced scan clock (~123 Hz update IRQ, ~1 MHz CNT timebase) →
ADC1–4 dual-simultaneous polled acquisition (CDR reads, no DMA) →
per-channel baseline deltas → oversampled column-major u16 matrix →
watershed-style flood-label contact pipeline (77-byte per-label stat
records at `0x2000b164`) with register-file thresholds → 47-byte
contact records (stride `0x2F`) → frame serializers. Matrix geometry
is mode-selected: 12-byte config records at `0x08057528` give
53×93 / 27×47 / 14×24 per SCAN_DETAIL (default 27×47). Contact params
confirmed as registers `0x40`–`0x55`; reg `0x4b` = CONTACTS_MASK
bitmask with per-field compute vs wire gates: bits 0 (ellipse) and
2 (bounding box) gate the finalize compute paths, while bits 1
(deltas) and 3 (peak) are computed unconditionally by the
association matcher/finalizer and only gate wire emission.
Calibration blob (72 bytes at flash `0x08020000`, `"cali"`/`"cal1"`
magic gates) feeds scale factors and a 128-entry cubic LUT in CCM
SRAM `0x10003d40` consumed by calibrator `0x080478e4` at ~20
pipeline sites. The `26 00` scan-frame producer `0x0802fe2c` emits
TT `0x03`/`0x09`/`0x0a` frames whose payload multiplexes contacts,
accelerometer, and two RLE streams — pressure `0x08031ba4` (varint
zero-run/delta codec, base offset + optional LUT calibration) and
labels `0x08031fa4` (label-LUT remap, bit7 run chaining).

**Per-channel position pipeline** (parallel stage fed by the same
scan data): a contiguous 16-channel arena `0x2000d978`–`0x2000efb8`
holds per-channel state — 296-byte filter configs, drift-compensator
baselines `0x2000ebf8`, EMA state `0x2000ecb8`, 28-byte geometry
records `0x2000edf8` (6×f32 + u32 tick), aux table `0x2000efb8`.
Reg writes `0x34`–`0x37` (FILTER_XY_BETA/FCMIN/FORCE_MODIFIER)
rebuild the whole bank via `0x08047450`, which reads the stored
coefficients from the register file, normalizes them to f32
(÷10000, ÷10) and registers computed scalars as `0xe2`-fetchable
blobs `0x40`–`0x42`. Per-frame dispatcher `0x08046a60` gates four
variants on the `0x4c` processing-mode bitfield: `0x08046518`
adaptive dual-EMA (f64 `α = 1−f(dt·coef)`, dt from TIM2 tick
`0x20001374`, coefs `0x34`×0.002/`0x35`×0.0002), `0x080466c0`
dual-anchor position solver (confidence-gated drift compensator +
soft deadzones 64/256 + 192.0 separation gate → u16 positions),
`0x08046408` deadzone/gain/jump-reject filter, `0x08046018` motion
estimator. Reg `0xd3` (writable u8, file `0x88`) is the async
contact-event enable: latched to `0x2000140b`, consumed by emitter
`0x0803d924` which stamps contact records TT `0x09` (async) vs
`0x03` (polled `0x26` path); events emit on channel 5 of the USB
device FS channel mux (`0x40006000` PMA window + `*0x40005c50`
base, 8-byte descriptors).

### Peripheral subsystems — complete

- Peripheral inventory complete
  ([`peripheral-access-report.md`](firmware/analysis/generated/peripheral-access-report.md)):
  RCC/FLASH/DMA1/EXTI/SYSCFG/USART1-3/UART4-5/USB-FS+PMA/TIM1,2,3,4,6,7,8/
  ADC/SPI3/I2C1 confirmed; DMA2, I2C2/3, SPI1/2/4, CAN, DAC,
  watchdogs have no recovered evidence (coverage-qualified). TSC is
  confirmed unused — no TSC base literal exists image-wide; IRQ8
  handler `0x0803a4ed` is a pure EXTI2 PF2 power-button debounce.
- USB device FS + PMA decoded; ST `STM32F3 USB-FS-Device` stack with
  RAM endpoint-callback tables.
- Hall/button/overlay-ID via SPI3 MCP23S17-class GPIO expander
  (dev `0x27`: IODIR/IPOL/INTCON/IOCON/GPPU/GPINTEN/GPIO register
  map proven; GPIOA/B = signature + hall, all-pin change-interrupt →
  EXTI10), battery via ADC VREFINT-ratio on PC12 divider,
  LIS2DH/LIS3DH accelerometer on I2C1, 27-channel LED strip on I2C1
  driver ICs (`0x32`+n), flash-option status — all decoded. No PMIC,
  no temperature sensor, no suspend mode.
- Self-test registers `0xf5`–`0xfb` mechanism proven (rows = SPI3
  strobes `0x5f`/`0x5e`, cols = `0x00`/`0x5d`).
- USART1 carries the host register-engine protocol; `0xd5` streams the
  158-byte build-info block (version/commit/date strings at
  `0x08057b38`). USART2 is the BLE module link: 115200 8N1, DMA ch6/7,
  144-byte RX ring, IRQ38 (error-flag janitor only — protocol is
  polled). Wire protocol fully decoded — query `0x81 <reg>`
  (`0x08038420`; `0xb0`/`0xb1` → 1-byte version, `0xb9` → 4-byte
  serial), framed writes `{0x01,0xb2,cmd,len,payload,0x00}`
  (`0x080383e0`) and `{0x01,cmd,len,payload,tail}` (`0x08038444`),
  raw payload tunnel `0x08038398` for `0xb6`/`0xb9` writes (`0xb6`
  returns a 6-byte module reply forwarded verbatim to the host —
  the SenselApp `response6` SLIP decode); `0xb5` is a ~300 ms PD2
  GPIO strobe (`0x0803861c`), not a UART frame. The link carries
  **live output mirrors**, not just DFU: `{0x01,0xb2,cmd,…}` frames —
  cmd1 = 8-byte HID report staging (`0x200013d4`), cmd2 = 19-byte
  USB HID EP3 report buffer (`0x2000c6fc`), cmd3 = ≤64-byte chunks
  drained from the USB-MIDI IN ring `0x2000c5dc` (EP `0x84`) — i.e.
  BLE mirrors the HID report and the entire MIDI output stream —
  all gated by claim flag
  `0x200013c1` (set on `0xb3` write success via `0x08038378`,
  cleared by a PD2-pulse reset path `0x08045974`). TIM7 `0x080386b0`
  runs the autonomous handshake: `0xb3` pair frames when unclaimed,
  `0x81` polls expecting reply byte `2` → ready flag `0x200013c3`,
  module-reset GPIO pulse after ~30 failures; BLE state drives the
  LED strip. Host transactions arm a ~7.5 s window (`ARR=7500`).
  No AT/HCI/SLIP on the live path (SLIP only inside the `0xb6` DFU
  tunnel); USART3/4/5 unused.
- Reg `0xf4` speaker-test routes GPIOB PB6 to TIM8_CH1 PWM
  (`0x40013400`, ~1 kHz) through `0x0804313c`→`0x08039734`; the GPIO
  pulse generator `0x08043074` (PB6 BSRR/BRR, 1 ms clicks, double-
  click, 2.5 kHz burst) is called from ~70 sites across the keyboard,
  type-4, and gamepad emitters — acoustic feedback fires on ordinary
  touch/key events, not only via host registers. No DAC/I2S/codec —
  actuator-class output only.
- Haptics/acoustic output: reg `0x68` copies a u32 timestamp; `0x6e`
  is a bare `bx lr` no-op. GPIOB PB6 is configured push-pull,
  no-pull, idle-low at boot and is pulsed **autonomously** on
  ordinary touch events — keyboard key-press paths (~20 sites),
  gamepad button edges, PTP tap-clicks, joystick widgets — via
  `0x08043074` (patterns 0–3), not only through host registers.
  Type-4 subtype-9 widgets (the dedicated haptic FSM) exist only
  via user `.senselmap` uploads; no factory mode instantiates
  them. Hardware-verified: `0xf4` produces an audible
  high-pitched tone (TIM8 PWM arm), `0x66` produces faint PB6
  click bursts — piezo populated; two fixed signals
  only, no pitch/amplitude control in stock firmware
  (journal `mode-control-registers`).
- nRF51822 BLE module identity inferred from UART/wiring evidence,
  not firmware-confirmed (module is a separate chip). **GATT census
  collected** (journal `ble-gatt-census`, `sensel-ble` tool):
  advertisement `Morph-1850` with UUIDs `0x1812`+`0x0e5a`, no HID
  service in GATT (advertising-only), DIS service mfr "Sensel" /
  self-assigned PnP VID `0x2c2f`, vendor service
  `03b80e5a-ede8-4b33-a751-6ce34ec4c700` with UART-style RX/TX pair
  (handle 15 read+notify, handle 18 write, shared UUID
  `7772e5db-…`). Notify requires bonding; no data observed — module
  likely gates streaming behind an activation write. The decoded
  USART2 protocol — flow-controlled UART, framed coprocessor
  register ops, live HID-report/USB-MIDI output mirroring, and a
  legacy-Nordic-DFU path (`0xb5` GPIO strobe + `0xb6` SLIP tunnel) —
  is consistent with an nRF51-era module; internal BLE stack
  remains HW-blocked.
- Vector table fully decoded against the F303xE IRQ map — the
  multiplexed/shared IRQ layout is further family confirmation.

### Runtime overlay engine — complete

Full decode in
[`firmware/analysis/overlay-engine.md`](firmware/analysis/overlay-engine.md):
all 17 modes share one architecture — mode-enter repacks a contact map
into RAM `0x2000cc18`, per-frame cb runs the shared contact-scan engine
`0x08041790` → type dispatcher → USB HID EP3 / USB MIDI EP `0x84` / BLE
mirror, with LED strip feedback always live. Factory maps confirmed
consumed (ART/Buchla direct, keyboards → 53×32 bitmap via rasterizer
`0x08041d20`, CUSTOM parses uploaded `.senselmap`). PTP is a Windows
Precision Touchpad HID digitizer builder. The type dispatcher
`0x08040a54` routes overlay types 0–6 to fully decoded emitters:
keyboard→HID EP3, MIDI pad→USB-MIDI EP `0x84` (192B ring), gamepad→
HID state `0x20001460` → dedicated gamepad HID **EP `0x87`** 7-byte
report, media/touch→MIDI-touch + 15B digitizer EP
`0x85`, type4 composite subtypes {3,4 single/multi-pointer, 5
joystick EP `0x83`, 8 ten-slot multitouch `0x2000f080`→EP `0x85`,
9 haptic GPIOB PB6 pulse patterns}, type5 LED→strip + effect-mode
registers + global sensitivity override consumed by emitters
types 0/1/3 (its widget handler `0x08042ed0` publishes effect
params `0x20001428`–`0x20001434` and drives the LED strip buffer
`0x2000c3dc`; hit-tested against the mode's flash element table —
Buchla `0x08057058`, MIDI_PIANO `0x08053e60`, or a keyboard
descriptor block), type6 no-op. Type-0 keyboard and type-1 MIDI emitters
fully subtype-decoded (tbb tables: 11 and 21 behaviors incl.
velocity keys, SysEx, Program Change). Descriptor `+4` =
auto-detect flag, `+5..+8` = u32 overlay signature,
config tail = per-mode register defaults + two f32 channel
coefficients; Buchla byte0 = element type {1 pad, 3 grid, 5 LED}.
Host `.senselmap`→flash writes use the generic window-`0xc5` engine
`0x08038abc` — immediate per-page erase+program at `0x08070000+`, no
format validation on write. Chord-latch bytes `0x20000c03`/
`0x20001424`/`0x20001425` are widget params injected into type-4
records at mode entry (`0x08042a84`); the chord poller
`0x0804821c` runs the shared scan engine `0x08041790` over a
dedicated 20-entry flash table `0x080553d0` with positional
hit-test callback `0x08047d11`. SysEx emitters byte-exact:
`0x0803a690` (F0 00 02 04 1D…F7) and `0x0803a8e0` (F0 7E 7F 04…F7,
MIDI Real-Time Device Control); SysEx message families decoded — host→device `F0 7E 7F 06 01` = Universal
Non-Real-Time Identity Request, reply `F0 7E 7F 06 02 …` carries mfr ID
`00 02 1D` (Sensel); vendor-private `F0 00 02 1D … F7` family with named
sub-ops; MMC/RT control absent (see architecture.md §SysEx).

## Documentation map

- Image analyses: [`firmware/boot-factory.md`](firmware/boot-factory.md),
  [`firmware/application.md`](firmware/application.md)
- Artifact notes: [`firmware/calibration.md`](firmware/calibration.md),
  [`firmware/serial-info.md`](firmware/serial-info.md),
  [`firmware/overlays.md`](firmware/overlays.md)
- Analysis infrastructure: [`firmware/analysis/`](firmware/analysis/README.md)
  (memory map, journal, state machine, generated reports)
- Subsystem decodes:
  [`architecture.md`](firmware/analysis/architecture.md) (system
  overview + sequence diagrams),
  [`sensor-pipeline.md`](firmware/analysis/sensor-pipeline.md),
  [`overlay-engine.md`](firmware/analysis/overlay-engine.md),
  [`boot-update-state-machine.md`](firmware/analysis/boot-update-state-machine.md),
  [`usb-descriptors.md`](firmware/analysis/usb-descriptors.md),
  [`data-tables.md`](firmware/analysis/data-tables.md),
  [`data-usage.md`](firmware/analysis/data-usage.md),
  [`boot-tables.md`](firmware/analysis/boot-tables.md),
  [`boot-code-map.md`](firmware/analysis/boot-code-map.md),
  [`app-code-map.md`](firmware/analysis/app-code-map.md),
  [`pseudocode/`](firmware/pseudocode/) (curated pseudo-C
  specs of the documented subsystem semantics),
  [`ghidra/`](firmware/ghidra/) (Ghidra-decompiled function tree,
  gitignored)
- Host-facing docs: [`sensel-docs/hardware.md`](sensel-docs/hardware.md),
  [`sensel-docs/protocol.md`](sensel-docs/protocol.md),
  [`sensel-docs/registers.md`](sensel-docs/registers.md),
  [`sensel-docs/firmware.md`](sensel-docs/firmware.md)

## Remaining work

All planned components are decoded to complete; only bounded
residual crumbs and the final integration pass remain.

**Open crumbs** (all small, none blocking):

- `calibration.bin` 124-byte tail — erased on this unit; only a
  multi-unit factory-provisioning question remains (the 32 KB `cali`
  window body is verified fully erased in the full-flash dump).
- BLE module notify/write semantics — GATT census collected
  (`Morph-1850`, UART-style handle-15/18 pair, advertising-only
  `0x1812`); no notifications observed on a bonded link — the
  module likely gates streaming behind an activation write;
  module firmware is a separate chip, internals HW-blocked.

**Status**: analysis complete — no further firmware-side work is
planned. Cross-image integration is delivered in
[`firmware/analysis/architecture.md`](firmware/analysis/architecture.md)
(system overview + sequence diagrams); what remains open is listed
above.

**Coverage — present state.** The recursive-descent classifier
(`generated/coverage-report.md`) reports application **78.34%**
classified code / 16.0% bytes unresolved (32,133 B) and boot
76.48% / 16.5% (21,582 B). Both figures follow seed passes:
prologue-, TBB-case-, direct-branch-target, and pointer-table-
callback entries inside unresolved fragments were added to
`EXPLICIT_SEEDS` (51+30+1+168+54 app, 52+14+161+26 boot — the
branch-target and callback-table passes were the last structured
entry channels and reached fixpoint), and recursive descent
cascaded through their `bl` targets — function counts are now
832 (app) and 789 (boot). The remaining app unresolved is
accounted for (`app-code-map.md`): **~28.3 KB decoded data** (the
`0x08057000`–`0x0805c29c` bank mapped with consumers in
`data-tables.md`/`data-usage.md` + the `0x08054000`–`0x08057000`
element-descriptor table) and **~3.9 KB** of verified dead code,
literal pools, and branch-unreachable fragment tails — a full
inbound-reachability audit found zero static callers, pointers,
vector entries, or xrefs into any priority fragment (dead aeabi
soft-float residue, a dead printf-engine piece `0x0804dafc`,
unreachable widget/mode bodies) — no undiscovered subsystems.
Boot's ~21.6 KB unresolved has now been
mapped at subsystem level (`boot-code-map.md`): ~12.3 KB is
**proven-dead** — the crypto cluster `0x08007000`–`0x0800adff`
(SHA-256 module + second hash-round impl + HMAC wrappers +
bit-manipulation support), the zero-caller island
`0x08010000`–`0x08011000`, and the decoded-but-dead
firmware-authentication island `0x08004968`–`0x08007000` —
~5.1 KB live fragments (mostly <256 B classifier blind spots;
the true live residue is ~1.2 KB of small tails below
`0x08004968` plus mid-library/compiler-rt/USB tails), and
~4.1 KB decoded data — and the boot carries the
**same full
firmware codebase** as the app: AES-256 crypto (S-box
`0x08001bec`; the hash libraries are dead code), a TLV/record
parser library, DMA/UART drivers (**USART1 enabled unconditionally
at boot, 115200 baud, vectored USART1/USART2 + DMA IRQ handlers**),
64-bit math helpers, the USB device stack, and the register
protocol — minus the sensor pipeline. The `0xc4`/`0xc7` register handler `0x08018718`
drives a six-stage AES+flash pipeline (`0x080186c4` → stages
`0x080024d0`–`0x08002764`). The tail data bank (`0x0801e900`–
`0x0801f700`) is fully decoded (`boot-tables.md`): two GPIO pin-init
tables and a complete standalone USB device personality — 6-interface
config descriptor (CDC virtual COM + HID mouse/consumer + USB-MIDI +
2 vendor HID), HID report descriptors, string table, and descriptor
registry — i.e. the update-mode USB identity the host flasher
enumerates.

The classifier's unresolved control-flow items are all identified
categories, not mysteries: app — 59 items dominated by
runtime-callback `blx`-through-RAM sites (mode-descriptor
accessors, C runtime init/fini walkers, USB ops-struct callbacks)
plus computed calls; boot — 54 items (33 runtime-callback `blx`,
12 data-in-code false positives, computed branches/calls).

## Caveats

- All analysis is static; hardware interaction has been read-only.
- Firmware binaries and full disassembly listings are uncommitted
  (copyright); analysis artifacts carry confidence markers in the
  journal.
- Coverage-qualified claims are marked as such; "proven" claims cite
  instruction-level evidence.
