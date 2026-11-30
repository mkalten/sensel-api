# Data-bank usage — who consumes each compiled-in table, how, where, when — and how we can use it

Companion to `data-tables.md` (which maps *where* everything lives)
and `usb-descriptors.md`. This document answers four questions per
table: **who** reads it, **how** the data flows, **where** it lands
at runtime, **when** it is consumed — plus **how we can exploit it**
(host tooling, overlay crafting, clean-room reimplementation,
firmware modding). Confidence markers as usual.

---

## 1. Mode descriptor table — `0x0805b30c` (17 × 0x28 B = 680 B)

- **Where**: flash `0x0805b30c`; bulk-copied to RAM `0x2000039c` at
  boot/init.
- **Who**: the overlay/mode engine — auto-detect poll, mode-switch
  dispatcher, and every mode's lifecycle callbacks (cb1–cb4 fully
  enumerated in `overlay-engine.md`).
- **How**: each 0x28-byte record = `{name?, sig{member,family},
  cb1..cb4, cfg_tail[15]}`. The poll compares `sig` bytes verbatim
  against expander GPIO reads; on match (or host mode-set) the
  engine runs cb-teardown → flash-slot dir-reader → cb3 init →
  cb4 arm.
- **When**: once at boot (RAM copy); sig poll on overlay-ID change;
  cb3/cb4 on every mode transition; cb2 stubs on event dispatch.
- **How we can use it**:
  - **Predict transition side-effects** — e.g. MEDIA cb1 is a
    `bx lr` stub (no boot work), CUSTOM has no factory fallback and
    goes inert without its flash slot. Host tooling can warn before
    a mode switch that will drop state.
  - **Clean-room mode engine** — the 15-byte config tails are
    per-mode register defaults + two f32 channel coefficients; a
    reimplementation needs nothing else.
  - **Overlay-ID research** — sig = `{member, family}` byte pairs
    matched against expander regs 0x12/0x13; byte+5 doubles as
    keyboard-layout id for family `0x38`. Documents exactly which
    physical overlay selects which mode.

## 2. USB descriptor bank — `0x0805a6cc`–`0x0805ab9d` + tail `0x0805bf00`–`0x0805c29c`

- **Where**: flash descriptor block + `.data` tail copied to RAM at
  boot (its embedded `0x2000xxxx` pointers prove the copy).
- **Who**: the USB device stack — enumeration, HID class driver,
  CDC/MIDI/PTP class handlers; string fetcher for `0xd5`-adjacent
  USB strings.
- **How**: config descriptor (249 B) declares 7 interfaces/EPs;
  three live HID report descriptors + class descriptors pair report
  IDs {1–9} to endpoints `0x83`/`0x85`/`0x87`; endpoint buffer
  records and class-ops callback tables live in the tail.
- **When**: enumeration + every USB transfer; report descriptors are
  fetched by the host at `GET_DESCRIPTOR` time.
- **How we can use it**:
  - **Write host drivers with zero probing** — exact interface map,
    EP addresses, packet sizes, poll intervals, report-ID layout.
  - **Decode HID reports offline** — report IDs {1–9} map to
    gamepad/digitizer/consumer usages; `sensel-tools` can parse
    captures without a device.
  - **iSerial mystery solved** — serial string is a *runtime* RAM
    string `0x200011f0`, generated at boot; that's why USB enum
    never shows `snv1`. The `0xc2` window remains the only serial
    path.
  - **Dead HID set = negative evidence** — ten identical 75 B
    gamepad descriptors with zero refs confirm no hidden
    multi-gamepad variant is reachable.

## 3. Keyboard HID keymap — `0x08057f00`–`0x08058088`

- **Where**: flash; referenced once from `0x0804241c`.
- **Who**: type-0 keyboard emitter path (`0x0803de8c` tbb dispatch →
  HID sink `0x0803dbfc`).
- **How**: overlay-cell records map position → USB HID usage
  (`0x1e`, `0x24`–`0x33` = keyboard usages; `0xa5` = consumer
  control, `0xdf` special). Press events look up the cell's record
  and emit the mapped usage.
- **When**: per key press/release while a keyboard-family overlay
  (QWERTY/DVORAK/AZERTY/CUSTOM) is active.
- **How we can use it**:
  - **Predict HID reports** — given a `.senselmap` cell layout, we
    can compute exactly which HID report each physical position
    produces; enables host-side key prediction and overlay
    validation without hardware.
  - **Decode user keyboard overlays** — the factory keymap is the
    reference for interpreting custom overlay cell records.
  - **Extract layouts** — QWERTY/DVORAK/AZERTY factory maps are
    carved at `0x080588d0`+; combined with this keymap they fully
    describe the stock keyboard behavior.

## 4. MIDI_PIANO records — `0x08057c60` + `0x08057be8`–`0x08057fb3`

- **Where**: flash tables referenced by PIANO cb paths and the
  `0x08051264`/`0x08051db0` literal pools (PTP/digitizer float code
  also touches the region for config defaults).
