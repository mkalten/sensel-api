# Runtime Overlay Engine

Decode of the mode/overlay runtime: how contact records become
per-mode events (key presses, MIDI, HID reports). Application image,
flash VAs; RAM addresses marked. **[P]** proven, **[I]** inferred.

## Mode descriptor table

17 records × 0x28 bytes at flash `0x0805b30c`, copied to RAM
`0x2000039c` by `.data` init. Layout:

| off | field |
|---:|---|
| +0 | name-string pointer (packed blob `0x08058824`) |
| +4 | flag byte (1 = auto-detect candidate; sole reader `find_by_key` `0x08047782`) |
| +5..+8 | **u32 overlay signature** — hardware overlay ID matched verbatim by `find_by_key` `0x08047786`; caller `0x0802cd50` (auto-detect, main loop `0x0802ce7c`). sig = SPI3 expander dev `0x27` regs 18/19 (`0x08044b48`→`0x08030e8c`), `reg18`→byte+5, `reg19`→byte+6; +7/+8 = 0. byte+6 = family {0x38 kb/DVORAK/AZERTY/CUSTOM/DUBSPOT, 0x34 MIDI_PIANO/MIDI_DRUMS/ART, 0x32 GAMEPAD/MEDIA/BUCHLA}; byte+5 = member slot (low nibble {1,2,4}) | keyboard-layout id (high nibble {0=QWERTY,1=AZERTY,2=DVORAK}, family 0x38 only). Same u16 surfaced to host as reg `0xf2` HALL_EFFECT_STATUS via `0x0802f234`. Re-arm: EXTI10 handler `0x08044b80` sets latch `0x20001458`; poller caches sig `0x20001454` |
| +9 | **cb1 — boot registration/init** (fired once for all 17 records at `0x080475dc`, caller `0x0802d226`) |
| +0xd | **cb2 — per-frame update** (selected mode only; helper `0x08047670` ← main loop `0x0802ce64`, gated on frame-ready `0x2000134d` cleared by scan gate `0x0802d270`) |
| +0x11 | **cb3 — mode-enter / post-init** (inside selector `0x08047698`; copies rec fields +25/+26/+27/+29/+31 → state `0x2000179c`, scan-config `0x08046ce4`, then `blx`) |
| +0x15 | **cb4 — mode-leave / deinit** (selector, old record) |
| +25..+39 | 15-byte config tail = per-mode register defaults + two f32 channel coefficients (fully decoded — see additions below) |

Selector `0x08047698` invoked at boot, from overlay auto-detect
(`0x0802cd50` → find-by-key `0x08047780`, scans 17×0x28 RAM recs
`0x2000039c`), and on host-forced PROTOCOL mode (`0x08030226`).
Selected index byte: `0x20001478`.

NULL-slot modes: INVALID(0)/STANDBY(1) all-NULL (sentinel/passive —
scanning runs, nothing emitted); PROTOCOL(2) has only cb2 =
`0x0802ff8d` = the transport dispatcher itself (per-frame it *is* the
report path; the separate dispatch call is skipped for mode 2);
PTP(6) cb3 NULL; SINGLE_WIDGET(14) callbacks dispatch on subtype byte
`0x200002e8` tail-calling PTP(6)/CUSTOM-family(7) handlers.

Callback enumeration (all 17 modes, from the flash records — Thumb
addresses as stored, bit0 set):

