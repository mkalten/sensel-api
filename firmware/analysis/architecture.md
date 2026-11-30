# Sensel Morph — system architecture

Consolidated cross-image view of the two firmware images
(`boot-factory.bin` at `0x08000000`, `application.bin` at
`0x0802b000`) synthesized from `journal.md`, `memory-map.json`,
`sensor-pipeline.md`, `overlay-engine.md`, and `FIRMWARE.md`.
Every address below is proven in the journal unless marked `[I]`.
Remaining open items are hardware-boundary only: nRF51822 BLE
module internals and BLE notify/write gating (the module likely
gates streaming behind an activation write). All firmware-side
crumbs are resolved — see the journal.

## 1. Memory map (condensed)

```
FLASH
0x08000000  boot-factory image (vector table, chain-boot, update engine)
0x08020000  calibration blob ("cali"/"cal1", 72B)          [c1 window]
0x08028000  serial-info / manufacturing data               [c2 window]
0x08029000  application header page (magics, seal, lengths)
0x0802a000  application image start region                 [c3/c6 windows]
0x0802b000  application.bin code+data (201,376 B → 0x0805c29f)
            ├─ descriptor table flash source 0x0805b30c (17×0x28)
            ├─ factory overlay maps 0x080588d0–0x08059f36
            └─ .data block 0x0805af70 → copied to RAM at reset
0x08070000  overlay window (magic 0xedfefeca, 11-slot dir, ≤0x4400 used)

RAM
0x20000000  .data image (copy of flash 0x20000000..0x20001327)
0x2000039c  mode descriptor table (17 × 0x28)
0x200007f4  boot register file
0x2000179c  application register file (256 B, host-visible)
0x20001328  application .bss start
0x20001844  serial write staging (2 KB)
0x2000bbd4  flash page staging buffer (2 KB, window writes)
0x200038b8  sensor matrix image pointer (u16, row stride 95)
0x2000cc18  committed widget/event buffer (10 B records)
0x2000f038  calibration RAM copy (72 B)
0x10003d40  CCM SRAM: 128×u16 calibration cubic LUT
```

## 2. Boot ↔ application handoff

```
reset ──► boot vector table ──► boot main
   │
   ├─ option-byte / DFU-sentinel checks (0xdeadbeef @0x2000fff8 → ROM DFU)
   ├─ chain-boot validator 0x08012ddc:
   │    state words vs literals {0x2000fff8, 0xdeadbeef, 0xcafefeed}
   │    → selects app entry / DFU / recovery branches
   ├─ app image validation: magic +0x00, lengths +0x18/+0x1c/+0x20,
   │    seal u64 (0xcafefeed,0) @0x08029020; +0x24 compared-to-0 by app
   └─ jump to app reset 0x0804d829
        │
        ├─ .data copy: flash 0x0805af70 → RAM 0x20000000..0x20001328
        │    (populates descriptor table 0x2000039c ← flash 0x0805b30c,
        │     register-file defaults, dispatch tables)
        ├─ peripheral init (GPIO/TIM/SPI/I2C/USB/EXTI10 arm)
        ├─ overlay consume order: 0x08038c44 mode probe (NoOverlay slot)
        │    → kbd-family init 0x080405dc → settings reader 0x08038bdc
        │    → per-mode cb1/cb3 overlay loads
        └─ main loop 0x0802ce00 (per-frame cb dispatch + auto-detect)
```

`0xc8` register = system reset used as update commit; `0xc8`/`0xed`
are the only reset-class host controls. Boot image carries its own
symmetric window-write engines (incl. the `0xca` page-0 primitive
and AES `0xc4`/`0xc1`/`0xc7` paths) — see §7.

## 3. Host transport

