# Overlay / mode engine — pseudocode

Curated pseudo-C of the mode/overlay runtime: descriptor table,
hardware auto-detect, mode selection, shared contact-scan engine, and
the per-type emitter families. Source evidence:
[`../overlay-engine.md`](../analysis/overlay-engine.md)
[`../architecture.md`](../analysis/architecture.md) §5–6,
[`../../firmware/overlays.md`](../overlays.md)
Application image; RAM addresses marked.

## Mode descriptor table

```c
#define MODE_DESC_FLASH  0x0805b30c   // 17 × 0x28 B [confirmed]
#define MODE_DESC_RAM    0x2000039c   // .data copy — sole population
                                     // path, NO host-writable path
struct mode_desc {                     // stride 0x28 [confirmed]
    char    *name;                     // +0   → packed blob 0x08058824
    uint8_t  autodetect;               // +4   flag (sole reader
                                       //      find_by_key 0x08047782)
    uint32_t signature;                // +5..+8 u32 overlay signature
    void   (*cb1_boot)(void);          // +9   fired once for all 17
                                       //      at 0x080475dc (caller
                                       //      0x0802d226) [confirmed]
    void   (*cb2_frame)(void);         // +0xd per-frame, selected mode
                                       //      only; helper 0x08047670
                                       //      ← main loop 0x0802ce64,
                                       //      gated on frame-ready
                                       //      0x2000134d [confirmed]
    void   (*cb3_enter)(void);         // +0x11 mode-enter/post-init
    void   (*cb4_leave)(void);         // +0x15 mode-leave/deinit
    uint8_t config_tail[15];           // +25..+39 per-mode register
                                       //      defaults + two f32
                                       //      channel coefficients
};
// NULL-slot modes: INVALID(0)/STANDBY(1) all-NULL (scan runs,
// nothing emitted); PROTOCOL(2) cb2 = transport dispatcher itself
// 0x0802ff8c; PTP(6) cb3 NULL; SINGLE_WIDGET(14) dispatches on
// subtype byte 0x200002e8 → PTP(6)/CUSTOM(7) [confirmed]
// SINGLE_WIDGET slot 48 ("NoOverlay") has TWO consumers: the boot
// mode-selection probe 0x08038c44 reads magic-dir slot 0x08070030
// and returns mode 14 when populated; cb1 loads the same slot via
// 0x080390b0 — the slot doubles as the single-widget descriptor
// [confirmed, analysis/overlay-engine.md §SINGLE_WIDGET]
// selected mode index: byte 0x20001478 [confirmed]
```

Mode table (17 entries, cb addresses from flash records) — see
`overlay-engine.md` for the full enumeration; notable:

```c
// idx  name              cb1        cb2        cb3        cb4
//  3   MIDI_PIANO        0x0803fe1c 0x0803fe34 0x0803fe4c 0x08040000
//  7   GAMEPAD           0x080450c4 0x0804547c 0x080450c8 0x08045464
//  9   QWERTY            0x08048f38 0x0804918c 0x08048f3c 0x0804917c
// 13   MEDIA             0x08045b44 0x08045eac 0x08045b48 0x08045e20
// 15   CUSTOM            0x08049810 0x08049870 0x08049814 0x08049848
// 16   Buchla Overlay    0x080498ec 0x080498f0 0x0804a18c 0x0804a618
```

## Hardware auto-detect

```c
uint16_t read_overlay_signature(void) {        // poller 0x08044b48 [confirmed]
    // SPI3 GPIO expander dev 0x27 (MCP23S17-class):
    //   GPIOA reg 0x12 | GPIOB reg 0x13 << 8 → u16 sig
    //   all-pin change-interrupt → INT→PF10/EXTI10
    // EXTI10 handler 0x08044b80 → sets latch 0x20001458, re-arms
    //   one-shot (edge-driven, not polled) [confirmed]
    // sig cached at 0x20001454; byte+5 of matching descriptor =
    //   member slot | keyboard-layout id; byte+6 = family tag
    //   {0x32 GAMEPAD/MEDIA/BUCHLA, 0x34 PIANO/DRUMS/ART,
    //    0x38 kb family} [confirmed]
    // same u16 surfaces to host as reg 0xf2 HALL_EFFECT_STATUS [confirmed]
}

int find_by_key(uint32_t sig) {                // 0x08047782 [confirmed]
    // scans 17×0x28 RAM records @0x2000039c for desc.signature == sig;
    // only records with autodetect flag (+4) are candidates.
    // signature u32 compared verbatim — byte+6 is sensed hall data
    //   (expander reg19→byte+6), family discrimination is intrinsic
    //   to the hardware signature, not a separate mode selector
}
// caller 0x0802cd50 in main loop 0x0802ce7c → mode_selector() [confirmed]
```

## Mode selection

