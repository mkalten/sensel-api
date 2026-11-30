# Sensor Acquisition & Contact Pipeline

Decode of the pressure-sensing path in the application image
(`firmware/application.bin`, flash base `0x0802b000`). All addresses are
flash VAs unless marked RAM. Confidence markers: **[P]** proven from
code/data, **[I]** inferred.

## Pipeline overview

```
TIM2 ch1 IRQ (0x0802d3c8)  — scan clock, ~123 Hz tick (~1 MHz timebase)
  └─ sets gate byte 0x2000134d, accumulates 0x20001350 += 0x20001354
main loop 0x0802ce00
  └─ 0x0802d270  gated scan + post-process   [P]
       │    (decompile-verified calls: scan_orchestrator,
       │     overlay_init_b, fn_0398fc)
       ├─ 0x0802cb90  scan orchestrator (4× oversample) [P]
       │    └─ 0x0802c980  scan worker (ADC poll + delta) [P]
       ├─ 0x080398fc  TIM2.CNT → 0x20001374 (frame deadline) [P]
       └─ 0x08037450  overlay_init_b — frame pipeline [P]
            │    (also called by mode_selector + widget switches)
            ├─ tail ~0x080379d6 → 0x08036a28 post-scan pass,
            │    gated on regfile scan_dynamic (0x27) [P]
            │    ├─ 0x0802c738  ADC bring-up (single-mode) [P]
            │    ├─ 0x0802c3e8  region stats [P]
            │    ├─ 0x08036ba0  accept/update contact [P]
            │    └─ 0x0802c918  re-arm ADCs (dual-mode) [P]
            └─ 0x080380e2..0x0803822e  contact-record creation [P]
transport dispatcher 0x0802ff8c consumes frame-request flag 0x20001370 [P]
```

## Scan scheduling [P]

- TIM2 (base `0x40000000`, IRQ28 → `0x0802d3c9`) is the scan clock —
  **not** TIM1 (all TIM1 IRQs are stubs). The earlier journal label
  "TIM1_UP" was wrong; corrected IRQ map below.
- ISR accumulates `0x20001350 += 0x20001354` (rate word) and sets gate
  `0x2000134d = 1`. Rate word = `1_000_000 / file[+0x1e]`; default
  `file[+0x1e]=125` → increment 8000 per ~123 Hz tick ≈ 1 MHz
  timebase (the "8 kHz" figure was the per-tick increment, not Hz).
- `0x0802d270` runs only when the gate is set (clears it, waits mutex
  `0x20001210`), scans one pass, bumps rolling counter `0x20001371`.
- Reported frame rate (register `0x20`, default 2000) is decoupled from
  tick cadence via the `0x20001374` deadline vs `TIM2.CNT` — [I].

## ADC acquisition [P]

- Worker `0x0802c980` per column: `ADSTART` on ADC12 and ADC34 control
  blocks, column pin via GPIO `BSRR` (record table `0x08057588`,
  12-byte records `{port u32, mask u32, set u16, idx u16}` — GPIOE
  bits 0–15 = 16 columns; a GPIOB table follows at `0x08057668`),
  ADC mux select via `GPIOD.ODR[12:8]` (mux-code table `0x08057654`).
- Polls `ADCx_ISR` EOS, W1C-clears, reads **dual-simultaneous** results
  from `ADC12_CDR` (`0x5000030c`: lo=ADC1, hi=ADC2) and `ADC34_CDR`
  (`0x5000070c`: lo=ADC3, hi=ADC4).
- Per channel: `delta = max(0, adc − u16 baseline)`; 4 baseline pages
  at arg2 (`0x20001714`, 108-byte state struct). Output = 3–4
  interleaved u16 pages into caller buffer.
- Helpers: `0x0802d82c`=ADEN enable (poll ADRDY), `0x0802d84c`=ADDIS
  disable, `0x0802d8c4`=ADC12/34 CCR MULT dual-mode bits,
  `0x0802d85c/874/87c`=channel-select (+0x30) and sample-time
  (+0x20/+0x24) writers.
- Bring-up `0x0802c738` (from config dispatcher `0x08036a28`):
  single-mode path; `0x0802c918` (from `0x08036b90`): dual-mode arm.
  ADCs stay powered across frames; mode switched at init/mode-change.
- Orchestrator `0x0802cb90`: 4× oversample → u32 accumulate
  `0x200015d4`, /4 → u16 matrix `0x200016a8`; optional dual-group via
  state byte `0x20001788`.