```
host ──USB──► EP2 bulk IN/OUT ──► Dev Port ring 0x200021d0
                                        │
                              dispatcher 0x0802ff8c
                              (per-register handlers, specials
                               0xe0/0xed/0xc8/0xc9/0xb3/0xb5)
                                        │
                    ┌───────────────────┼────────────────────┐
              write engine        read handler          extended
              0x0802f608          0x0802e82c            0x0802e82c→
              (reg file 0x2000179c (formatting via          0x0802f06e
               via indirection     256×u32 table           read engine
               0x08057738)         0x08057738)             0x0802f06e
                    │                   │
              bounds tables        per-register specials
              0x08038918           0x60/0x62/0x64,
                                    0xf2/0xf5–0xfc,
                                    0xc9/0xc8 hooks
```

- Register file: 256 B at `0x2000179c`; host address → file offset via
  256-entry u32 indirection table `0x08057738` (file offsets ≠ host
  register numbers — proven in the descriptor-fields decode).
- Frame TX: producer `0x0802fe2c` → payload builder `0x0802e700` →
  emit helpers → additive u8 checksum `0x2000138c` (`0xBE`/`0xEF`
  placeholders excluded) appended by `0x080312ac`.
- USART1 carries the same register protocol on the serial link;
  USART2 = nRF51822 BLE module (proprietary framed protocol —
  `0x81 <reg>` queries via `0x08038420`, `{0x01,0xb2,…}` frames via
  `0x080383e0`, `{0x01,cmd,…,tail}` via `0x08038444`, raw payload
  tunnel `0x08038398` for `0xb6`/`0xb9`; `0xb5` is a PD2 GPIO strobe
  `0x0803861c`, not UART; TIM7 `0x080386b0` runs the pair/poll/reset
  handshake + claim flag `0x200013c1`; `{0x01,0xb2,cmd,…}` frames
  stream adv/config/contact data to the module).
- USB-MIDI is a separate interface: EP `0x84` OUT parser `0x0803c688`
  (strips CIN → `0x2000c69c`), EP `0x84` IN ring `0x2000c5dc` (192 B).

## 4. Sensor pipeline (contact → wire)

```
TIM2 (~123 Hz update IRQ, ~1 MHz CNT)          [0x08039904 via 0x0802d336]
   │
ADC1–4 dual-simultaneous polled acquisition (CDR reads, no DMA)
   │
per-channel baseline deltas (baseline tables + decrease rate)
   │
column-major u16 matrix *0x200038b8, row stride 95
   geometry: 12B record @0x08057528+mode*12 → ptr 0x2000178c
   DIM/DIM2 → 53×93 (kbd/trackpad) | 27×47 (default) | 14×24 (drums)
   │
per-channel filter/position stage (16-ch arena 0x2000d978–0x2000efb8)
   reg 0x4c bitfield + mode==6 select variants in 0x8046a60:
   0x8046518 dt-scaled dual EMA (live 0x34/0x35 consumer),
   0x80466c0 iterative position solver (blob 0x40–0x42 scalars),
   0x8046408 deadzone/gain/jump filter; bank rebuilt by 0x08047450
   │
watershed-style flood labeling                    [0x0803258c region]
   256B pixel→label LUT 0x2000b140
   77B per-label stat records 0x2000b164 (count/sums/min/max/peak)
   3×3 regional-peak grid *(0x200038d0)
   │
contact finalize                                 [0x08033dc4 / 0x08035f08]
   47B records, stride 0x2F: id/state/x/y/force/area/ellipse6/
   deltas8/bbox8/peak6/track/timestamp/label
   subpixel peak: 5×5 patch → filter 0x080394e8 → argmax →
   dx,dy∈{-2..2} → rec +0x20/+0x22
   reg 0x4b CONTACTS_MASK gates ellipse/bbox compute + wire emit
   │
frame serializer                                [0x0802e700 family]
   TT 0x03/0x09/0x0a + le16 size + sections:
   contacts 0x0802e574 (mask&4: 10B mandatory + optional blocks)
   accel 6B (mask&8, IMU 0x0803a5d4 → 0x200017e8)
   pressure RLE 0x08031ba4 (mask&1, varint zero-run/delta,
     base=regfile+0x29, optional calib LUT, clamp 0x7fff)
   labels RLE 0x08031fa4 (mask&2, label-LUT remap + bit7 chaining)
```

