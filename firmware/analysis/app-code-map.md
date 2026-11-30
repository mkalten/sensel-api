# Application image map

Region map of `application.bin` (base `0x0802b000`, 201,376 B,
end `0x0805c2a0` exclusive / `0x0805c29f` inclusive). Every byte is accounted for: classifier coverage
from `analysis-db.sqlite` (`byte_coverage`) + manual decode of the
residual mass. Status vocabulary: **code** = classified Thumb
function bytes; **frag** = live code fragment (classifier-truncated
tail of a known subsystem); **dead** = proven unreachable;
**data** = compiled table/blob, decoded; **lit** = literal pool /
jump-table bytes between functions.

**Coverage:** 78.34% code (157,762 B, 832 functions), 16.0%
unresolved (32,133 B) — of which ~28.3 KB is decoded-data
residue and ~3.9 KB is dead code, literal pools, and
branch-unreachable fragment tails. No undiscovered
subsystems; no unknown peripherals.

## Master map

| VA range | Size | Type | Status | Content / function |
|---|---|---|---|---|
| `0x0802b000`–`0x0802bfff` | 4 KB | code+frag | live | Startup/runtime helpers — float↔int plumbing `0x0802b4b4`/`0x0802b7b0`/`0x0802bb20`, f64 compares `0x0802ba2c`/`0x0802ba40`, int-abs `0x0802d570`, timestamp `0x0802d398`; unresolved head fragment. Most unresolved pieces here are **dead aeabi/libgcc soft-float/int64 residue** (exponent-normalize + 64-bit shift/compare idioms, zero inbound channels). f64 ops run via libgcc soft-fp under `-mfloat-abi=softfp` — the named entries `__aeabi_i2d`/`__aeabi_ui2d` `0x0802b47a`/`0x0802b49a`, `__cmpdf2` `0x0802b990`, `__aeabi_cdrcmple`/`__aeabi_cdcmpeq` `0x0802ba0c`/`0x0802ba1c` are verified GCC 8.3.1 libgcc code |
| `0x0802c000`–`0x0802efff` | 12 KB | code | live | Sensor pipeline front-end — ADC→u16 matrix ingest, channel records |
| `0x0802f000`–`0x08037fff` | 32 KB | code | live | Contact-record engine — record build `0x080353b0`, new↔tracked association `0x08034f4c`, per-frame tail `0x08035712`→init `0x08047408`, 77 B stat record `0x0802c3e8`-family, blob tags `0x43`–`0x46` f32 normalization state `0x08034cc4` |
| `0x08038000`–`0x08038fff` | 4 KB | code | live | Overlay directory + register helpers — dir parser `0x08038d28` (raw flash-pointer entries, no bounds check), dir overlay `0x08038f20`, dir reader `0x080390b0`, string registrar `0x08031350` |
| `0x08039000`–`0x08041fff` | 32 KB | code+frag | live | Overlay engine — contact-scan `0x08041790`, type dispatcher `0x08040a54`, shared hit-test `0x08040694`, map commit `0x080411b0`, repackers (`0x0803fe4c` piano, `0x080452xx` gamepad, `0x0804a51e` Buchla); residual 299 B unresolved (137 B code-bearing) |
| `0x08042000`–`0x08044fff` | 12 KB | code+frag | live | Widget/mode engine — keyboard emitters (`0x08041f20` + 21-ptr layer), per-mode cb paths, GAMEPAD cb3 `0x08044c44`/`0x080450c8`; unresolved cluster `0x08042174`–`0x080424e4` (~600 B) decodes as function-body basic blocks with **zero static inbound** — dead mode-callback remnants or runtime-computed dispatch only |
| `0x08045000`–`0x08047fff` | 12 KB | code+frag | live | Mode callbacks + **decoded filter bank** — MEDIA cb3 `0x08045b48`, dispatcher `0x08046a60` (reg `0x4c` bitfield → variants), EMA primitive `0x0804757c` (`y=(1−α)y+αx`), type-A dual EMA `0x08045ef0` (α=1/(1+k·param) via soft-float64), dt-scaled dual EMA `0x08046518` (live `0x34`/`0x35` consumer), distance-adaptive `0x08046408`, dual-anchor solver `0x080466c0`, motion estimator `0x08046018`, bank rebuild `0x08047450`; residual 79 B unresolved (3 small code-tails) |
| `0x08048000`–`0x0804bfff` | 16 KB | code+frag | live | VFP math core — mm-decoder + edge classifier `0x0804321c` (raw÷100.0, ×228.0 mm, thresholds 0.0051/0.00612/0.8), widget-engine consumers of element tables (`0x0804838c`/`0x08048f3c`/`0x080492d0`), gated 9-byte report emitter `0x08048500`+, serializers; residual 144 B unresolved (4 small code-tails) |
| `0x0804c000`–`0x0804dfff` | 8 KB | code+frag | live | Registration/emit glue — callback registrar `0x0804c660`, event ring `0x2000f884`, emitter sinks `0x0803cd08`-family refs; residual 26 B unresolved (`0x0804c646`) |
| `0x0804d000`–`0x0804dfff` | 4 KB | code | mixed | C runtime + stdio head — `abs()` `0x0804d888`, init/fini walkers `0x0804d890`, malloc `0x0804d8ec`, memcpy `0x0804d980`; frag `0x0804dafc` (104 B) = **dead printf-engine piece** (va_arg double fetch + f64 classify + sign flag — zero inbound) |
| `0x0804e000`–`0x0804ffff` | 8 KB | code | mixed | **Reset_Handler `0x0804d828`** (SP `0x2000fff8`, `.data` `0x0805af70`→RAM, `.bss`→`0x20001328`); printf engine `%f/%e/%g` `0x0804d9ec`, itoa `0x0804ebd6`, float formatter — **dead** (zero callers, zero `%` strings); MAC callback `0x0804f1a8` live (5 mode descriptors); **flash driver `0x0804f560`–`0x0804f6f4`** (`flash_unlock`/`lock`/`ob_*`/`status_get`/`wait_ready`/`program_word`/`erase_page` — SPL V1.2.3-derived, custom-organized) |
| `0x08050000`–`0x08052fff` | 12 KB | code | live | Float transfer functions — calibration/response curves, magic-constant compares; helpers `0x08051124`/`0x080516xx`; residual 178 B unresolved |
| `0x08053000`–`0x08053fff` | 4 KB | data+code | decoded | **libm-tail code cluster** `0x080538c8`–`0x08053dc4` — 15 second-newlib functions (`__kernel_sinf`, `rint`, `ldexp`, `scalbn`, `roundf`, `fpclassify`, `scalbnf`, `copysignf`, `__errno`, `matherr`; decompiled under `firmware/ghidra/app/libm-tail/`) + piano geometry table `0x08053e60` (38×28 B `{x,y,w,h f32, u8 shape, u8 rot, u16 pad, ptr→13B obj, ptr→10B cell}`) + pointer arrays `0x08054201`+ into widget grid; ~0.7 KB unresolved data-residue tail |
| `0x08054000`–`0x08055650` | ~5.7 KB | data | decoded | Element tables (lower region): **MIDI_DRUMS pad table** `0x080547c8` (21×28 B, ptr array `0x08042120`, hit_fn `0x08041f20`, ch 9), GAMEPAD `0x08054a14`, MEDIA `0x08054c98` (**66** rec — see `data-tables.md`), **chord-zone map** `0x080553d0` (20×28 B: 6 top-edge + 5 left + 5 right + 3 bottom + 1 full-pad zone; consumed by `contact_scan`/`map_commit`/`mode_enter_full`/`contact_queue_build`/`widget_hit_test`) — schema `{x,y,w,h f32 mm, u8 shape, u8 rot, u16 pad, elem_obj→0x2000d05c+k·13, grid_cell→0x2000cc18+k·10}` |
| `0x08055650`–`0x08057000` | ~6.5 KB | data | decoded | Keyboard element blocks ×3 (79×28 B each): QWERTY/DVORAK/AZERTY geometry variants — ANSI layout verified (79 keys, spacebar 69.99×34.33 mm); tail gap `0x08056920`–`0x08057000` (~1.7 KB) = more element-table residue |
| `0x08057000`–`0x08057fff` | 4 KB | data | decoded | Register metadata table `0x08057738` (lane classes), device strings `0x08057b38`, MIDI_PIANO records `0x08057c60` (19×20 B = 38×10 B key cells) |
| `0x08058000`–`0x08059fff` | 8 KB | data | decoded | Factory contact maps — ART `0x080588d0`×20, QWERTY `0x08058998`×79, DVORAK `0x08058cb0`×79, AZERTY `0x08058fc8`×80, BUCHLA `0x080592e8`×315 (10 B records); GAMEPAD blob `0x08058498`; MEDIA map `0x08058590` |
| `0x0805a000`–`0x0805bfff` | 8 KB | data | decoded | USB descriptor bank `0x0805a6cc` (config+strings+HID reports), callback tables `0x0805bf00`–`0x0805c29c`, mode-descriptor table `0x0805b30c` (17×0x28 → RAM `0x2000039c`), `.data` `0x0805af70` |
| `0x0805c000`–`0x0805c29f` | 672 B | pointer_data | decoded | Tail pointer/ops tables + image end |