## Contact detection [P/I]

- Pipeline `0x08037450` loads dims from cfg (`0x2000178c` → struct,
  byte0/byte1 = DIM/DIM2) and thresholds from the register file
  (u16 lanes +0x36/0x38/0x3a/0x3c/0x43/0x45; bytes +0x33/0x34/0x42),
  then flood/region-labels the matrix (label map `0x2000b164`,
  stride 0xbe, sign-bit 0x80000000 tags = watershed-style labeling) [P].
- Post-scan `0x08036a28`: per labeled region, stats via `0x0802c3e8`,
  area gate `≤ 0x1400`, serial max over 10 peak/force fields
  (record +0x48..+0x78) vs threshold `0x20000160` (seeded `0x20000120`);
  accept/update via `0x08036ba0`; similarity match `0x0803832c`
  (64-bit squared-distance compare) [P].
- Contact params live in registers: AREA_THRESHOLD(0x42)=8,
  MIN_PEAK(0x43)=40, MIN_VALUE(0x45)=7, MIN_FORCE(0x47)=24,
  MAX_MOVE_DIST(0x49)=1875, DEBOUNCE_PERCENT(0x55)=25,
  CONTACTS_MAX(0x40)=16 [P regs / I semantics].

## Per-channel filter & position pipeline [P]

Between the u16 matrix and contact labeling sits a per-channel
(16-channel) filtering/position stage — one contiguous RAM arena:

```
0x2000d978  channel filter configs   16 × 296 B (0x128)
0x2000ebf8  solver offset accum.     16 × 12 B  {acc_x, acc_y,
                                             lerp weight f32}
0x2000ecb8  dt-scaled EMA state      16 × 20 B  (+0/+4 f32 pair,
                                             +16 last timestamp)
0x2000edf8  solver state records     16 × 28 B  {6×f32 params,
                                             u32 last-tick @+24}
0x2000efb8  aux table (0x4c & 9 path)
```

- **Filter-bank rebuild `0x08047450`**: post-store hook for regs
  `0x34`–`0x37`; reads regfile `+0x2b`/`+0x2c` (= `0x34`/`0x35`
  FILTER_XY_BETA/FCMIN), normalizes ÷10000/÷10 → f32, rebuilds all
  16 channel configs. Also called from re-init `0x0803705c`.
  Registers blobs `0x40`–`0x42` (the position-normalization scalars
  at `0x20000390/94/98`) via registrar `0x0804c660`.
- **Filter primitive**: `0x0804757c` = cascaded EMA (lerp init +
  update); `0x08045ef0` = dual-stage EMA update `α = 1/(1+k·param)`.
  `0x8046a60` applies four type-A stages per channel at config
  `+0x48/+0x80/+0xb8/+0xf0` to u16 fields `+6/+10/+12/+14`.
- **`0x8046a60` = per-channel dispatcher** (called from
  `0x080353b0` per-contact record build): mode byte = regfile
  `+0x3f` = **reg `0x4c` CONTACTS_FILTER_ENABLED** — a multi-bit
  processing-mode selector, not a boolean. Bit tests `<<30`
  (bits 0–1), `#5`, `#9`, `#0x40` select variants; also branches on
  **mode index == 6** (`0x20001478`, the active overlay). Re-arms
  `{64.0f, 0.5f}` deadzone/gain at `0x2000d970/74` each call;
  shifts position history `[+0x26]/[+0x28]`→`[+2]/[+4]`; stores
  filtered position as f32 into `0x2000ecb8 + ch*20`.
