# Boot image map

Region map of `boot-factory.bin` (base `0x08000000`, 131,072 B,
end `0x08020000`). Every byte is accounted for: classifier coverage
from `analysis-db.sqlite` (`byte_coverage`) + manual decode of the
residual mass. Status vocabulary: **code** = classified Thumb
function bytes; **frag** = live code fragment (classifier-truncated
tail); **dead** = proven unreachable; **data** = compiled
table/blob, decoded; **lit** = literal pool / jump-table bytes.

**Coverage:** 76.48% code (100,247 B, 789 functions), 16.5%
unresolved (21,582 B). The boot is a self-contained update-mode
firmware (own USB device, register protocol, AES flash engine),
not a trampoline.

## Master map

| VA range | Size | Type | Status | Content / function |
|---|---|---|---|---|
| `0x08000000`–`0x08001000` | 4 KB | code | live | Vector table, Reset_Handler, fault handlers, early init, stack/heap setup |
| `0x08001000`–`0x08004968` | ~14.6 KB | code+frag | live | **Flash/AES update engine (live part)** — AES S-box `0x08001bec`, inv-S-box `0x080023d0`, six-stage `0xc4`/`0xc7` pipeline `0x080186c4`→stages `0x080024d0`/`0x0800251c`/`0x080025e6`/`0x08002604`/`0x08002690`/`0x08002764`, read/write entry `0x08014140`/`0x08014008`/`0x080187c4`; residual frags are small (16–90 B) tails/data below `0x08004968` (~1.2 KB total) |
| `0x08004968`–`0x08007000` | ~9.8 KB | code+frag | **dead** | **Dead firmware-authentication island** — CMAC-style MAC module: init `0x08004af8`-family, update/final frag `0x0800567a` (747 B; alg-select `[ctx+0x34]` 0x18/0x20→AES-192/256/128 encrypt `0x08000d20`/`0x080014fc`/`0x080005b0`, 16-byte `rev`+`eor` CBC feed, errors `0xc1e`/`0xc20`), sibling frags `0x0800619a`/`0x0800694c`/`0x080064a2`/`0x08006f08` etc. (~3.5 KB unresolved). Zero inbound from live code — no branches, no stored pointers image-wide, no vectors, no handler-table refs; only external entry `fun_0x08006d4c` is called exclusively from the dead crypto cluster — vestigial, production updates do not use it |
| `0x08007000`–`0x0800adff` | ~15.9 KB | code | **dead** | **Dead crypto cluster** (extended island) — bit-manipulation/transform fn `0x08006d4c`-family callers all inside the zone, SHA-256 module `0x08009000`–`0x0800a828` (K `0x0800a124`, H `0x0800a808`), second hash-round fn `0x080086c8` (non-SHA-256 constants `0x08009258`+), HMAC-style wrappers `0x0800a828`/`0x0800ad20`; zero external reachability of any kind (no calls/pointers/literals/vectors from outside `0x08007000`+) — proven dead, and sole caller of the `0x08004968` auth island. Earlier "TIM2/TIM3 timer cluster" label was wrong: no timer refs found, all callers internal to the dead zone |
| `0x0800adff`–`0x0800afa0` | ~400 B | frag | unclassified | Small gap between dead cluster and utility layer — one 205 B code-tail frag `0x0800aeca` + residue; no inbound found |
| `0x0800afa0`–`0x0800c000` | ~4 KB | code+frag | live | **Utility API layer** — TLV/record parser `0x0800b6b0` (27 callers, error `0x3ed`), bounds-checked buffer ops `0x0800b452`, bit-reader, helper `0x0800afa0` (28 callers); ~120 external `bl` into this layer; frags `0x0800b9a3`/`0x0800bc4a` |
| `0x0800c000`–`0x08011000` | 20 KB | code+frag | live | Mid library — hot helpers `0x0800c76e` (9 callers), `0x0800f04e`/`0x0800ea5e` (15 ptr refs); frag `0x0800e53a`; **`0x08010000`–`0x08011000` proven dead** — internally-wired function island (4 classified fns, all callers inside the range), zero vector entries, zero external xrefs of any type, single pointer-word hit is coincidental packed data |
| `0x08011000`–`0x08013000` | 8 KB | code | live | Compiler-rt / **GCC 8.3.1 libgcc soft-fp** (verified vs `libgcc.a`) — 64-bit divide `0x08011440` (`__aeabi_ldivmod`-family, 54-iter loop), `__cmpdf2` `0x08011be4`, `__aeabi_cdrcmple`/`__aeabi_cdcmpeq` `0x08011c60`/`0x08011c70`, soft-float/multiply helpers `0x080118a0`/`0x0801198c`/`0x08011bd4`/`0x08011e08`/`0x08011f6c`; board-init literal refs ADC34/GPIOB/GPIOD/SCB |
| `0x08013000`–`0x08016000` | 12 KB | code | live | **DMA + UART/SPI + board drivers** — DMA request mapper `0x08014c88` (DMA1 `0x4002006c`/`0x40020044`, DMA2 `0x4002041c`), GPIO init cores `0x0801363c`–`0x08013706` + HAL `0x0801c6f0`/`0x0801c77a`, aeabi trampolines; 218 external `bl` — busiest region. **Serial protocol fully decoded**: cooperative main-loop task `0x0801286c` (→ scheduler `0x080190e4`) calls USART1 pump `0x08014a60` + hall poll `0x080195ac` + `0x080127c8` each iteration; pump parses `{flag&0x7f, opcode, len}` frames → shared register dispatcher `0x080141ac` (same protocol as USB; opcodes = register addrs incl. `0xf2` hall, `0xf5`/`0xf7`/`0xf9`/`0xfb` BLE ops, `0xc9` RDP, `0xb9` BLE serial). USART1_Init `0x08015840` unconditional @115200; **USART1 IRQ37→`0x080159d4` vectored** (USART1 base `0x40013800` confirmed via literal pool); USART2 IRQ38→`0x08015aac` (BLE module, base `0x40004400`); USART3 IRQ39→default (dead); SPI3 IRQ51→`0x08015460` live (hall expanders, see below); SPI2 IRQ36→default dead vector |
| `0x08016000`–`0x0801a000` | 16 KB | code+frag | live | **USB device stack + register dispatch** — class-request router `0x08019d10` (interface×bmRequestType×bRequest×wValue → handler pool `0x08019f35`–`0x0801a249`), EP data callbacks `0x08019f04`–`0x0801a060`, 146-entry register file, register handler `0x08018718`; register metadata decoder `0x08013d50`–`0x08013d8a` uses the **same u32 bitfield layout as the app** (bits 0–3 class, 4–5 valoff, 6–7 size/type, 8–15 file offset, 16–23 extra) — template classes {0:91, 2:52, 3:3}; `flash_program_page` `0x080184fc`; frags `0x0801a0e8`/`0x0801b2f0`/`0x0801be40` |
| `0x0801a000`–`0x0801e000` | 16 KB | code | live | **USB class implementations + flash driver** — EP init `0x0801a0a4`–`0x0801a208`, iSerial generator `0x0801a2d8` (chip-UID), handler pool `0x0801a277`–`0x0801a3b4`, device-state accessor `0x0801d06a`; **flash driver `0x0801c520`–`0x0801c6b4`** (`flash_unlock`/`lock`/`ob_*`/`status_get`/`wait_ready`/`program_word`/`erase_page` + `flash_reg_read` `0x0801c588` — SPL V1.2.3-derived, custom-organized) |
| `0x0801e000`–`0x0801e258` | ~600 B | data | decoded | Peripheral config records head + register bounds tables `0x0801e550`/`0x0801e581`, 146-entry register template `0x0801e5b4` |
| `0x0801e258`–`0x0801e552` | 762 B | data | decoded | Peripheral records (ADC12/34 + GPIOC base refs) — sits in `unresolved` class, manually decoded |
| `0x0801e552`–`0x0801e9b4` | ~1.1 KB | data | decoded | Peripheral-records tail — frag `0x0801e965` (940 B) is structured constant records (u16/u32-stride data; coincidental Thumb decode); six record frags likewise data |
| `0x0801e9b4`–`0x0801ed0c` | ~850 B | data | decoded | **GPIO pin-init tables A/B** — 12-byte records `{port, pin, mode, cfg=GPIOx_MODER image}`; Table A = board power-management (PC14 charge-en, PF6 charge-sense, PF2 power-button, drive outputs); Table B = app's 3 pins + boot-only PF9 |
| `0x0801ed10`–`0x0801f700` | ~2.5 KB | data | decoded | **USB descriptor bank** — device desc `0x0801ee85` (byte-identical to app), config desc `0x0801efba` (6 interfaces: CDC VCP + HID mouse/consumer + USB-MIDI + 2 vendor HID), HID report descriptors, string set, `{ptr,len}` registry `0x0801f560`, class callback tables `0x0801f610`–`0x0801f6b8`, param block `0x0801f374`, `"STANDBY"`/`"PROTOCOL"` strings `0x0801ed10` |
| `0x0801f42c`–`0x0801f44c` | 32 B | data | decoded | **AES-256-ECB key** `abd088f5…4ead` — copied to RAM `0x2000018c` at reset; only copy in image; absent from all app artifacts |
| `0x0801f700`–`0x08020000` | ~2.3 KB | mixed | decoded | C-library strings (float-parse `"INF"/"NAN"` `0x0801f0e4`-family), pointer tables, padding, image tail |