Calibration: 72 B blob at flash `0x08020000` (`"cali"`/`"cal1"`
magic gates) → scale factors + 128×u16 cubic LUT in CCM
`0x10003d40`; consumers `0x080478e4`/`0x0804793a`/`0x08047980` at
~20 pipeline sites; RAM copy `0x2000f038`.

## 5. Overlay / mode system

```
SPI3 GPIO expander dev 0x27 (MCP23S17-class, all inputs, IPOL-inv,
GPINTEN all-change → INT→PF10/EXTI10 IRQ40)
   │  poller 0x08044b48: GPIOA|GPIOB<<8 → u16 sig
   ▼
0x20001454 cached sig ──EXTI10 0x08044b80──► latch 0x20001458 (re-arm)
   │                                          (edge-driven, not polled)
   ▼
find_by_key 0x08047782: descriptor u32@+5..+8 == sig → mode index
   (byte+5 = member/layout id, byte+6 = family tag; host echo = reg 0xf2)
   ▼
mode selector 0x08047698 (current mode byte 0x20001478):
   leave: old desc cb+0x15 → 0x0803a8b0/0x0803abb0
   enter: cb+9 boot-init already ran all 17 at boot (0x080475dc);
          per-mode enter cb → rasterizer/commit prep
   config tail desc+25..+39 → register defaults (file offsets map to
     host regs via indirection table 0x08057738):
     +25→0x23 SCAN_DETAIL_CONTROL, +26→0x3f mode-active flag,
     +27/28→0x20/0x21 SCAN_FRAME_RATE (125/300/250/2000),
     +29/30→0x45/0x46 CONTACTS_MIN_VALUE, +31→0x53/0x54
     BASELINE_DECREASE_RATE, +32..39 = two f32 {≈0.001, 2.0}
     → 16× EMA-smoother slots 0x2000d978 via 0x08046ce4
     (CORRECTED — earlier labels here were pre-correction host-reg
     names; see overlay-engine.md "Config tail" for the proven chain)
   mode → DIM geometry via 0x0802c0f4(desc+0x19 → regfile+0x21)
```

Descriptor table: 17 records × 0x28 at flash `0x0805b30c` → RAM
`0x2000039c` (sole population path = `.data` copy at reset; **no
host-writable path exists** — proven). `+4` = auto-detect candidate
flag; `+5..+8` = u32 overlay signature; `+9/+0x15/+0x19…` = callback
slots / DIM default.

Overlay storage: flash window `0x08070000`, magic `0xedfefeca`,
11-slot directory (12..52). Each slot = one consumer family:

| dir | slot | consumer | count | notes |
|---:|---|---|---:|---|
| 12 | QWERTY | `0x080390b0` | 79 | QWERTY cb3 only — DVORAK/AZERTY read NO slot |
| 16 | Piano | `0x08038f20` | 38 | MIDI_PIANO |
| 20 | MusicProd | `0x08038f20` | 47 | DUBSPOT |
| 24 | DrumPad | `0x08038f20` | 21 | MIDI_DRUMS |
| 28 | Art | `0x08039234` | 20 | ART (v4 = 12B-header emit) |
| 32 | Gaming | `0x080393f4` | 23 | GAMEPAD |
| 36 | Morph settings | `0x08038bdc` | 9B | → `0x200002f8` |
| 40 | VideoEditing | `0x080390b0` | 66 | MEDIA |
| 44 | CUSTOM | `0x08038d28` | 96 | dual-dst, count→`0x20001480` |
| 48 | NoOverlay | `0x080390b0` | 1 | boot-init `0x200002e8` subtype dispatch |
| 52 | BuchlaThunder | inline+`0x08038c6c` | 34 | cb3 whole-mode + cb2 per-page |