```c
void mode_selector(int idx) {                  // 0x08047698 [confirmed]
    old = current;                             // 0x20001478
    if (old >= 0) old_desc->cb4_leave();       // cb+0x15 →
                                             // 0x0803a8b0/0x0803abb0
    current = idx;
    // config tail → register defaults (selector copies):
    //   +25→regfile+0x21, +26→+0x34, +27/28→+0x1e (frame-rate u16),
    //   +29/30→+0x3a, +31→+0x47, +32..+39 → scan config 0x08046ce4
    //   (+32..39 = two f32 {≈0.001, 2.0} channel coefficients fanned
    //    into 16×296B configs @0x2000d978) [confirmed]
    desc = &MODE_DESC_RAM[idx];
    if (desc->cb3_enter) desc->cb3_enter();    // blx
    // mode → DIM geometry via 0x0802c0f4(desc+0x19 → regfile+0x21)
}
// invoked at boot, on auto-detect, on host-forced PROTOCOL mode
// (0x08030226); every transition is inside normal flow — no reset [confirmed]
```

## Shared contact-scan engine

```c
void contact_scan(void *map_desc, void *hit_fn, int cell_cnt) {
    // engine 0x08041790(map_desc, per-contact cb, count) [confirmed]
    // iterates contact records: count 0x20001398,
    // ptr array 0x2000bb90[i] via 0x080382c4/0x080382f0;
    // skips records with byte[1]==3 (dead/release) [confirmed]
    // → builder 0x08040b10: ping-pong 128B banks 0x2000d058/
    //   0x2000d53c, 96×13B element objects 0x2000d05c,
    //   contact→cell hit-test, per-contact 8B entries
    // → queue 0x2000c938 stride 9 {cell_ptr, contact_ptr, state},
    //   count 0x2000141c; grouped events dispatch inline via
    //   5-byte payloads at 0x2000c8e8 [confirmed]
}

void type_dispatch(uint8_t *record) {          // 0x08040a54 [confirmed]
    // routes by record byte0 = element type:
    switch (record[0]) {
    case 0: keyboard_emit(record);   break;    // 0x0803de8c, tbb 11 sub
    case 1: midi_pad_emit(record);   break;    // 0x0803af18, tbb 21 sub
    case 2: gamepad_emit(record);    break;    // 0x08044c58
    case 3: media_touch_emit(record);break;    // 0x0803d0a0
    case 4: composite_emit(record);  break;    // 0x080425fc, desc[1] sub
    case 5: led_widget_emit(record); break;    // 0x08042ed0
    case 6: break;                               // no-op
    }
}
// handler contract: (r0=cell ctx, r1=5B payload {u32 contact_rec,
//   u8 state}, r2=count) [confirmed]
// descriptor bytes: [0]type [1]subtype [2..3]args [6]flags
//   [7]LED start [8]LED count [9]scale [confirmed]
// cell state: 28B records @0x2000ca58 (+0 ts, +4/+8 f32 x/y,
//   +12 state, +16 prev-ts/force, +20 smoothed vel, +24..26 claims) [confirmed]
// queue drain 0x08040a90 = teardown-only replay of synthetic
//   state-5 events on mode leave [confirmed]
```

## Map storage & parsers

```c
// flash overlay window 0x08070000, magic 0xedfefeca (LE word) [confirmed]
// 11-slot directory (entries 12..52); slot = one consumer family:
//   12 QWERTY→0x080390b0/79   16 Piano→0x08038f20/38
//   20 MusicProd→0x08038f20/47 24 DrumPad→0x08038f20/21
//   28 Art→0x08039234/20      32 Gaming→0x080393f4/23
//   36 Morph settings→0x08038bdc/9B → 0x200002f8
//   40 VideoEditing→0x080390b0/66 44 CUSTOM→0x08038d28/96
//   48 NoOverlay→0x080390b0/1 52 BuchlaThunder→inline+0x08038c6c/34
// parsers: 0x08038d28 = 20B src records → 28B geometry 0x20000644
//   + 10B events 0x2000cc18; 0x08038f20 = 16B records [confirmed]

void map_commit(void) {                        // 0x080411b0 [confirmed]
    // memsets 13B element-object span 0x2000d05c–0x2000d53b
    //   (96 objects); feature-scan + LED-setter init
    //   0x0803e83c/0x0803e6a0/0x0803e84c
}

// fallback: factory map commits to 0x2000cc18 FIRST, overlay layers
// on top; gate failure = silent factory fallback — EXCEPT CUSTOM,
// which goes inert (count 0 gates scan helper 0x08049870) [confirmed]
// validation is thin: sentinel + non-0xffffffff dir/version words;
// only settings reader adds loose slotptr window check; no length
// or dst-bounds checks anywhere [confirmed]
// host .senselmap→flash writes use generic window-0xc5 engine
//   0x08038abc — immediate per-page erase+program, NO format
//   validation on write; validity enforced consume-side only
//   (0xedfefeca magic, slot version floors >6/>14/>16) [confirmed]
```

## Emitter families (type handlers)