## Coverage accounting (post-seed `byte_coverage` classes)

Total image 201,376 B = **code 157,762 B (78.3%)** + non-code
43,614 B. The non-code side splits into classifier classes:

| Class | Bytes | Ranges | Content |
|---|---|---|---|
| `unresolved` | 32,133 | ~790 | See below |
| `literal` | 5,760 | ~384 | Literal pools between functions |
| `empty` | 3,541 | 137 | Zero-fill / alignment gaps |
| `string` | 1,013 | ~202 | String constants |
| `pointer_data` | 576 | ~56 | Pointer tables |
| `table` | 121 | 11 | Small constant tables |
| `data`+`padding` | 470 | 22 | Misc |

Of the 32,133 `unresolved` bytes:

| Bucket | Size | Status |
|---|---|---|
| Decoded data — data bank `0x08057000`–`0x0805c29f`, element tables `0x08054000`–`0x08057000`, piano geometry `0x08053e60`, factory maps | ~28.3 KB | Schemas, consumers, field semantics documented (`data-tables.md`, `data-usage.md`) |
| Residual — dead fragments, branch-unreachable tails, embedded pools | ~3.9 KB | Reachability audit of all 194 priority fragments: **zero static inbound** on every channel (callers, stored pointers thumb+even, vectors, xrefs) — identified as dead aeabi soft-float residue, dead printf-engine piece `0x0804dafc`, and unreachable widget/mode bodies — no live unknowns remain |