Fallback: factory map commits to `0x2000cc18` FIRST, overlay layers
on top; gate failure = silent factory fallback — **except CUSTOM**,
which goes inert (count 0 gates scan helper `0x08049870`).
Validation is thin: sentinel + non-`0xffffffff` dir/version words;
only settings reader adds a loose slotptr window check; no length or
dst-bounds checks anywhere.

## 6. Runtime overlay engine

```
per-frame: main loop 0x0802ce00 → mode cb dispatch
contact records ──► type dispatcher 0x08040a54 (record byte0 = type)
   │
   ├─ type0 keyboard  0x0803de8c, tbb 0x0803dedc (11 subtypes)
   │    keys/velocity-x/y/force-threshold/latched-Fn
   │    → HID key sink 0x0803dbfc → EP3 report; PB6 click pulses
   ├─ type1 MIDI pad  0x0803af18, tbb 0x0803afa4 (21 subtypes)
   │    CC/pitch-bend/SysEx/PC/note sweeps/aftertouch(force>5000)
   │    → USB-MIDI ring 0x2000c5dc → EP 0x84
   ├─ type2 gamepad   0x08044c58 → state 0x20001460 (7B, f32 axes)
   │    → EP 0x87 via 0x08044bc4 (dedicated HID interface)
   ├─ type3 media/touch → MIDI-touch + 15B digitizer staging
   ├─ type4 composite  0x080425fc, desc[1] subtypes:
   │    3 single-pointer / 4 multitouch trackpad / 5 joystick EP0x83 /
   │    8 10-slot digitizer (slots 0x2000f080 10×24B → 9B reports
   │      0x2000f170 → EP0x85 via 0x0803d8f4, doorbell 0x2000120c) /
   │    9 haptics FSM → PB6 patterns (dormant: no factory subtype-9)
   ├─ type5 LED/sensitivity → strip writes + global sensitivity
   │    overrides 0x20001428/2c/2d/30/34 consumed by emitters 0/1/3
   │    and LED task 0x080498f0
   └─ type6 = no-op
queue drain 0x08040a90 = teardown-only replay (synthetic state-5
events on mode leave); normal frames dispatch grouped events inline.
Buchla: byte0 element types {1=MIDI pad×72, 3=grid×216, 5=LED×18},
9 pages × 34 widgets, per-page overlay re-apply in cb2.
```

**SysEx protocol** (journal `sysex-protocol`, instruction-verified):

- Host→device `F0 7E 7F 06 01 F7` = MIDI **Universal Non-Real-Time
  General Information IDENTITY REQUEST** → device replies
  **Identity Reply** `F0 7E 7F 06 02 00 02 1D 00 00 00 00 16 01 06
  00 F7` (manufacturer ID `00 02 1D` = Sensel) then flushes the
  EP `0x84` ring.
- Vendor-private family `F0 00 02 1D … F7`:
  device→host sub `0x00` = pad press/release notify
  (`… 00 <pad&0xFF> 00 00 02 <state> F7`, MIDI-pad subtypes 12/14,
  suppressed when BLE flag `0x200013c1` set); host→device sub `0x02`
  = reset/init press counters; subs `0x40`–`0x57` = LED strip channel
  writes → `0x2000c3dc`; sub `0x70` both directions = 7-bit-packed
  bulk tunnel (144 B ring `0x2000323c`/`0x2000335c`, device→host
  emitter `0x0803c888` len ≤63).
- Not implemented: MMC / Universal Real-Time device control — `0x7F`
  appears only as All-Call device ID inside `0x7E` messages.
- EP `0x84` OUT completion `0x0803c688` strips USB-MIDI CIN bytes →
  `0x2000c69c`, then scans for `F0`.

## 7. Flash storage & update