```c
// type0 keyboard 0x0803de8c — tbb @0x0803dedc, 11 subtypes [confirmed]
//   group/claim suppress, HID key, velocity keys (y/x axes),
//   force-threshold, latched Fn-style; HID sink 0x0803dbfc →
//   EP3 report via 0x08050d60; haptic PB6 pulse 0x08043074;
//   NOTE: 0x08057f00–0x08058088 is NOT a keymap — it is the
//   MIDI_DRUMS preset record blob in the overlay data bank
//   (corrected usb-descriptors.md/data-tables.md) [confirmed]
// type1 MIDI pad 0x0803af18 — tbb @0x0803afa4, 21 subtypes [confirmed]
//   CC/pitch-bend f32/SysEx/PC/note sweeps/aftertouch(force>5000);
//   sinks: USB-MIDI ring 0x2000c5dc→EP0x84, SysEx families
//   (Identity reply mfr 00 02 1D; vendor F0 00 02 1D subs)
// type2 gamepad 0x08044c58 — dual u8 axes (atan2-ish) + u16 button
//   mask → f32 state 0x20001460 (7B) → EP0x87 7-byte report [confirmed]
// type3 media/touch 0x0803d0a0 — coords ×0.0078125 → MIDI-touch
//   sink 0x0803cd08 + 15B digitizer EP0x85 [confirmed]
// type4 composite 0x080425fc — desc[1] subtypes:
//   3 single-pointer / 4 multitouch trackpad → EP0x85;
//   5 joystick → EP0x83; 8 ten-slot multitouch 0x2000f080→EP0x85;
//   9 haptic FSM → PB6 patterns (dormant: no factory subtype-9) [confirmed]
//   generic = chord path: desc[1]→0x20000c03, desc[3]→0x20001424,
//     desc[4]→0x20001425 (stores 0x08042628–b6, gated desc[4]==1);
//     mode-entry injector 0x08042a84 (called per scan iter from
//     0x08041790 @0x08041bfc) stamps them into type-4 widget recs
//     +3/+4; 0x20000c03 has no static readers (computed) [confirmed]
//   chord mechanism: poller 0x0804821c runs scan engine 0x08041790
//     over dedicated 20-entry flash table 0x080553d0 (stride 28 B);
//     callback 0x08047d11 = positional hit-test — iterates records
//     calling widget_hit_test 0x08040694 on contact coords, returns
//     first-hit index or −1; teardown 0x08047d70 validates zone
//     geometry (u16 dims /1000.0, threshold gates) [confirmed]
// type5 LED/sensitivity 0x08042ed0 — strip writes + global
//   sensitivity overrides 0x20001428/2c/2d/30/34 consumed by
//   emitters 0/1/3; widget handler via case 5 [confirmed]
// type6 = no-op [confirmed]

// keyboard family (QWERTY/DVORAK/AZERTY/CUSTOM) shares engine +
// sinks; differs only in map source: factory maps
//   QWERTY 0x08058998 / DVORAK 0x08058cb0 / AZERTY 0x08058fc8 →
//   rasterizer 0x08041d20 → 53×32 bitmap 0x08035958 → RAM map
//   0x2000cc18; CUSTOM parses uploaded .senselmap via 0x08038d28
//   (count → 0x20001480) [confirmed]
// LED feedback: 24-byte strip buffer 0x2000c3dc decays >9→−10/frame,
//   written for event types 4/5 + type-1 subtypes 11/16/17/18;
//   runs even with host transport down (LED-only 0x080418d8) [confirmed]
```

## Widget hit-test engine

```c
int widget_hit_test(void *record, float x, float y, int flag) {
    // 0x08040694 [confirmed] — record = {f32 x,y,w,h,
    //   u8 shape @+0x10, u8 rot @+0x11}
    // AABB pre-check → shape dispatch (2/3/4/default→rounded-rect
    //   distance); rot/256×2π rotation into local frame via
    //   0x0805110b0/0x08051134; f64 compares for half-plane tests
}
// element tables: 0x08057058 = Buchla 35×28B (34 widgets + bg
//   catch-all); 0x08053e60 = MIDI_PIANO 38×28B key geometry;
//   0x08054000–0x08057000 = per-mode 28B {x,y,w,h mm,0,elem-obj ptr,
//   grid-cell ptr} incl. three 79-record keyboard blocks with ANSI
//   geometry [confirmed]
// MIDI_PIANO cb3 0x0803fe4c: verbatim 19×20B memcpy flash 0x08057c60
//   → 0x2000cc18; each 20B = two 10B key sub-records
//   {type,key-group,modifier,MIDI note,index,tag} for 38 keys;
//   dir overlay ≤16 entries @+0x26 applies user note-remaps first
//   [confirmed]
```

## Gaps

- State-struct field consumers beyond the decoded map [unknown].
- Chord path: trigger/emit semantics of record `+3`/`+4` and
  `0x20000c03` (`desc[1]`, computed access only) remain undecoded;
  mechanism (20-zone hit-test table + injector) is confirmed above.
- `.senselmap` writer path into flash = window-0xc5 engine (decoded);
  consume-side validation is thin by design [confirmed].