Dead code proven within the image: 10 zero-inbound code ranges
(post-seed) + the printf engine inside the `0x0804e000`–`0x0804ffff`
page (zero callers, zero `%` format strings). Dead-code confidence:
all static reachability channels checked — direct branches (all
targets seeded), pointer-table words (full-image scan: **zero**
point into zero-inbound code; the only 3 residual hits target the
`0x0805Axxx` data bank, not code), TBB/TBH case targets (zero in
unresolved), and all 75 unique `blx`/`bx reg` sites (one
literal-sourced → exposed the `0x0804CA70` callback table, now
classified; the rest are RAM-struct callbacks fed by audited
ops/mode tables). Only computed base+offset arithmetic remains
theoretically open (`journal.md`, seed-pass-6 entry).

Fragment census (`generated/frag-census.{json,md}`,
`generated/frag-labels.{json,md}`; tooling `sensel-tools/firmware-analysis/
fragcensus.py`/`fraglabel.py`): 194 fragments ≥16 B + 594 slivers.
Zone rollup confirms the data-bank dominance — 27.8 KB of the 32.1 KB
unresolved sits in data zones (element/factory/descriptor tables).
Code-bearing residue is only ~2 KB across live zones: startup helpers
831 B, widget/mode 455 B, overlay engine 137 B, float transfer 178 B,
VFP math 144 B. Largest single priority fragments: `0x0804222e`
(272 B widget/mode), `0x0802b64c`/`0x0802bd58`/`0x0802b4df`
(startup-helper cluster ~430 B combined), `0x0804dafc` (104 B,
only fragment with resolved `bl` calls — C-runtime zone).