- **Variants**:
  - `0x80466c0` (`0x4c & 17`): **dual-anchor position tracker**
    (~870 B, d8–d14). Per channel, self-maintaining state:
    `0x2000edf8+ch*28` {anchor A `+0/+4`, anchor B `+8/+12`,
    offset accumulators `+16/+20`, u32 last-tick `+24`} and
    `0x2000ebf8+ch*12` drift compensator {acc_x, acc_y, weight}.
    - *Confidence/drift* (dt-gated `>1e-4` s): force-field delta
      magnitude → f64 sqrt → `/dt` → normalized by blob scalars
      `0x20000390/94/98` (blob tags `0x40`–`0x42`) → weight EMA;
      above threshold, position deltas accumulate into the drift
      compensator (corrected pos = raw + acc).
    - *Anchor iteration*: both anchors pulled toward the corrected
      position through **soft deadzones** `max(0,(d−64)/d)` and
      `max(0,(d−256)/d)`; anchor separation vs **192.0** scales a
      perpendicular residual that accumulates into `+16/+20`;
      `vcvt.u32` → **u16 position → channel record `+2/+4`**.
  - `0x8046518` (`0x4c & 5`, default path): **live consumer of
    `0x34`/`0x35`** — per-channel **alpha-beta (g-h) filter** on the
    `0x2000ecb8` table (20 B/channel: {pos_est, rate_est} ×2 axes +
    last-tick). Coef pairing decompile+literal-verified:
    `coef_pos = FILTER_XY_BETA(0x34)×0.002` → `0x20001474`,
    `coef_rate = FILTER_XY_FCMIN(0x35)×0.0002` → `0x20001470`
    (constants `0x080466b0`=0.002, `0x080466b4`=0.0002). Per axis:
    `α_pos = min(dt·coef_pos/10000, 1.0)`,
    `α_rate = min(dt·coef_rate/10000, 1.0)` — dt=|tick−state+0x10|,
    alpha computed in **f64** (u32→f64, f64 mul/div by literal
    `0x40C3880000000000`=10000.0 at `0x08046698`, `dcmplt` vs 1.0;
    saturated α=1.0 → old-weight `0x080466b8`=0.0). Update:
    `pos' = (pos+rate)·(1−α_pos) + α_pos·meas`,
    `rate' = rate·(1−α_rate) + α_rate·(pos'−pos)` — position α from
    BETA, rate α from FCMIN; frame-rate-independent smoothing;
    filtered u16 positions → channel record `+2/+4`. (Earlier
    "dual EMA" label corrected: the rate state makes it an
    alpha-beta filter, not two EMAs.)
  - `0x8046018` (`0x4c & 0x40` sub-path): motion estimator.
  - `0x8046408` (`0x4c & 9` path): deadzone + smooth-gain +
    jump-rejection position filter (threshold `64.0`).
- **Timebase**: all dt math derives from `0x20001374`
  (TIM2.CNT-derived timestamp via `0x0802d398`); integer |a−b|
  helper `0x0802d570`, f64 compares `0x0802ba40`/`0x0802ba2c`.
- **Vestigial**: the +0 type-B sub-filter stage built by
  `0x08047450`/`0x08046ce4`/`0x08047408` with host coefficients has
  **no consumer — proven absent, not just unlocated**: the record
  bank `0x2000d978 + idx*0x128` is touched only by the three init
  functions and dispatcher `0x08046a60`, whose record pointer never
  escapes (`0x08047408` tail-calls with the original arg, not `r4`);
  `0x08045ef0` has exactly four call sites (the type-A stages at
  `+0x48/+0x80/+0xb8/+0xf0`); and no code reads the type-B param
  pair at `+0x38`/u32 at `+0x40`. The three 12-byte EMA states at
  `+0x10/+0x1c/+0x28` are initialized and never updated. Regs
  `0x36`/`0x37` trigger the rebuild but their bytes are never read
  downstream.
- **`0xd3` gate**: regfile `+0x88` read by pipeline functions
  `0x0803e6d0`/`0x0803eac0`/`0x0803f12e`, latched to shadow byte
  `0x2000140b` via setter `0x0803d918` — **async contact-event frame
  enable**: consumed by emitter `0x0803d924` to stamp contact records
  TT `0x09` (async) vs `0x03` (see `sensel-docs/registers.md`).

## Contact record & frames [P]

- Records: pointer array `*(0x2000bb90 + idx*4)`; fields —
  `+0x00` id/class, `+0x01` state (3=dead), `+0x02/+0x04` u16
  x/y coords, `+0x06` u16 force, `+0x0c` u16 area, `+0x2e`
  label-row index (×77 → label map). (The nine u16 3×3-grid peak
  maxima live in the peak/stat record `*(0x200038d0)`, not here.)
  Optional wire sub-fields
  (ellipse6/deltas8/bbox8/peak6) gated by register `0x4b`
  CONTACTS_MASK (file `+0x3e`): bit `0x01`→ellipse, `0x04`→bbox proven;
  bits `0x02`/`0x08` have no compute gate — deltas/peak6 are written
  unconditionally, all four bits gate wire emission only [P].
