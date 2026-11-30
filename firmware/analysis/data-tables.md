# Compiled-in data bank — `0x08057000`–`0x0805c29c`

Pointer-scan map of the application image's trailing data region (the
bulk of the classifier's "unresolved bytes"). Every sub-table below was
confirmed by at least one flash pointer or movw/movt reference unless
marked dead. See `usb-descriptors.md` for the USB subset decoded in
detail.

## Sub-table map

| range | content | consumers |
|---|---|---|
| `0x08057058`–`0x080573xx` | Buchla Overlay element table — 35×28 B `{f32 x,y,w,h, u8 shape, u8 rot}` hit-test records (34 widgets + background) | widget engine `0x08040694` via `0x080498e8`/`0x08049be0`/`0x0804a608`/`0x0804a70c` |
| `0x08057448`–`0x080576ff` | scan/matrix config tables — geometry records incl. the 12-byte SCAN_DETAIL configs at `0x08057528` | transport/dispatch `0x0802cxxx`–`0x0802dxxx` (~120 refs) |
| `0x080576e9`–`0x08057ab7` | mixed live/vestigial — **not zero-referenced**: contains the live **register-indirection table `0x08057738`** (constructed via movw at `0x0802f12a`/`0x0802f804`), bounds tables `0x08057698`/`0x080576e8`, and referenced structs `0x080576b8`/`0x08057708`/`0x08057758`; only parts are `ff`-filled vestigial slots | register engines `0x0802f608`/`0x0802f068` |
| `0x08057ab8`–`0x08057b37` | unidentified records ahead of the build-info strings — **no confirmed consumer**; the earlier "index records" mechanism was wrong (see below) | none found |
| `0x08057b38`–`0x08057c2b` | build-info string block — `BUILD_DIRTY=`, `DIRTY`, `BUILD_TIME=2019-11-25 07:07:13.987604`, `BUILD_USER=Alex Grau`, `BUILD_BRANCH=release/v0.19`, `BUILD_COMMIT=21a94c4c…` — source of the `0xd5` 158-byte build-info stream | `0xd5` handler `0x0802e4a8` — references every string **directly** (movw + literal slots), no index-record indirection |
| `0x08057be8`–`0x08057c2b` | **GPIO pin-descriptor records** (12-B stride family) — consumed by board/sensor init `fn_030994` (`0x08030994`, calledby `app_main`) and `fn_039a40` (`0x08039a40`, GPIO/expander pin init) via `gpio_write`/`gpio_pins_init`; **not** "factory event/key records" — the PTP/digitizer float-code refs are literal-pool slots, not table consumers | `0x08030994`/`0x08039a40` GPIO init |
| `0x08057c2c`–`0x08057de3` | **MIDI_PIANO key data** — incl. the 19×20 B record source at `0x08057c60` copied verbatim to the widget grid `0x2000cc18` | cb3 `0x0803fe4c` (`0x0803fff0`/`0x0803fff8`/`0x0803fffc` literal pool) |
| `0x08057ddc`–`0x08057fb3` | piano control/event sub-tables (`03 3c`-tagged records) | `0x080404c0`/`0x080404c4` |
| `0x08057fb4`–`0x08058087` | **MIDI_DRUMS factory preset blob** — 21×10 B preset records copied verbatim to `0x2000cc18` by `midi_drums_cb3_enter` (`0x0804218c`, literal slot `0x0804241c`→`0x08057fb4`, `map_commit(…,0x15)`=21). Bytes `0x24`–`0x33` are almost certainly MIDI note numbers (channel 9), **not** USB HID usages — the earlier "keyboard HID keymap" identification was wrong; there is no separate keyboard keymap table (keyboard usages are inline in the 79×10 B factory records) | MIDI_DRUMS cb3 `0x0804218c` |
| `0x08058088`–`0x08058470` | **live 999-byte PTP HID report descriptor** (interface 5, report-ID 2 path) — installed via `fn_04cd20` ← tail-table slot `0x0805c144` = `{ptr 0x08058088, len 0x3e7}`. The earlier "mouse descriptor + dead HID set" identification was **wrong** — the whole span is one live descriptor (see `usb-descriptors.md`) | USB HID class driver IF5 |
| `0x08058470`–`0x08058497` | **GPIO pin descriptor table** — 3×12 B records `{u32 port_base, u32 cfg, u16 pin_mask @+8, u8 pin @+0xa, u8 af @+0xb}`: PB6 af0 (piezo/beep — `speaker_pwm_arm` `0x0804313c`); PF10 af5 (expander change INT — `fn_044ac4`/`0x08044b48` SPI3 signature path); + u32 tail. *Correction:* the `0x08044abc`/`0x08044b3c`/`0x08043188` addresses cited as consumers are **literal-pool slot addresses, not functions**; actual consumers are `fn_039cb0`/`fn_044ac4`/`speaker_pwm_arm`/`fn_045998`. There is **no GPIO "PD13 af0 overlay-ID poll"** in evidence — overlay-ID is read via SPI3 regs `0x12`/`0x13` on device `0x27` | GPIO helpers `0x0802df4c`/`0x0802e020`/`0x0802e0e4` (dispatch on port base, RCC-enable `0x0804fc5c`, write `0x0804f730`/`0x0804f7ba`) |
| `0x08058498`–`0x0805858f` | **GAMEPAD mode cb3 (`0x080450c8`) flash blob** — **23×10 B preset/event records** (230 B; aligned word-copy path + one trailing 10-B record, `map_commit(…,0x17)`=23) repacked into widget grid `0x2000cc18` — *not* "u32 header + 22 records"; the "28 B tail unreferenced" claim is also wrong: `0x08058580` is a **live 12-B GPIO descriptor** consumed by `fn_045998` (calledby `app_main`, same expander/LED-bank init pattern as `fn_044ac4`) | literal `0x08045394` inside GAMEPAD cb3; `fn_045998` |
| `0x08058590`–`0x0805882b` | **MEDIA mode factory map** (mode idx13, cb3 `0x08045b48`): 33×20-byte Innovator's-format records {7 event + 3 LED + 8 pos + 2 settings} — bulk-copied 660 B to `0x2000cc18+0x14`, then field-merged per record | MEDIA cb3 `0x08045b48`/`0x08045be0` |
| `0x08058824`–`0x080588cf` | **packed mode-name string blob** (~172 B ≈ 17 names) — pointed to by descriptor `+0` records in the mode table `0x0805b30c`; *not* "per-mode pointer pairs" | mode descriptor table `0x0805b30c` |
| `0x080588d0`–`0x08059f36` | five embedded factory contact maps (ART/QWERTY/DVORAK/AZERTY/BUCHLA) | `extract-factory-maps`; runtime `0x080480fc`/`0x080481f0`/`0x080481f4` |
| `0x080589a0`–`0x08059edc` | additional element/geometry tables for keyboard-family modes | `0x08048xxx`–`0x0804axxx` widget code |
| `0x08054c98`–`0x080553d0` | **MEDIA element table** — **66×28 B** records `{x,y,w,h f32 mm, u8 shape, u8 rot, u16 pad, ptr→0x2000d05c+k·13, ptr→0x2000cc18 grid record}` (the shape/rot/pad triple reads as f32 ≈0); element→grid indirection (grid ptrs not sequential). *Correction:* the earlier "86×28 B" count was wrong — every bound in the hit path is `0x42`=66; `0x080553d0` onward is **ART's** separate 20-cell event table, not part of MEDIA | MEDIA cb3 hit-test loop `0x08045c08`–`0x08045d04` (scans 53×93 matrix cells against element rects, coords ÷1000.0) |
| `0x08054000`–`0x08057000` | **factory element-descriptor table** (~12 KB) — two populations: `0x08055650`–`0x08056920` = **three 79-record keyboard-layout blocks** (28 B `{f32 x_mm, f32 y_mm, f32 w_mm, f32 h_mm, u8 shape, u8 rot, u16 pad, ptr→0x2000d05c+k·13 elem object, ptr→0x2000cc18+k·10 grid cell}` — verified ANSI geometry: 79 keys, rows y=−2..98 mm pitch ~17 mm, spacebar 69.99×34.33 mm; blocks 1-2 geometry-identical, block 3 differs → QWERTY/DVORAK/AZERTY variants); `0x08054000`–`0x08055650` = per-mode element records incl. MEDIA table above, **MIDI_DRUMS pad table `0x080547c8`** (21×28 B records reached via scrambled 21-entry pointer array `0x08042120`; slots 0–7 = eight 26.5×10.75 mm top-strip pads @ y=−1.75, slots 8–19 = twelve large pads ~59–100 mm, slot 20 = kick zone; hit_fn `0x08041f20` = region classifier → returns −1 on miss, **0–7** for the `param_2<10.0` top-strip region (8 pads), **8–0x14** for ≥10.0 (13 pads) via point-in-shape `0x08040694`; MIDI channel 9 — see `overlay-engine.md` mode table), GAMEPAD `0x08054a14`, ART event table `0x080553d0` (20 cells — *not* a "calibration loader") | widget/element engine `0x0804838c`/`0x08048f3c`/`0x080492d0`/`0x080479dc`/`0x08044c44`/`0x08045a40`; decoded in `app-code-map.md` |
| `0x08059edc`–`0x0805a6cb` | tail of factory-map region + padding | sparse refs (`0x0804a184`→`0x08059edc`) |
| `0x0805a6cc`–`0x0805ab9d` | **USB descriptor bank** — config descriptor `0x0805a8a4`, strings, HID class+report descriptors | USB tail table — see `usb-descriptors.md` |
| `0x0805ab18`–`0x0805ac08` | small descriptor-adjacent structs | `0x08051xxx` code |
| `0x0805af70`–`0x0805c29c` | `.data` image (copied to `0x20000000`, size `0x1328`) — incl. the USB tail table `0x0805bf00`–`0x0805c29c` at its end | startup `.data` copy |