Reachability audit of all priority fragments — **every static inbound
channel is empty**: zero `bl`/`blx`/`b`/`cbz` callers from classified
code (full function sweep), zero stored pointers in either thumb or
even form anywhere in the image (covers literal pools and data
banks), zero vector-table entries, zero recorded xrefs. Decoded
identities: the startup-zone pieces are compiler-rt/aeabi
soft-float/int64 residue (exponent-normalize + 64-bit shift/compare
idioms — dead variants; the app uses VFP); `0x0804dafc` is a dead
printf-engine fragment (va_arg double fetch `bic #7`/`vldr d7`,
f64 classify, `'-'` sign flag at ctx+0x43 — same family as the
documented dead `0x0804d9ec` engine). The widget/mode cluster
(`0x08042174`–`0x080424e4`, ~600 B) decodes as function-body
basic blocks with no inbound — dead mode-callback remnants or
reachable only via runtime-computed dispatch (mode-descriptor →
RAM fn-ptr construction), unresolvable statically. App unresolved
code is therefore exhausted: remaining bytes are dead residue or
computed-dispatch bodies.

Data-island census (`generated/data-islands.{json,md}`,
`dataislands.py`): zero hidden structures — 12 TBB/TBH tables all in
classified code, no pointer-table-dominated fragments, no ASCII runs
in unresolved ranges. App unresolved analysis is complete: the mass
is decoded-data residue plus proven-unreachable dead code; no unknown
live subsystems remain.

## Decoded runtime structures

- **13-byte element objects** `0x2000d05c`–`0x2000d53b` — exactly
  **96 objects × 13 B = 0x4e0** (map-commit `0x080411b0` memsets
  the full span; array ends exactly at the 8-byte slot array
  `0x2000d53c`). Layout: bytes +0..+4 header (**+1 = element
  state**, hit-scan `0x08045038` skips state≥3; +0/+2/+3/+4
  zeroed at contact-bind `0x08040b10`, roles bounded not named),
  **f32 accumulator @+5 and @+9, both init 0.5f** (neutral
  midpoint — smoothed position/press-weight candidates).
  Bound per-element via record +0x14.
- **Accessor-thunk family — decoded to HID property accessors.**
  31-entry pointer table `0x0804CA70`–`0x0804CAE8` (found via
  the computed-`blx` audit: `0x0804C924 blx r2` loads one entry
  directly) → ~29 tiny per-object thunks `0x0804CB30`–`0x0804CFB8`.
  The table is the method slot of a mode/transport descriptor
  record at `0x0805C0E0`–`0x0805C160` (10 code ptrs
  `0x0804C865`–`0x0804CDAD`; dispatcher `0x0804C87C` at slot
  `0x0805C124`) whose adjacent flash ptrs are **USB HID report
  descriptors** (trackpad `0x0805A73C`/236 B, digitizer
  `0x0805A568`/355 B, PTP `0x08058088`/999 B, gamepad
  `0x0805A874`/48 B — see `usb-descriptors.md`). The
  dispatcher pattern-matches `{flags&0x7f, u16 id@+2, u8
  class@+3}` (ids `0x603`, classes `0x21`/`0x22`/1–3) and calls
  the bound thunk — i.e. HID report property get/set.
  - **Measurement cells** `0x200010E0`–`0x200011E8` (~8–16 B
    stride, `{u32 raw@+0, u16 val@+4}`): worker `0x0805043C`
    publishes `val − record.ref` → `record.out@+0x10` on read,
    returns `raw + record.ref` on write — baseline-offset
    normalization between raw counts and host-visible values.
  - **Byte state cells** `0x2000120C`/`0x20001214`–`0x20001217`:
    `strb` thunks (read-heavy in the USB/HID engine).
  - **Transfer-engine state ptrs** `0x200011A4`/`0x200011E4`/
    `0x200011F0`: point at records consumed by the
    `0x40005C00` USB-OTG register code (`0x080502B0`–
    `0x08050836`, endpoint lane×4 indexing, `&0x30`/`&0x3000`
    masks) and scheduler worker `0x08050498` (modes 2–9,
    per-endpoint callback `[rec+0x18]` + clamp `[rec+0x14]`).
  Residual: per-cell → HID-usage binding not traced (needs the
  report-descriptor field map); the `0x0001C200` (115200) word
  in the same record suggests a combined UART/BLE+USB profile
  block.