## Serial / UART / SPI subsystem (decoded)

Boot is **not** interrupt-only: a cooperative main loop runs the
register protocol over two transports.

- **Main loop** — task `0x0801286c` (called from scheduler tail
  `0x080190e4`) each iteration invokes serial pump `0x08014a60`,
  overlay/hall poll `0x080195ac`, and task `0x080127c8`.
- **Overlay/hall poll** — `0x080195ac` reads SPI3 expander **dev
  `0x27` regs `0x12`/`0x13` = GPIOA/GPIOB** (MCP23S17 map) via the
  channel abstraction `0x080151dc`/`0x08015254`, packs `GPIOA |
  GPIOB<<8` → u16 — instruction-identical to the app's `0xf2`
  HALL_EFFECT_STATUS refresh hook. Called every main-loop iteration
  and as dispatcher opcode `0xf2`. Init `0x080195e0` writes dev-`0x27`
  config regs (IOCON/GPPU-style: `0xffff` inputs, `0x4848`).
- **USART1 serial transport** — `0x08014a60` polls RX rings via
  multi-transport availability `0x080156d4` (per-transport timeout
  budgets `0x258`/`0x90` ticks), receive-with-timeout helpers
  `0x08013e30`/`0x08013eb4`/`0x08013d90`, parses
  `{flag&0x7f, opcode, len}` frames and tail-calls the **shared
  register dispatcher `0x080141ac`** — the same command set as the
  USB transport. Opcode space = register addresses (`0xf2` hall,
  `0xf5`/`0xf7`/`0xf9`/`0xfb` BLE channel ops via `0x08019650`/
  `0x080196f4`, `0xc9` RDP, `0xb9` BLE serial, `0xd2`, `0x1c`,
  `0x0f` sub-commands).