| idx | mode | cb1 boot | cb2 per-frame | cb3 enter | cb4 leave |
|---:|---|---|---|---|---|
| 0 | INVALID | — | — | — | — |
| 1 | STANDBY | — | — | — | — |
| 2 | PROTOCOL | — | `0x0802ff8c` | — | — |
| 3 | MIDI_PIANO | `0x0803fe1c` | `0x0803fe34` | `0x0803fe4c` | `0x08040000` |
| 4 | DUBSPOT | `0x0804027c` | `0x08040280` | `0x08040298` | `0x080404cc` |
| 5 | MIDI_DRUMS | `0x08042174` | `0x080424e4` | `0x0804218c` | `0x080424fc` |
| 6 | PTP | `0x08044728` | `0x08043c70` | — | `0x08044718` |
| 7 | GAMEPAD | `0x080450c4` | `0x0804547c` | `0x080450c8` | `0x08045464` |
| 8 | ART | `0x08047d6c` | `0x0804821c` | `0x08047f28` | `0x080481f8` |
| 9 | QWERTY | `0x08048f38` | `0x0804918c` | `0x08048f3c` | `0x0804917c` |
| 10 | DVORAK | `0x080492cc` | `0x08049518` | `0x080492d0` | `0x08049508` |
| 11 | AZERTY | `0x08049604` | `0x080497a4` | `0x08049608` | `0x08049794` |
| 12 | Trackpad Mouse Overlay | `0x0804c624` | `0x0804c648` | `0x0804c628` | `0x0804c630` |
| 13 | MEDIA | `0x08045b44` | `0x08045eac` | `0x08045b48` | `0x08045e20` |
| 14 | SINGLE_WIDGET | `0x08040124` | `0x080401dc` | `0x08040168` | `0x08040190` |
| 15 | CUSTOM | `0x08049810` | `0x08049870` | `0x08049814` | `0x08049848` |
| 16 | Buchla Overlay | `0x080498ec` | `0x080498f0` | `0x0804a18c` | `0x0804a618` |

## Shared event machinery [P]

- **Contact scan** `0x08041790(mode_idx/map_desc, event_table,
  hit_fn, cell_cnt)` — **4 args** (call sites e.g.
  `0x08041790(0,0x08053e60,0x0803fdbd,38)`); iterates contact records
  via `0x080382c4` (count `0x20001398`) /
  `0x080382f0` (`0x2000bb90[i]` pointer array), tests `byte[1]==3`
  (release/dead) per record.
- **Overlay-slot record emitter** `0x08038c6c` — generic emitter with
  version-dependent record widths (used by dir-reader legacy paths and
  Buchla). *Separate mechanism:* the tagged-blob fetch ring is
  registrar `0x0804c660` → count `0x20001544`, entries `0x2000f884`
  (cap 30 × `{u16 tag,u16 size,u32 ptr}`) for host reg `0xe2` — the
  earlier conflation of these two is corrected.
- **Map repack** `0x0803fe4c` (MIDI_PIANO cb3) — copies source
  records verbatim: aligned path = word loop, unaligned path =
  byte loop with identical `src[i]→dst[i]` (identity permutation).
  The earlier "permutes `src[0..7]`" field-repack claim was wrong —
  the byte-wise path exists only for unaligned dst, not field
  repacking. Per-mode repackers elsewhere: `0x080452xx` (GAMEPAD),
  `0x0804a51e` (BUCHLA).
- **MIDI_PIANO grid records** `0x0803fe4c`: verbatim 19×20 B memcpy
  flash `0x08057c60` → `0x2000cc18`; each 20 B = two 10 B key
  sub-records `{type, key-group, modifier, MIDI note, index, tag}`
  for 38 keys (10 black + 15 white + non-pitched controls); dir
  overlay ≤16 entries at dir offset `0x26` applies user note-remaps
  before geometry `0x08053e60` commit. Consumer chain proven: cb2
  `0x0803fe34` → contact-scan `0x08041790(0, 0x08053e60,
  hitfn 0x0803fdbd, 38)` → hitfn iterates 38×28 B geometry records
  `{x,y,w,h mm, 0, ptr→13B obj, ptr→10B cell}` via shared hit-test
  `0x08040694` → each record's 10 B cell feeds the MIDI note
  emitter.

## Mode decodes

### ART (idx8) — canvas/widget overlay [P/I]

- cb1 `0x08047d6c` no-op; cb2 `0x0804821c` per-frame: tail
  `0x08041790(0, 0x080553d0, 0x08047d11, 20)` contact scan (gate byte
  `0x2000030c`); else float path `0x08047d70`.