Windows: `0xc0` app region, `0xc1` calibration, `0xc2` serial-info,
`0xc3`/`0xc6` app sub-regions, `0xc4` app image (**app rejects;
boot = AES-256-ECB decrypt-then-program**), `0xc5` overlays
`0x08070000+0x15000` nominal, `0xc7` factory-app (**boot AES encrypt
paths; vestigial size-0 in app**), `0xca` raw page-0 writer
(**never-probe: unbounded, hits boot image**), `0xe2` tagged-blob
fetch (regs `0x8e/0x8f` → ring `0x2000f884` cap 30).

Write engines: app `0x08038abc` — immediate per-page erase+program,
no format validation, staging `0x20001844`/`0x2000bbd4`, oversized
chunks overflow the 2 KB staging buffer (same bug class as `0xca`).
Consume-side gates only: `0xedfefeca` magic, slot version floors
(>6 CUSTOM / >14 settings / >16 second reader).

Device settings: 9 bytes → `0x200002f8`; [2],[3]→XY-range,
[4]→`0x20000231`, [5]→`0x20000254`+aftertouch reset, [6]hi→
`0x2000140a`, [7] bitfield→curve index+flag, [8]→GPIOB pin13;
[0],[1] unread.

Update flow: host writes `0xc4`/`0xc5` chunks → `0xc8` reset →
boot validates seal/magics → chain-boot to app. `encrypted.sensel`
= static-key AES-256-ECB (key in boot firmware — obfuscation, not
protection). Boot SHA/HMAC code = verified dead cipher wrappers.

## 8. Peripherals & external chips

- **MCU**: STM32F303xE (USB FS device, PMA `0x40006000`, 512 B).
- **Timers**: TIM2 scan pacer (~123 Hz, ~1 MHz CNT), TIM3/TIM4
  (debounce/command pump), TIM7, TIM8_CH1 = speaker-test PWM on PB6.
- **SPI3**: three MCP23S17-class expanders — dev `0x20`/`0x25`
  (self-test row/col strobes `0x5d`–`0x5f`), dev `0x27` (overlay-ID
  signature bank, INT→PF10/EXTI10).
- **I2C1**: edge LED driver ICs (24-ch strip, `0x2000c3dc` intensity
  buffer also written by vendor SysEx sub `0x40..0x57`).
- **IMU**: on I2C, init `0x08039b18` (WHO_AM_I read discarded —
  unvalidated), 6-byte burst sampler `0x08039ae0` → `0x200017e8`.
- **Sensor matrix**: GPIOE column pins + GPIOD mux (ODR[12:8] codes)
  + ADC1–4; hall/ID on expander `0x27`.
- **Actuator**: GPIOB PB6 — push-pull idle-low, pulsed autonomously
  on touch events (~70 sites) + TIM8 PWM speaker-test; piezo
  confirmed populated on hardware (0xf4 tone + 0x66 clicks audible).
- **BLE**: nRF51822 coprocessor on USART2 (115200 8N1, PD5/PD6 +
  CTS/RTS, DMA ch6/7, 144-byte ring, IRQ38 error-janitor only).
  Wire protocol proven: `0x81`-query / `0x01`-framed writes /
  raw `0xb6` DFU tunnel (6-byte reply forwarded to host);
  `0xb5` = PD2 GPIO DFU-entry strobe; `0xb9` read = 4-byte serial.
  Live-data path: `{0x01,0xb2,cmd,…}` frames — cmd1 8-byte HID
  report staging (`0x200013d4`), cmd2 19-byte USB HID EP3 buffer
  (`0x2000c6fc`), cmd3 ≤64-byte chunks of the USB-MIDI IN ring
  `0x2000c5dc` (EP `0x84`) — BLE mirrors the HID report and the
  whole MIDI stream, gated by claim flag `0x200013c1` (set on
  `0xb3` write success). Module→host frames need no parser: the
  transport dispatcher `0x0802ff8c` polls USART2 with the other
  serial channels, so `{0x01,0xb2,…}` lands as writes to `0xb2`
  (`BLE_EVENT`). TIM7 `0x080386b0`
  runs the autonomous pair/poll/reset handshake and drives LED
  state via `0x08039f58`/`0x08039f34`/`0x08039ef8`. Identity
  inferred, internals HW-blocked. BLE flag `0x200013c1` gates
  USB-MIDI emission.