## Notes

- The `0x08057448`–`0x080576ff` block accounts for the largest single
  cluster of data-bank references (~120) — it is the scan/matrix
  configuration consumed by the transport layer, already partially
  documented in `sensor-pipeline.md`.
- `0x08057ab8`–`0x08057b37`: the earlier "index records" mechanism was
  **wrong** — `build_info_dump` (`0x0802e4a8`) references every
  build-info string directly via movw + literal slots (all confirmed
  in decompile); no code consumes relative-offset index records, and
  whether such records exist at all is unproven.
- Everything from `0x080588d0` through `0x08059f36` is the carved
  factory-map region (`extract-factory-maps`). The tables before it
  decode as: GPIO pin descriptors `0x08058470`–`0x08058497`, the
  GAMEPAD cb3 blob `0x08058498`–`0x0805858f`, and the MEDIA
  33×20 B map `0x08058590`–`0x0805882b`.
- **Record schemas decoded**: the MEDIA 20-byte records are the
  standard Innovator's layout {7 event + 3 LED + 8 pos (4×u16
  8.8-fixed mm) + 2 settings} — identical format to `.senselmap`
  uploads; MEDIA's event bytes carry consumer-control usages
  (`0xa5` marker seen). GAMEPAD's 10-byte records are the preset
  layout {type/sub-type, index, zeros, `00 50` tail} — 23 records,
  no separate header.