- cb3 `0x08047f28` mode-enter: **copies factory map `0x080588d0` → RAM
  `0x2000cc18`** (20 records × ~10B: 7 event + 3 LED bytes), then
  `0x08039234`, `0x0803ec88(2)`, `0x0803e85c`, commit `0x080411b0`.
- cb4 `0x080481f8` teardown → `0x0803599c`.
- Map record byte 9 (third LED byte) = touch/LED threshold → LED
  feedback [I] — not "3rd byte per record" (that reads as byte 2).

### Buchla Overlay (idx16) — 315-widget grid [P/I]

- cb1 `0x080498ed` no-op; cb2 `0x080498f1` per-frame contact update
  (index via `0x08042eb8`, last-idx `0x20001484`), emits via
  `0x08038c6c`; cb3 `0x0804a18d` copies ≥340B struct → `0x2000cc18`;
  cb4 `0x0804a619` teardown + 24B state clear `0x2000c3dc`.
- **Reads embedded factory map `0x080592e8` directly** (10-byte
  records; `*34`-index = multi-page layout ~9 pages × 34 widgets).
  Checks `0xedfefeca` sentinel on FLASH_OVERLAYS window `0x08070000`
  → user overlay overrides factory default [I on sentinel].
- ~90-byte template emitted on held contact (state==2) — Buchla
  Thunder-style grid constants [I].
- **Record byte0 = element type** {1=MIDI pad ×72, 3=grid/touch ×216,
  5=LED ×18} over the 306-record prefix (+9 appended = 315 total);
  cb2 page-change `0x08049968`–`0x080499d2` copies all 10 bytes
  verbatim to RAM; type field feeds dispatcher `0x08040a54`. byte1 =
  per-page subtype, byte7 = sequential widget id, byte9 = `0x3c`.
- Event descriptor table `0x08057058`, count 35.

### SINGLE_WIDGET (idx14) — one-widget mode [P]

- **NoOverlay has two consumers**: the boot mode-selection probe
  `0x08038c44` reads magic-dir slot `0x08070030` (dir offset 48) and
  returns mode 14 when populated, and cb1 below loads the same slot
  via `0x080390b0` — the slot doubles as the "single widget"
  descriptor (see `architecture.md` consume order, journal
  `0x08038c44`/`0x080390b0` entries).