- **Who**: MIDI_PIANO mode — cb3 repacker (19×20 B verbatim copy →
  shared grid), hit-test engine, MIDI note emitter (ch 0).
- **How**: 19×20-byte records = two 10-byte key sub-records
  `{type, key-group, modifier, MIDI note, index, tag}` covering 38
  keys (10 black D4–A#5, 15 white C4–C6, non-pitched controls); a
  `0x26`-offset dir overlay applies ≤16 user note-remaps;
  `03 3c`-tagged records carry control/preset data.
- **Consumer chain (resolved)**: per-frame cb1 `0x0803fe34` runs the
  shared contact-scan engine `0x08041790(0, 0x08053e60, hitfn
  0x0803fdbd, 38)`. The hitfn loops the **38×28-byte geometry
  records at `0x08053e60`** — `{f32 x, f32 y, f32 w, f32 h` (mm),
  `u8 shape, u8 rot, u16 pad` (reads as f32 ≈0),
  `ptr→0x2000d05c+k·13` (13-byte runtime object; byte+1 = element
  state, hit-scan skips state≥3),
  `ptr→0x2000cc18+k·10` (the 10-byte key cell)}` — calling shared
  hit-test `0x08040694` per record and returning the key index.
  The record's second pointer lands exactly on the matching 10-byte
  grid cell, so index→cell→`{note, tag}` is a direct binding: the
  "20-byte record" is consumed as 10-byte cells, two per flash
  record. cb3's byte-wise path (`0x0803ff00`+) is a verbatim
  unaligned copy, not a permutation — earlier "repack" wording was
  wrong for this mode.
- **When**: mode enter (bulk copy + remap merge); per-note hit-test
  and MIDI emission during play.
- **How we can use it**:
  - **Piano-roll tooling** — the factory layout is the ground truth
    for decoding any user piano `.senselmap`; note numbers, key
    grouping, and modifier bits are all explicit.
  - **MIDI mapping validation** — verify that a custom overlay's
    cells produce the expected note numbers by comparing against
    these records.

## 5. MEDIA mode factory data — `0x08058590`–`0x0805882b` + `0x08054c98`–`0x08055600`

- **Where**: flash; 33×20 B Innovator's records + 86×28 B element
  records + 22×10 B preset records (in the GAMEPAD blob region —
  see §7).
- **Who**: MEDIA cb3 `0x08045b48` (mode enter), dir-reader
  `0x080390b0` (user `.senselmap` override), hit-test loop
  `0x08045c08`–`0x08045d04`, grid merge into `0x2000cc18`.
- **How**: on mode enter the 660 B record block is bulk-copied to
  `0x2000cc18+0x14`; the dir-reader overlays user records; the
  86-element table `{4×f32, u8 shape/rot/pad, ptr→0x2000d05c, ptr→grid}` drives
  a 53×93 matrix-cell hit-test (coords ÷1000.0, ±2/±4 margins);
  matched cells merge 20-byte records into the widget grid.
  Event bytes carry consumer-control usages (`0xa5` marker).
- **When**: mode enter (copy+merge); per-frame hit-test while
  MEDIA is active; consumer-key HID reports on press.
- **How we can use it**:
  - **Rosetta stone for `.senselmap`** — the only mode whose entire
    data path is decoded end-to-end; the record format here IS the
    upload format, so any user map can be parsed field-by-field.
  - **Consumer-control key prediction** — map physical cells →
    consumer usages (volume/play/etc.) for host-side automation.
  - **Template for other modes** — the same
    copy→override→hit-test→merge pipeline applies to every mode;
    MEDIA's decoded instance teaches the pattern for decoding the
    rest on demand.

## 6. GPIO pin descriptor table — `0x08058470`–`0x08058497`

- **Where**: flash; 3×12 B records `{u32 port, u32 cfg, u16 mask@+8,
  u8 pin@+0xa, u8 af@+0xb}` + u32 tail `0x0a`.
- **Who**: GPIO helpers `0x0802df4c`/`0x0802e020`/`0x0802e0e4`
  (dispatch on port base → RCC-enable `0x0804fc5c` → write
  `0x0804f730`/`0x0804f7ba`); indirect consumers = beep API
  `0x0804313c` (literal `0x08043188`), overlay-ID poll
  (`0x08044abc`/`0x08044b3c`), PB6 pulse generator `0x08043074`.
- **How**: callers pass a descriptor pointer + value; the helper
  decodes port/pin/AF and emits the right GPIO register writes.
- **When**: whenever firmware drives or reads PB6 (piezo/beep),
  PD13, or PF10 (expander bus AF5) — boot init, `0xf4`/`0x66`
  speaker regs, overlay-ID polling, ~30 overlay emitter haptic
  sites.
- **How we can use it**:
  - **Hardware truth** — definitive pin map for logic-analyzer or
    hardware-mod work: PB6 = piezo (live-verified audible),
    PD13 = overlay-ID poll input, PF10(AF5) = expander bus.
  - **Piezo control** — no flash tone table exists; the mechanism
    is TIM8_CH1 PWM ~1 kHz 50 % duty (`0xf4`, latched) + PB6
    bit-bang patterns (`0x66`, and ~30 overlay-event sites with
    hardcoded patterns 2/3). Custom melodies need firmware mod.
  - **Descriptor format** — reusable schema if more pin tables are
    found in undecoded regions.

## 7. GAMEPAD cb3 blob — `0x08058498`–`0x0805858f`

- **Where**: flash; literal `0x08045394` inside GAMEPAD cb3
  `0x080450c8`.
- **Who**: GAMEPAD mode enter path — repacker `0x080452xx`–
  `0x0804545c` does a 10 B-record pass AND a 20 B-record pass into
  widget grid `0x2000cc18`; 28 B tail `0x08058574`–`0x0805858f`
  unreferenced (dead space or blob tail fields).
- **How**: u32 config header (fields +0xc..+0x40) + 22×10 B
  preset/event records `{02 tt idx … 00 50}` ≈ GAMEPAD's 23 hit
  cells.
- **When**: mode enter only.
- **How we can use it**:
  - **Gamepad overlay ground truth** — button/event layout for the
    factory gamepad map; reference for decoding user gamepad
    overlays.
  - **Repacker pattern** — the dual 10 B/20 B pass is the template
    for how flash records become runtime widget-grid cells; applies
    to understanding every mode's cb3.

## 8. Build-info index + strings — `0x08057ab8`–`0x08057c2b`

- **Where**: flash; relative-offset index records over the
  `BUILD_*` string block.
- **Who**: `0xd5` register read path — the 158-byte build-info
  stream composition.
- **How**: index records point into `BUILD_DIRTY/TIME/USER/BRANCH/
  COMMIT` strings (`2019-11-25 07:07:13`, `Alex Grau`,
  `release/v0.19`, `21a94c4c`).
- **When**: when a host reads the device-info/build register.
- **How we can use it**:
  - **Version gating** — tools can detect exact firmware build
    (`release/v0.19` + commit) to gate features or flag mismatches.
  - **Provenance** — confirms the analyzed image is the retail
    v0.19 branch build.

## 9. Element/hit-test tables — `0x08057058` (Buchla), `0x08053e60`
(MIDI_PIANO), `0x08054c98` (MEDIA)

- **Where**: flash; three instances of the same 28 B record format.
- **Who**: per-mode hit-test engine — `0x08040694` record walker
  (shape dispatch 2/3/4/default→rounded-rect, rotation-aware
  `rot`/256×2π) called from each mode's cb2/hit_fn during touch
  frames.
- **How**: `{f32 x, y, w, h, u8 shape, u8 rot}` — hit_fn scans
  elements against contact coords each frame; MEDIA's variant adds
  grid pointers for cell-level merging.
- **When**: every touch/contact frame while the owning mode is
  active.
- **How we can use it**:
  - **Geometry validation** — compute exact hit regions for factory
    overlays; compare custom overlay geometry against factory
    behavior.
  - **Host-side touch prediction** — given contact coords, predict
    which element fires without hardware.
  - **Shape vocabulary** — the 2/3/4/default dispatch documents the
    complete set of hit-test primitives the overlay format supports.

## 10. Scan/matrix configs — `0x08057448`–`0x080576ff`

- **Where**: flash; ~120 references from the transport/scan layer.
- **Who**: sensor scan engine — SCAN_DETAIL geometry records consumed
  during frame acquisition (see `sensor-pipeline.md`).
- **How**: per-scan configuration records drive electrode muxing and
  sampling geometry.
- **When**: continuously while the sensor streams.
- **How we can use it**:
  - **Coordinate mapping** — decode the physical electrode layout to
    improve raw→mm calibration in host tools.
  - **Sensor-mode research** — alternative scan configs hint at
    unused sensing modes (already partially explored via `0x34`–
    `0x37` filter-bank rebuild).

## Low / negative value

- **Dead HID descriptor set** `0x080580ba`–`0x08058470` — zero refs;
  only confirms no hidden gamepad variant.
- **Sparse block** `0x080576e9`–`0x08057ab7` — zero refs, vestigial.
- **28 B tail** `0x08058574`–`0x0805858f` — unreferenced; possibly
  GAMEPAD blob tail fields or dead config.

## Practical takeaways for host work

1. **Piezo**: no flash tone table — `0x08058470` is the PB6 GPIO
   descriptor. Host control = `0xf4` (TIM8_CH1 ~1 kHz 50 % duty,
   latched) + `0x66` (PB6 pulse burst); overlay events add fixed
   click/double-click haptics per event type. Custom melodies need
   firmware mod.
2. **USB/HID**: report IDs {1–9} + descriptor bank = complete host
   driver spec; no probing required.
3. **Modes**: callback table predicts transition side-effects;
   CUSTOM's no-fallback is the main trap.
4. **Overlays**: keymap + piano + MEDIA records + element tables =
   factory ground truth for parsing and validating any `.senselmap`.