- **`0x08039754` fully decoded** — it is *not* a tone-table player:
  a generic PWM-beep helper `(timer_base, gpio_desc, gpio_val,
  timebase=1000, {duty=50, count=-1, flag=1})`. It calls
  `0x0802e0e4` (GPIO write) on the pin descriptor, computes
  ARR/duty from the SysTick-derived counter `0x200000e0` via
  ÷1000/÷100 magic multiplies (`0x10624dd3`/`0x51eb851f`), then
  drives TIM6/TIM7/TIM8/TIM1/TIM15/TIM16 register sets through the
  timer PAL `0x0804fdcc`/`0x0804fe8c`/`0x0804fe5c`. Sole caller:
  the `0xf4` SPEAKER_TEST helper `0x0804313c` → TIM8_CH1 ~1 kHz
  50 % duty on PB6. There is **no flash tone/pattern table** —
  the `0x08058470` "table" was the PB6 GPIO descriptor all along.
- The mode-enter sequence for MEDIA (`0x08045b48`): bulk-copy 660 B
  of flash records → call flash-slot dir-reader `0x080390b0`
  (user `.senselmap` override) → scan 53×93 matrix cells against the
  **66** element rects → merge 20-byte records into grid `0x2000cc18`.
- Remaining truly-unreferenced data: parts of the `0x080576e9`–
  `0x08057ab7` block (which also contains the live `0x08057738`
  register-indirection table — only subranges are vestigial). The
  "dead HID set" claim is **retracted** — `0x08058088`–`0x08058470`
  is the live 999-byte PTP report descriptor.