- **Power**: battery monitoring regs, power-button debounce TIM4,
  USB-powered always-on path.

## 9. Sequence diagrams

### 9.1 Normal boot

```
POR → boot init (option bytes, clocks, USB device)
    → chain-boot validator 0x08012ddc (state words vs magics)
    → app header checks (0xcafefeed seal @0x08029020, lengths)
    → app Reset_Handler 0x0804d828: .data copy 0x0805af70→0x20000000
    → app init: peripherals, register file defaults, expander arm
    → boot consume order: NoOverlay probe → settings blob →
      per-mode cb1/cb3 factory+overlay loads
    → main loop 0x0802ce00: TIM2 IRQ scans → contact pipeline →
      frame TX; host register engine on EP2
```

### 9.2 Overlay hot-swap

```
overlay seated → expander pins change → INT asserts → PF10/EXTI10
    → handler 0x08044b80: clear pending, latch 0x20001458=1
main loop → poller 0x08044b48 (latch set → SPI read GPIOA/B)
    → sig cached 0x20001454 → find_by_key 0x0802cd50
    → mode index → selector 0x08047698:
        old-mode cb+0x15 leave → config-tail defaults →
        regfile+0x21/DIM update → enter cb → map commit
    → 0x20001478 = new mode; host sees reg 0xf2 update
```

### 9.3 Mode enter/leave (selector 0x08047698)

```
enter: resolve mode idx → desc=0x2000039c+idx*0x28
   → leave old: cb+0x15, 0x0803a8b0(mode,0), 0x0803abb0
   → 0x080358a8, 0x08037450(0), 0x08034cb4, 0x0802d388
   → tail copy desc+25..+39 → register defaults + f32 params
   → flag 0x200013b4 compare (dead for factory sigs)
   → mode byte 0x20001478, DIM via 0x0802c0f4(desc+0x19)
   → per-mode cb3 already ran at boot; enter cb commits map
       factory→0x2000cc18 then overlay slot (if populated)
leave: queue drain 0x08040a90 replays synthetic state-5 events,
   memsets ping-pong banks, emitter teardown
```

### 9.4 Contact → host frame

```
TIM2 IRQ → ADC poll → matrix → label stats → contact finalize
    → 47B records → serializer 0x0802e700 (mask file+0x22)
    → sections: contacts/accel/pressure-RLE/labels-RLE
    → checksum 0x2000138c → TX ring → EP2/serial
    → host reg 0x26/0x09 reads (TT 0x03) or async push (TT 0x09/0x0a)
```

### 9.5 Host overlay upload

```
host → reg 0xc5 window writes (chunked, ≤page per chunk)
    → engine 0x08038abc: per-page erase+program @0x08070000+off
    → header LAST (magic valid only when complete)
    → reg 0xc8 reset → boot → app consume order re-reads slots
    → mode cb3: factory commit → overlay consumer (thin gates)
    → CUSTOM: parser count→0x20001480 (0 = inert mode)
```

## 10. Boundary statement

Everything above is statically proven except the small firmware
crumbs listed in the per-document open-items sections
(`0x8042ed0` widget state machine, `0x8040694` hit-test record
format, channel-table hardware identity at `0x40005c50`).
Resolved on hardware since: overlay-ID medium = magnetically
actuated hall array on expander `0x27` (two rows: 12 top + 4 bottom
sensors; overlays carry magnets), piezo presence on PB6 = populated
(`0xf4` tone + `0x66` clicks audible), full GATT census collected.
See FIRMWARE.md "Remaining work" for the canonical list.