- **USART1 IRQ37 → `0x080159d4`** — vectored (not the default
  handler as previously documented): services three RX ring
  descriptors + status via `FUN_0801d024`/`FUN_0801d05e` on USART1
  base `0x40013800` (literal-pool confirmed). The main-loop pump
  `0x08014a60` still polls the rings — IRQ feeds them.
- **USART2 (BLE module)** — IRQ38 → `0x08015aac`, same ring-service
  shape on USART2 base `0x40004400` (literal-pool confirmed); init
  via `0x080195e0` at board init; pair/poll/reset state machine
  already documented in `boot-factory.md`. USART3 IRQ39 → default
  `0x0801a851` = dead vector.
- **SPI3 = live hall-expander bank** — base `0x40003C00` referenced
  by driver `0x08015080`–`0x08015488`, vectored handler `0x08015460`
  (IRQ51, SPI3 base confirmed in literal pool); same MCP23S17-class
  expanders as the app (dev `0x20`/`0x25`/`0x27`) → boot reads the
  16-bit overlay-ID signature for factory overlay detection.
- **EXTI15_10 IRQ40 → `0x08019628`** — vectored change interrupt:
  `exti_line_pending(10)` → `isr_event_flag_set(10)` + sets flag
  `0x20000590` (literal `DAT_08019640` = `0x20000590` confirmed).
  This — not a USART handler — is the producer of the shared
  event-flag byte previously misattributed to "USART2 IRQ39".
  (Vector-table correction, Ghidra reassessment: earlier docs had
  the peripheral names shifted by one IRQ slot.)
- **Dead vectors** — SPI2 (IRQ36→default `0x0801a851`, zero
  `0x40003800` refs), USART3 (IRQ39→default), most DMA2 channels.
  TIM2 (IRQ28→`0x08012da4`), TIM3 (IRQ29→`0x08014958`), TIM4
  (IRQ30→`0x080191e8`) are **all vectored** live periodic ticks —
  earlier docs listed TIM4 as dead and swapped the TIM2/TIM3
  handler addresses.

## Coverage accounting (`byte_coverage` classes)

Total image 131,072 B = **code 100,247 B (76.5%)** + non-code
30,825 B:

| Class | Bytes | Ranges | Content |
|---|---|---|---|
| `unresolved` | 21,582 | ~600 | See below |
| `literal` | 4,220 | ~314 | Literal pools |
| `empty` | 3,000 | 29 | Zero-fill gaps |
| `string` | 965 | ~257 | String constants |
| `pointer_data` | 572 | ~53 | Pointer tables (incl. USB callback tables) |
| `data`+`padding`+`table` | 482 | ~19 | Misc |

Of the 21,582 `unresolved` bytes (measured by region):