- All four callbacks populated; dispatch on subtype byte
  `0x200002e8`: byte[0]≠4 → generic path (map `0x08054288`, handler
  `0x08040109`, 1 record); byte[0]==4 → byte[1]: **6=PTP**, **7=CUSTOM-family** (`0x080498xx` — `0x08049810` is literally CUSTOM's cb1; Buchla handlers are `0x080498ec`/`0x0804a18c`).
- cb1 `0x08040125` init `0x080390b0(…,48,1)`; cb2 `0x080401dd`
  per-frame `0x08041790(0,0x08054288,0x08040109,1)`; cb3 `0x08040169`
  render-commit `0x080411b0`; cb4 `0x08040191` teardown chain.
- Aux table `0x080542a4` (47×28B) via `0x08040694`.

### PTP (idx6) — Windows Precision Touchpad [P/I, high confidence]

- cb1 `0x08044729` init: zero 16B, cfg bytes, register ids 22–25.
- cb2 `0x08043c71` per-frame ~2700B state machine — **PTP HID
  digitizer report builder** [I]: per-contact consumed flags
  `0x2000d7bc[id]`, per-finger fields `0x2000d768/d778/d820/d8a0`,
  contact params `0x2000d64c+id*16` = {maxX,maxY,min,count,vel-f32},
  gesture window `0x2000d7cc`, ~500 ms timeout (`0x7a11f`), absolute-
  pointer report emit `0x080447a8`, per-contact sends ×256 via
  `0x0802db9c`.
- cb4 `0x08044719` teardown → `0x0802d398` reset. cb3 NULL.

### Trackpad Mouse Overlay (idx12) [P/I]

- cb1 `0x0804c625` → `0x0803ec84` render/commit; cb2 `0x0804c649`
  per-frame `0x08041790(0,0x0805742c,0x0804c608,1)`; cb3 `0x0804c629`
  commit flag 0; cb4 `0x0804c631` teardown `0x0803a5e4`.
- Event table `0x0805742c` → handler `0x0804c608` → ring `0x0804c660`.
  Defers to shared USB commit path; no LED observed [P-by-absence].

### MIDI / controller family — one shared engine [P]

All five modes' cb2 stubs tail-call **one engine `0x08041790(mode_idx,
flash_event_tbl, hit_fn, cell_cnt)`**; modes differ only by arguments.
Per-cell dispatcher `0x08040a54` routes by record type[0]:
{0:`0x0803de8c`, 1:`0x0803af18`, 2:`0x08044c58`, 3:`0x0803d0a0`,
4:`0x080425fc`, 5:`0x08042ed0`, 6:no-op}.

| mode | cb2 stub | event table | hit_fn | cells | channel |
|---|---|---|---:|---:|---|
| MIDI_PIANO | `0x0803fe34` | `0x08053e60` | `0x0803fdbd` | 38 | ch 0 |
| DUBSPOT | `0x0804280` | `0x080542a4` | `0x08040211` | 47 | ch 1+2 |
| MIDI_DRUMS | `0x080424e4` | `0x080547c8` | `0x08041f21` | 21 | ch 9 |
| GAMEPAD | `0x0804547c` | `0x08054a14` | `0x08045039` | 23 | — |
| MEDIA | `0x08045eac` | `0x08054c98` | `0x08045a71` | 66 | — |

- cb1: PIANO/DRUMS zero two 4-byte counters `0x2000c8e0/0x2000c8e4`;
  others no-op. cb3 (`+0x11`): copy flash records → `0x2000cc18`,
  loader, cfg-init `0x080411b0`. cb4 (`+0x15`): release-all /
  notes-off; GAMEPAD sends all-released HID report.
- **Event sinks**: USB-MIDI EP `0x84` IN — queue buffer `0x2000c5dc`
  (idx `0x200013e8`, cap 192); emitters `0x0803af18` (type-1 pad,
  21 behaviors via tbb), `0x0803a7f8` (CC/pitch/pressure),
  `0x0803aa50` (CC123 all-notes-off), `0x0803a690` (SysEx 16B).
  USB-HID EP `0x83` IN — `0x0803a5e4` builds 8-byte report
  `0x200013d4` → `0x08050d60(0x83,…,8)`. BLE mirror gated by flag
  `0x200013c1` (`0x080383e0`; skips USB queue when set, HID still
  mirrors).
- Type assignments: type1 = MIDI note/CC pad family (PIANO/DRUMS/
  DUBSPOT share emitter `0x0803af18`, differ by channel + note/CC map
  tables above) [P]; type2 = GAMEPAD HID [I]; type3 = MEDIA consumer
  keys [I]; type4/5/6 = LED/aux paths.
- **LED feedback [P]**: engine decays 24-byte strip buffer
  `0x2000c3dc` (>9 → −10/frame), writes intensity for event types
  4/5 and type-1 subtypes 11/16/17/18; per-contact marker
  `0x2000c710+id`; cb4 memsets the strip. Runs even with host
  transport down (LED-only path `0x080418d8`).
- **Haptic/buzzer path [P]**: emitters fire PB6 pulse patterns via
  `0x08043074` on touch/key events (~30 sites across type-0/1/2/4
  handlers; patterns hardcoded per site — see below). No
  record-driven sound selection exists.
- Transport gate `0x0804d6f4`: emits only when transport==USB(5) or
  BLE flag `0x200013c1` or `0x08043044`; all-zero → LED-only.

### Keyboard family — QWERTY / DVORAK / AZERTY / CUSTOM [P]

All four use the same `0x08041790` engine + `0x08040a90` queue-drain
dispatcher and the same HID/MIDI sinks; they differ only in map source
and constants. cb2 (+0xd) is the per-frame update, cb3 (+0x11) the
mode-enter init, cb4 (+0x15) the engine/drain+teardown.

- **Factory layouts**: cb3 copies each embedded map — QWERTY
  `0x08058998`, DVORAK `0x08058cb0`, AZERTY `0x08058fc8` (792-byte
  stride region) — into the shared RAM map `0x2000cc18`, overlays
  action bytes via `0x080390b0` from the magic dir `0x08070000`,
  rasterizes a 53×32 key bitmap (`0x08041d20` → `0x08035958`), then
  `0x080411b0` feature-scan + LED-setter init (`0x0803e83c/0x0803e6a0/
  0x0803e84c`).
- **CUSTOM**: parses the host-uploaded `.senselmap` **from the flash
  overlay window `0x08070000`** (magic `0xedfefeca`) via `0x08038d28`
  (count → `0x20001480`) — RAM `0x20000644` is the parser's *output*
  geometry dst, not its input; same engine downstream.
- **Key state**: 10-byte key records {type, subtype, up/down codes,
  pending tag, owner contact idx, base idx, count, force threshold};
  extended 13-byte array `0x2000d05c`; 9-byte queue records
  `0x2000c938` {key_rec, contact_rec, tag}; contact ping-pong maps
  `0x2000d53c`/`0x2000d058`; claim status `0x2000ca58` (4B/contact);
  caps-lock `0x20001410`; active flag `0x2000140d`.
- **Sinks**: HID report buffer `0x2000c6fc` → commit `0x08050d60`
  (USB EP3); key-event sink `0x0803dbfc`/`0x0803db28`; secondary
  queue `0x080383e0`; MIDI ring `0x2000c5dc` via `0x0803a7f8`.
  Keyboard events do **not** set the `0x20001370` contact-frame flag.

## Cross-mode summary

Every non-PROTOCOL mode is the same shape: cb3 loads/repacks a contact
map into `0x2000cc18`, cb2 runs `0x08041790` contact-scan → per-cell
type dispatcher `0x08040a54` → mode-specific emitters → USB HID EP3 /
USB MIDI EP `0x84` / BLE mirror, with the shared 24-byte LED decay
strip `0x2000c3dc` updated regardless of host state. PROTOCOL mode
skips all of this — its cb2 *is* the transport dispatcher.

## Extended findings [P/I]

- **`.senselmap` source correction**: parser `0x08038d28` reads the
  **flash overlay window** `0x08070000` (magic `0xedfefeca`), not RAM
  `0x20000644` — the latter is parser *output* (20-byte src records →
  28-byte geometry dst `0x20000644` + 10-byte event dst `0x2000cc18`).
  Second flash parser `0x08038f20` handles 16-byte records.
- **Type dispatcher `0x08040a54`** routes element types 0–6:
  type0 keyboard `0x803de8c`, type1 MIDI pad `0x803af18`, type2
  GAMEPAD `0x8044c58`, type3 media/touch `0x803d0a0`, type4
  chord/double-tap `0x80425fc`, type5 LED `0x8042ed0`, type6 `bx lr`
  no-op. Queue drain `0x08040a90` (count `0x2000141c`, entries
  `0x2000c938` stride 9). HID EP3 commit `0x08050d60`.
- **Rasterizer `0x08041d20`**: dims struct +8/+10 → 53×32 bitmap via
  `0x08035958` (keyboard family path).
- **Buchla layout**: ~9 pages × 34 widgets; record =
  `0x080592e8 + ((page*34 + widget) * 10)`; user-overlay gate reads
  flash `0x08070000`.
- **Widget hit-test engine**: `0x08040694(record*, f32 x, f32 y,
  flag)` — record = `{f32 x, f32 y, f32 w, f32 h, u8 shape @+0x10,
  u8 rot @+0x11}`; AABB pre-check then shape dispatch
  (2/3/4/default→rounded-rect distance), `rot`/256×2π rotation into
  local frame via `0x0805110b0`/`0x08051134`, f64 compares for
  half-plane tests. Element table `0x08057058` = **35 records ×
  28 B**: 34 interactive widgets + 1 full-surface background
  catch-all (-5,-5,240×140, last); tail = u16 pad + ptr→13 B
  per-widget state (`0x2000d05c`+i*13) + ptr→10 B grid record
  (`0x2000cc18`+i*10). Owned by **Buchla Overlay mode idx16** cb2
  `0x080498f1`: `*0x20001430==2` selects factory table via scan
  engine `0x08041790`+hitfn `0x08049891`, else custom grid path
  `(last_widget+9)*10` into `0x2000cc18`; hit-scan `0x08049890`
  iterates 34 records stride 28. `0x08042ed0` = type-5 (LED)
  widget handler via dispatcher `0x08040a54` case 5 — publishes
  effect params to `0x20001428`–`0x20001434` (LED task params).
- **Descriptor tail selector `0x08047698`** copies fields to state
  `0x2000179c`: +25→+0x21, +26→+0x34, +27/28→+0x1e, +29/30→+0x3a,
  +31→+0x47, +32..+39→scan config `0x08046ce4`.
- **Descriptor fields resolved**: `+4` flag = auto-detect candidate
  (sole reader `find_by_key` `0x08047782`); `+5..+8` = one u32
  "overlay signature" compared by `find_by_key` `0x08047786` (caller
  `0x0802cd50` — earlier `0x0804cd50` was a thunk, corrected), byte+6 alone = family tag {0x32,0x34,0x38}; the
  selector's u32@+5 compare vs {3,4,5,14,15,16} → flag `0x200013b4`
  is dead for factory records (runtime-extended records only).
- **Config tail = per-mode register defaults** (file offsets map to
  host regs via indirection table `0x08057738`): `+25`→`0x23`
  SCAN_DETAIL_CONTROL, `+26`→`0x3f` (mode-active flag), `+27/28`→
  `0x20/0x21` SCAN_FRAME_RATE (125/300/250/2000 per mode), `+29/30`→
  `0x45/0x46` CONTACTS_MIN_VALUE (120 pad modes else computed),
  `+31`→`0x53/0x54` BASELINE_DECREASE_RATE low byte; `+32..39` = two
  f32 {≈0.001, 2.0} (ART/SINGLE_WIDGET/CUSTOM {0.0005, 2.0}) fanned
  into 16× 296-byte channel configs at `0x2000d978` — per-channel
  EMA-smoother coefficients.
- **Buchla marker byte solved**: record byte0 = element type
  {1=MIDI pad, 3=grid/touch, 5=LED} — same field the type dispatcher
  `0x08040a54` reads; Buchla distribution 72/216/18 over the
  306-record prefix (+9 appended records). byte1 = per-page
  subtype, byte7 = sequential widget id, byte9 = `0x3c` const.
- Boot-init dispatcher `0x080475dc` calls cb+9 of all 17 records.
- **`0x60`–`0xff` header slack — resolved**: the `0x08070000`
  flash-window header is a u32 pointer array into the `.senselmap`
  data. Firmware touches only `+0x00` magic `0xEDFEFECA`, `+0x04`
  length, and pointer slots `+0x18` (preset dir), `+0x24` (settings
  dir), `+0x30` (overlay-slot probe), `+0x34` (Buchla event-emit
  data ptr); all other access is via caller-supplied slot offsets.
  No code references any offset ≥`0x60` — the tail is host-format
  reserved space, not firmware-consumed structure.

## Emitter internals [P/I]

Shared contract: dispatcher `0x08040a54` calls each type handler as
`(r0=cell ctx, r1=5-byte payload array {u32 contact_rec_ptr, u8
state}, r2=count)`. Contact record: `u8@0` index, `u16@2` x, `u16@4`
y, `u16@6` force, `u16@42` timestamp/aux. Descriptor bytes: `[0]`=type,
`[1]`=subtype, `[2..3]`=args, `[6]`=flags, `[7]`=LED start, `[8]`=LED
count, `[9]`=scale. Cell state = 28-byte records at `0x2000ca58`
(+0 ts, +4/+8 f32 x/y, +12 state, +16 prev-ts/force, +20 smoothed
velocity, +24/+25/+26 claim flags).

Queue/cell pipeline: engine `0x08041790` → builder `0x08040b10`
(ping-pong 128B banks `0x2000d058`/`0x2000d53c`, 96×13B records
`0x2000d05c`, contact→cell hit-test, per-contact 8B entries) → queue
`0x2000c938` stride 9 `{cell_ptr, contact_ptr, state}` count
`0x2000141c`; grouped events dispatch inline via 5-byte payloads at
`0x2000c8e8`. Drain `0x08040a90` = teardown flush only — replays
entries as synthetic state-5 events and memsets banks (does not clear
count; next builder resets). Drain callers are mode-leave stubs.

Per-type handlers:

- **type0 keyboard `0x0803de8c`**: tbb @`0x0803dedc`, 11 subtypes —
  group/claim multi-touch suppress (0/3/4/5), HID key (1,10),
  velocity keys on y/x axes w/ debounce (2/6), force-threshold (8),
  latched Fn-style key storing desc[2..4]→globals (9). HID sink
  `0x0803dbfc(idx, usage=desc[2], desc[4], press)`; desc[2]==0xa5 =
  consumer-control, 0xdf special. Factory key→usage records live in
  the compiled-in keymap `0x08057f00`–`0x08058088` (HID usages
  `0x1e`/`0x24`–`0x33`; see `usb-descriptors.md`). Haptic = `0x08043074` GPIOB PB6
  pulse (patterns 1–3) + `0x0804304c` timestamp latch.
- **type1 MIDI pad `0x0803af18`**: tbb @`0x0803afa4`, 21 subtypes —
  CC variants (0/16/17/18/1), pitch-bend f32 (2/5/6/19),
  position-quantized (3), velocity-from-position (8), note-off
  sweeper+counter (9/10), two-stage latch (11), vendor SysEx pad
  notify `F0 00 02 1D 00 <pad> 00 00 02 <state> F7` (12/14 —
  corrected by journal `sysex-protocol`; earlier `F0 7F 7F 07 06`
  reading was wrong), Program Change `0xC0|ch` cycling
  0–126 (13, counter `0x200013e0` decremented per press, emitted at
  `0x0803b8c2`), submode machine (15), canonical note on/off (20).
  LED strip `0x2000c3dc+desc[7]`×`desc[8]`=100 every press;
  aftertouch `0x7f` at force>5000 via `0x0803a814` with f32
  accumulator `0x200013e4` + count `0x200013f4` per channel.
  Mode counters `0x200013e0`/`0x200013ec`/`0x200013f0` are all reset
  by mode-leave teardowns (`0x0803aac8`/`0x0803aab8`/`0x0803aad8`)
  right after queue drain.
- **type2 gamepad `0x08044c58`**: `desc[1]`≤3; dual u8 axes via
  atan2-ish chain off `0x2000ca58` contact records + u16 button
  mask; normalized f32 + smoothing `0x0802d670`; `desc[3]==0xb4`
  axis-invert. State `0x20001460` (7B, byte0=7, change-counter
  `0x2000145c`) → emit `0x08044bc4` → **EP `0x87`** 7-byte report
  (doorbell `0x20001216`) — dedicated second HID interface.
- **type3 media/touch `0x0803d0a0`**: coords ×`0.0078125`; MIDI/touch
  sink `0x0803cd08` (14-bit, statuses 8–14); HID absolute path
  `0x0803d918`/`0x0803da5c`/`0x0803d924` → 15B report **EP `0x85`**.
- **type4 composite `0x080425fc`** — `desc[1]` subtypes:
  - `3`→`0x0803e6d0`: single-pointer 15B digitizer report, EP `0x85`.
  - `4`→`0x0803eab0`: multi-touch trackpad, EP `0x85`.
  - `5`→`0x0803ec94`: joystick, 8B report EP `0x83`.
  - `8`→`0x0804838c`: 10-slot multitouch digitizer — slot table
    `0x2000f080` ×24B `{id u32, state u8, x/y/pressure f32, flag}`
    (init `0x080482e0`), 9B reports staged `0x2000f170` →
    `0x0803d8f4` → EP `0x85` (doorbell `0x2000120c`, USB ISR
    `0x0804d22c`); pressure gates 0.0625/255.0; release = id→-1
    in-handler. Sibling `0x0803d924` emits 15B type-3/9 reports
    same EP/doorbell.
  - `9`→haptic/double-tap state machine: `desc[2]` persistent state
    0–4, `desc[4]<<3` pressure threshold → `0x0804304c` timestamp
    latch (copies `0x20001374`→`0x20001438`, pure RAM) +
    `0x0803074` GPIOB **PB6** pulse patterns 0–3
    (click/double-click) — the haptics actuator path.
  - generic (chord path): latches `desc[1]`→`0x20000c03`,
    `desc[3]`→`0x20001424`, `desc[4]`→`0x20001425` (stores
    `0x08042628`–`0x080426b6`, gated on `desc[4]==1`). Mode-entry
    injector `0x08042a84` — called every scan iteration from engine
    `0x08041790` at `0x08041bfc` — stamps the latched bytes into
    every type-4 widget record's `+3`/`+4` (`desc[3]`→+3,
    `desc[4]`→+4); `0x20000c03` (`desc[1]`) has no static readers —
    computed access only.
  - **Chord mechanism decoded**: poller `0x0804821c` (while
    chord-armed) invokes the *same* scan engine `0x08041790` over a
    dedicated 20-entry flash table `0x080553d0` (stride 28 B) with
    callback `0x08047d11` — a positional hit-test that iterates the
    20 records calling shared `widget_hit_test` `0x08040694` on the
    contact (s0/s1) coords and returns the first-hit index or −1.
    Teardown/validator `0x08047d70` walks `*(0x2000178c)` records,
    normalizing u16 dims (`+8`/`+0xa`) by 1000.0 and gating on
    thresholds (~65/14/8.5/2.6 constants) — chord-zone geometry
    validation. Hit records flow through the standard type-4
    emitter path; record `+3`/`+4` are the injected per-zone config
    bytes (exact trigger semantics still undecoded).
- **type5 LED `0x08042ed0`**: writes `0x2000c3dc+desc[7]` value 100
  ×`desc[8]`; publishes effect-mode registers `0x20001428/2c/2d/30/34`
  consumed by LED task `0x080498f0` and gate helpers `0x08042e7c+`.
- **type6** `0x0804c600` = `bx lr` no-op.

EP map: `0x83`=HID trackpad/joystick, `0x84`=USB-MIDI, `0x85`=Sensel
digitizer (9B type-4/sub-8 + 15B type-3/9 reports, doorbell
`0x2000120c`), `0x87`=gamepad HID (7B, doorbell `0x20001216`).

Accessor/override family `0x08042e7c`–`0x08042ec4`: type5 LED emitter
publishes `0x20001428/2c/2d/30/34`; gate `0x20001434` makes queue
builders substitute global threshold `read(0x2000142d)<<3` for each
desc's own `desc[9]<<3` — a host/mode-published sensitivity override
consumed by emitter types 0/1/3; `0x2000142c` mode byte gates
drain-path cell marking; `0x20001428`/`0x20001430` are LED-task
effect params read/written only by LED task `0x080498f0`.