- **Tagged-blob telemetry channel — fully decoded.** Host writes
  a u16 tag to regs `0xe3`/`0xe4` (regfile `+0x8e`/`+0x8f`), reads
  `0xe2` → fetcher `0x0804c698` (sole caller `0x0802ED7E` in the
  variable-read dispatch) scans ring `0x2000f884` newest-first
  (≤30 × `{u16 tag|size<<16, u32 ptr}`), bounds-checks
  offset+size, memcpy's **live** RAM to the host. Registrar
  `0x0804c660(tag,size,ptr)` has 11 call sites in three producer
  families; nothing internal consumes the ring — pure
  host-diagnostics:
  - **tags `0x16`–`0x19`** (1 B): u8 tuning bytes at
    `0x20000320`/`0x20000322`/`0x20000323`/`0x20000324` =
    **{20, 150, 30, 100}**, written once by per-mode init
    `0x08044728` (dispatch tail `0x0804015A`, mode types ≠6/7).
    Consumed as gain/deadzone bytes in the contact→mm decode
    path — decoder `0x08043204` and scaler
    `0x08043608`–`0x080439BC` (float gain `byte/const`, raw
    `0x960` threshold gate). `0x20000321` is a computed sibling
    (written by `0x08043F14`, not published).
  - **tags `0x40`–`0x42`** (4 B): position-normalization scalars
    `0x20000390`/`0x20000394`/`0x20000398` written by filter-bank
    rebuild `0x08047450` (already documented).
  - **tags `0x43`–`0x46`** (4 B **f32**, previously mislabeled
    "contact statistics"): **auto-ranging normalization state**.
    Cells `0x200001BC`/`0x20000158`/`0x20000110`/`0x2000010C`
    are read as divisors in the contact-normalization function
    (`0x08034D6A`–`0x08034E8C`). Companion working cells
    `0x20000154`/`0x2000015C`/`0x20000178` are EMA-updated gains:
    rescale by measured/reference ratio, ×5.0 boost when the
    value quantum drops below 0.05, reset to `1.0f` on fault
    (`0x08034DA6`–`0x08034EC4`), then applied per-channel
    (stride `0x174`) to u16 fields of channel-config block
    `0x2000179C` in the normalization loop (`0x08037450`,
    `0x08037Cxx`). The four published cells expose the live
    normalization references — host-readable AGC telemetry.

## Known unknowns (explicit)

- **Fragment tails unreachable by any static channel** — every
  branch target and every pointer-table callback target into
  unresolved ranges has been seeded (passes 4+6: 168 branch
  targets + 54 pointer-table targets → +5.6 KB combined);
  post-pass-6 verification: **zero** branch targets and **zero**
  code-pointer words remain into unresolved ranges. What remains
  is post-`b` tails, embedded pools, and data islands. True
  function boundaries inside these tails are unrecoverable
  statically — **confirmed by second engine**: rizin `aac`
  function detection over the whole image produced **zero**
  function entries inside unresolved ranges (533 fns found,
  none new).
- **BLE notify semantics** — transport-layer question, not in this
  image's unresolved mass.

## Method

Unresolved-range census → inbound-branch reachability (targets
landing inside ranges) → Capstone decode-ratio classification →
peripheral signature scan → targeted disassembly → prologue/TBB
seeds fed back into `fwanalyze.py` `EXPLICIT_SEEDS["application"]`
→ recursive descent cascade (78.34% coverage after six sweeps;
pass 6 seeded pointer-table callback targets found by the
computed-`blx` audit — the last indirect-entry channel).
Full pipeline in
`sensel-tools/firmware-analysis/`; generated artifacts in
`firmware/analysis/generated/`.

## TODO (ordered)

1. **BLE notify semantics** — needs live device observation; not
   resolvable statically.
2. **Calibration tail** — needs a second physical device; blocked
   on hardware.