| Bucket | Size | Status |
|---|---|---|
| Dead-zone remainder — crypto cluster `0x08007000`–`0x0800adff` + zero-caller island `0x08010000`–`0x08011000` + auth island `0x08004968`–`0x08007000` | ~12.3 KB | Proven dead (reachability, not coverage class — the auth island's only entry `fun_0x08006d4c` is called solely from the dead crypto cluster) |
| Live code fragments — AES engine, TLV/API layer, compiler-rt, DMA/UART, USB stack | ~5.1 KB | Mostly <256 B pieces; classifier blind spots, not unknown subsystems. True live residue is ~1.2 KB of small tails below `0x08004968` plus mid-library/compiler-rt/USB tails |
| Data bank ≥`0x0801e000` | ~4.1 KB | Decoded tables' unclassified residue (`boot-tables.md`) |

Fragment census (`generated/frag-census.{json,md}`,
`generated/frag-labels.{json,md}`; tooling `sensel-tools/firmware-analysis/
fragcensus.py`/`fraglabel.py`): 226 fragments ≥16 B + 348 slivers.
Code-bearing bytes by zone: flash/AES update engine 3,650 B (the
dead auth island `0x08004968`–`0x08007000`, decoded — see master
map), dead crypto cluster 4,756 B, dead fn island 1,434 B,
mid library 1,018 B, compiler-rt 879 B, utility API 263 B.

Data-island census (`generated/data-islands.{json,md}`,
`dataislands.py`): zero hidden structures — 19 TBB/TBH tables all
in classified code, no pointer-table-dominated fragments, no ASCII
runs in unresolved ranges. Boot unresolved analysis is effectively
complete: remaining bytes are proven-dead residue, data-bank
tails, or small live-zone tails.

Dead AES library sites (seven key-expander callers
`0x0800282a`/`0x08002f86`/`0x080033de`/`0x080035e8`/`0x08004b5c`/
`0x08005aa0`/`0x08006932`) verified in unreached bytes — generic
cipher-context wrappers of dead library code, unrelated to the
live `0xc4` path.

Dead-code confidence: every static reachability channel checked —
direct branches (all targets seeded), pointer-table words (full-
image scan: **zero** into zero-inbound code; sole residual hit
`0x0801F4D8`→`0x08010700` is the proven coincidental packed-data
word), vector entries, all 102 TBB/TBH case targets, and all
`blx`/`bx reg` sites (RAM-struct callbacks fed by the audited USB
class/EP tables — their 26 unresolved targets are now classified,
pass 5). Only computed base+offset arithmetic remains
theoretically open, with no supporting base literal
(journal: seed-pass-3/5 entries).

## Known unknowns (explicit)

- **Fragment tails unreachable by any static channel** — every
  branch target (pass 4: 161) and every pointer-table callback
  target (pass 5: 26, USB class/EP tables) into unresolved ranges
  has been seeded; what remains is post-`b` tails, embedded
  pools, and data islands. True function boundaries inside these
  tails are unrecoverable statically — **confirmed by second
  engine**: rizin `aac` found only 3 function entries inside
  unresolved ranges (`0x08007F00`, `0x08009940`, `0x0800A2C2`),
  all inside the proven-dead crypto island `0x08007000`–
  `0x0800ADFF`; zero new live entries.
- **BLE module attachment in factory units** — firmware side is
  resolved: USART2 link armed at board init (IRQ38 vector
  `0x08015aac` on USART2 base `0x40004400`), autonomous
  pair/poll/reset machine `0x0801838c` runs from IRQ55 (TIM7),
  BLE opcodes `0xf5`–`0xfb` dispatchable
  (`boot-factory.md`, journal `ble-crumbs-resolved`). The event flag
  `0x20000590` is set by the EXTI15_10 change handler `0x08019628`
  (expander line 10), not by the UART path. Whether
  modules are populated/used during update is hardware-dependent.

## Method

Unresolved-range census → inbound-branch reachability → Capstone
decode-ratio → peripheral signatures → targeted disassembly →
function-level backward BFS over the call graph for the hash
island → five prologue/TBB/branch-target/pointer-table seed
passes fed back into `fwanalyze.py`
`EXPLICIT_SEEDS["boot_factory"]` → recursive descent cascade
(76.48% coverage, 789 functions; passes 4+5 seeded all branch and
callback-table targets into unresolved ranges, reaching fixpoint).
Full pipeline
in `sensel-tools/firmware-analysis/`; generated artifacts in
`firmware/analysis/generated/`.

## TODO (ordered)

None remaining — all statically resolvable items are done. The
only open questions require hardware (BLE module attachment) or
are accepted caveats (computed base+offset arithmetic has no
supporting base literal).