- Host-solicited contact frame (`01 26 00` read) serialized at
  `0x0803848c` (decompile-verified): emits `0x01 0x26 0x00` +
  checksum placeholder, param bytes, 4-byte deadline `0x20001374`,
  then ONE mask byte — `contacts_mask_get()` = CONTACTS_MASK
  (file `+0x3e` = reg `0x4b` via `0x080382b4`); the file `+0x22`
  frame-content bitmask is emitted by the `0x0802fe2c` producer
  path instead, not here — count
  `0x20001398`, then a fixed 7 bytes/contact
  `{(id<<4)|(state&0xF), force, x, y}` — the mask is host-parse
  metadata, not a record-width selector on this path [P].
- **Scan frame producer `0x0802fe2c`** (sole reach: transport
  dispatcher `0x0802ff8c` → `0x08030080`; sync trigger via read-engine
  special `0x0802f1e2` — size==1 → polled `0x0802f59a`, else latches
  flag `0x20001370`). Wire layout [P]: byte0 TT = `0x03` read-response
  / `0x09` async / `0x0a` buffered (rate-limit counter flag `+8` vs
  regfile `+0x20`); `0x26 0x00`; le16 payload size (patched post-build);
  payload = content-mask (`file+0x22`) + rolling counter `0x20001371`
  + le32 timestamp `0x20001374` + mask-gated sections in fixed order:
  contacts `0x0802e574` (`&4`), accel 6B `0x0803a5d4`→`0x200017e8`
  (`&8`), **pressure RLE `0x08031ba4` (`&1`)**, **labels RLE
  `0x08031fa4` (`&2`)**; checksum appended. Async path (file `+0x23`==2)
  gates on drain predicate `0x08031340` only.
- **Pressure RLE encoder `0x08031ba4`** [P]: args W=cfg[3], R=cfg[2];
  u16 image at `*0x200038b8`, row stride 95. First varint = base =
  regfile `+0x29`; if `+0x2a`==1 each cell passes calibrator
  `0x080478e4`, clamped `0x7fff`. Codec: alternating zero-run varints
  and per-cell `(v−base)` varints; `0x00` = mode-switch marker (not
  terminator); 7/14-bit varints.
- **Labels RLE encoder `0x08031fa4`** [P]: bytes at `*0x20008a98`
  stride 95; raw label 0..29 → LUT `*0x2000ba7c`, else `0xff` null;
  null-run varints + labelled runs `varint(run)+label`, bit7 =
  stay-labelled on label change.
- **Contacts emitter `0x0802e574`** [P]: CONTACTS_MASK byte
  (`0x080382b4`) + count `0x20001398` + per-record 10B mandatory +
  optional blocks gated by mask bits `&1`→`+10..15`, `&2`→`+16..23`,
  `&4`→`+24..31`, `&8`→`+32/+34/+36` — the variable-width wire path
  for ellipse/deltas/bbox/peak.

## DMA verdict [P]

No ADC↔DMA path exists: the only DMA config writer feeds I2C/USART
pairs on DMA1 channels 4–7; **DMA2 is entirely unused** (all vectors
stubbed). The earlier "active DMA2 streams" were CCR addresses in a
mapper lookup at `0x08030300`. ADC acquisition is CPU-polled.
`0x080503e0` is inside the USB EPR writer, not DMA init (real DMA
helpers ~`0x0804f3ac`).

## Corrected IRQ map (vs CMSIS `stm32f303xe.h`) [P]

Vector index = IRQn+16. Real handlers:

| IRQn | name | handler |
|---:|---|---|
| 0 | WWDG | `0x08045a01` |
| 8 | EXTI2_TSC | `0x0803a4ed` |
| 14–17 | DMA1_Ch4–7 | `0x0803194d/91/bd/79` |
| 19 | USB_HP_CAN_TX | `0x0804d819` (`bx lr`) |
| 20 | USB_LP_CAN_RX0 | `0x08043039` |
| 23 | EXTI9_5 | `0x080459dd` |
| 28 | **TIM2** | `0x0802d3c9` (scan pacer) |
| 29 | TIM3 | `0x0802fdd1` |
| 30 | TIM4 | `0x0803a575` |
| 37 | USART1 | `0x080319c1` |
| 38 | USART2 | `0x08031aed` |
| 40 | EXTI15_10 | `0x08044b81` |
| 42 | USBWakeUp | `0x0804303d` |
| 51 | SPI3 | `0x08031249` |
| 55 | TIM7 | `0x080386b1` |
| 74–76 | USB_HP/LP/WakeUp_RMP | `0x0804d81d/21/25` |

All others → stub `0x0804d885` (or NULL). Notably **ADC1_2 (IRQ18),
ADC3, ADC4, all TIM1, TIM8, USART3, UART4/5, I2C1/2/3, CAN, DAC,
COMP, FPU, SPI1/2/4, TIM20, DMA2 have no live handlers**. The
multiplexed/shared IRQ layout (EXTI2_TSC, USB_HP_CAN_TX,
TIM1_UP_TIM16, …) matches the F303xE vector map exactly — further
family confirmation.

TSC unused [confirmed]: IRQ8 `0x0803a4ed` is a pure EXTI2 handler —
it clears pending via `0x0804f514`/`0x0804f548` (line arg 2), reads
**GPIOF IDR `0x48001410` bit 2 = PF2** (the power button per
hardware.md), applies a timestamp-delta debounce (`0x08038644` +
compare vs `0x0007a11f` ticks), latches flag `0x200013ce`, and
dispatches through `0x080398dc`/`0x080398e4`/`0x08039ef8`
helpers — no TSC register sequence anywhere, and no TSC base
literal exists in the image.

## TIM2 scan clock [P]

Init call `0x802d336` → `0x8039904(TIM2=0x40000000, IRQn=28,
PSC=72, ARR=1e6/u16[0x20001378], flag=1)`; `0x8039904` packs
`{u16 PSC, u16 0, u32 ARR, u16, u8}` → `0x804fdcc` writes PSC@+0x28,
ARR@+0x2c, sets CR1/BDTR. With u16=125 → ARR=8000, PSC=72 on ~72 MHz
timer clock → **~123 Hz scan update**, CNT ≈986 kHz ≈1 MHz timebase;
each IRQ adds `0x20001354` to accumulator `0x20001350`. Sibling timer
configs: TIM3 `0x802e488` (PSC=7200, ARR=7500, IRQ29), TIM4
`0x803a4a8` (PSC=7200, ARR=20000, IRQ30), TIM7 `0x8038870`
(PSC=7200, ARR=30000, IRQ55).

## Frame-request flag struct `0x20001370` [P]

`+0` enable, `+1` rolling counter `0x20001371`, `+4` deadline
`0x20001374` (= `TIM2.CNT + 0x20001350`, written by scan path
`0x0802d270`), `+8` rate-limit. `0x0802fe2c` reads it; emitted le32
deadline also appears in contact frames and is latched by the
haptics-trigger handler `0x0804304c` → `0x20001438`.

## Contact labeling / region stats [P]

`contact_scan_analyze` `0x08032588` is a multi-pass watershed-style
region analyzer: 32
level-steps (`r4+=4; cmp #32` @ `0x8032702`), 8-neighbor offset table
`0x20000124`, pixel→label via 256-byte LUT `0x2000b140`, accumulating
per-label {count, u16 sum, min, max} in 5-byte stack records.
`0x2000b164` is **not** a per-pixel map — it is an array of
**77-byte (0x4d) per-label records** (`label*77`, `+0x3a` u16 stat).
Per-pixel labels live in the byte buffer indexed via the `0x20000124`
table. Reads matrix `0x200016a8` + cfg `0x2000179c` thresholds; called
via `0x080379d6`→`0x08036a28`.

## Matrix geometry [P]

Scan worker output is **column-major u16**: `col*DIM` u16 stride,
rows = DIM mux channels (`DIM = ldrb [[0x2000178c]]`, runtime ptr —
not a literal), cols = 16 GPIOE pins (record table `0x08057588`,
12-byte records; GPIOB table `0x08057668`). GPIOD.ODR[12:8]
mux-code table `0x08057654` (5 bits → ≤32 rows). DIM2/dual-group
byte `0x20001788` handled by orchestrator `0x0802cb90` (4× oversample
→ `0x200015d4` accumulator → `0x200016a8` output).

**DIM resolved**: it is byte0 of a 12-byte mode-selected config record
at flash `0x08057528 + mode_idx*12` (pointer cell `0x2000178c`;
byte1=DIM2, byte6=rows, byte7=cols, `byte6 = 3*DIM+DIM2`, +8/+10 u16
timing). Three records: `{16,5}→53×93` full-res (SCAN_DETAIL=0),
`{8,3}→27×47` (default, SCAN_DETAIL=1), `{4,2}→14×24` (SCAN_DETAIL=2).
Primary writer `0x0802c0f4(mode_idx)` (sibling refresh `0x0802c20c`
also indexes the table) — mode = host reg `0x23`
SCAN_DETAIL_CONTROL, per-overlay default = descriptor `+0x19`
(1→27×47 for 13 modes; 0→53×93 for QWERTY/DVORAK/Trackpad;
2→14×24 for MIDI_DRUMS). Live host changes re-arm via main loop
`0x0802ce1a`; selector `0x080476d0` applies per-mode defaults.
Self-test sweeps hardcode 93×53 — the physical grid.

## Calibration blob [P]

`0x80479dc`: `memcpy(0x2000f038, 0x08020000, 72)` — 72-byte
calibration blob at flash `0x08020000`. Magic gates accept `"cali"`
(`+3=='i'` → `0x8039e70(0)`) or `"cal1"` (`+3=='1'` → loads cali
floats at blob `+0x24/+0x30/+0x34/+0x38` = params 5–8). Calibrated/
default floats → scale factors → register-file `0x2000179c` fields
`+0x1e` (rate divisor), `+0x35/+0x36/+0x38/+0x3a/+0x3c/+0x4a`.
128-entry u16 cubic LUT lives in **CCM SRAM `0x10003d40`–`0x10003e3f`**
(DMA-invisible): entry i = `u16(min(8.0*(a·i³+b·i²+c·i), ~131068))`
else `0xFFFE`; cubic coeffs = blob f32 at `+0x08/+0x0c/+0x10`;
built by `0x080479dc`, gated by reg `+0x2a`. Consumers:
dispatcher `0x080478e4` (input u16 ≤127 → LUT `0x0804793a`, else
direct cubic eval) called at ~20 contact-pipeline sites — raw
readings → calibrated force units pre-thresholding; secondary
per-pixel flash correction table via `0x08047980` (base offset
blob `+0x44`). Callers: `0x802fd0e`/`0x802fd88` (transport),
`0x8037060`. Window-`0xc1` length reader `0x803895c`
(`[0x08020004]`=176).

## Contact record field semantics [P/I]

Contact record = **47 bytes, stride `0x2F`**; pools `0x200035C8`
(tracked) / `0x200085D8` (per-frame). Full field map (journal
`contact-record-fields`): `+0` u8 slot ID, `+1` u8 state
(3=dead), `+2/+4` u16 x_out/y_out, `+6` u16 force, `+8/+0xa` u16
shape (ellipse axes or bbox w/h) [I], `+0xc` u16 area (gate ≤0x1400),
`+0xe` u16 extent proxy, optional block `+0xa..+0x25`:
ellipse6 `+0xa..+0xf`, deltas8 `+0x10..+0x17` {4×u16 position/
force/area diffs}, bbox8 `+0x18..+0x1f` {min_x,min_y,max_x,max_y},
peak6 `+0x20..+0x25` {peak_x,peak_y,peak_force}, `+0x26/+0x28`
x_track/y_track association position, `+0x2a` u16 timestamp/aux
(deliberately not compacted), `+0x2e` u8 label index → 77B stat
record `0x2000b164`. Wire emission via `0x0802e574`: 10B mandatory +
mask-gated optional blocks. Reg `0x4b` = **CONTACTS_MASK** (file
`+0x3e`, default 1). Compute gates (finalizer `0x08033dc4` reads the
mask byte at `0x2000179c+0x3e`): bit `0x01` → ellipse finalize call
`0x08033c58` vs zero `+0xa..+0xf`; bit `0x04` → `and mask,4` at
`0x080347b6` gates the bbox block `0x08034842` (reads label-rec
min/max `+0x3d..+0x43` → writes `+0x18..+0x1f`). Bits `0x02`/`0x08`
have **no compute gate** — deltas are written unconditionally by the
association matcher `0x08034f4c` (`+0x10..+0x17` at `0x08035258`)
and peak6 unconditionally by the finalizer (`+0x20..+0x25` at
`0x08033f4e`); all four bits gate wire emission only
(`0x0802e574`); mask byte also published in frame headers via
`0x080382b4`.

77B stat record `0x2000b164`: `+0` alive, `+0x36/+0x38` peak col/row,
`+0x3a` regional max, `+0x3c` split flag, `+0x3d/+0x3f` tick stamps.
Peak/sub-region record `*(0x200038d0)` (writer `0x0802c3e8`): nine
u16 3×3-grid regional maxima. `0x08032100` = watershed merge-queue
inserter; `0x08034f4c` = new↔tracked association.

