# Sensel Morph Overlay Flash Format

This document describes how the SenselApp stores overlay configurations in the Morph's flash memory, as implemented in the official SenselApp (April 2019 Unity/Mono build, `Assembly-CSharp.dll`). The write path (`FlashMap`), the read path (`ReadOverlays`/`ReadMap`), and the constant data tables are mutually consistent.

**Status: hardware-verified.** The independent [senseless](https://github.com/tymcode/senseless) project flashed a map based on the same format on firmware 0.19.216 — read back byte-exact, other slots untouched, active after reboot — and their `senseless` tool implements backup/flash/restore/clear. Their findings are integrated below.

## Factory presets live in the firmware, not flash

The extracted application image (see `../firmware/application.md`) shows that **factory overlay presets are compiled into the firmware** — a complete overlay-type enumeration string table (`INVALID, STANDBY, PROTOCOL, MIDI_PIANO, DUBSPOT, MIDI_DRUMS, PTP, GAMEPAD, ART, QWERTY, DVORAK, AZERTY, Trackpad Mouse Overlay, MEDIA, SINGLE_WIDGET, CUSTOM, Buchla Overlay`) followed by structured contact-map definitions (five embedded maps carved at flash `0x080588d0`–`0x08059f36`: ART/QWERTY/DVORAK/AZERTY/BUCHLA). Production devices therefore ship with the flash preset slots **empty**: the flash region is exclusively for user customization (Innovator's Overlay) and runtime state (No Overlay trackpad, device settings). This explains why slots 2–14 are unwritten on a production device. `sensel-tools/extract-factory-maps` carves the embedded maps to `.senselmap` directly from `application.bin`.

### Compiled-in data tables (firmware-proven)

The application's data bank (`0x08057000`–`0x0805c29c`) plus the element-geometry tables just below it (`0x08054000`–`0x08057000`) hold every factory overlay's runtime data, fully mapped in `../firmware/analysis/data-tables.md` with per-table consumers in `../firmware/analysis/data-usage.md`:

- **Mode descriptor table** `0x0805b30c` — 17 records × 0x28 bytes `{name, flag, u32 signature, cb1–cb4 lifecycle callbacks, 15-byte config tail}`, copied to RAM `0x2000039c` at boot; the signature-match mechanism is described below.
- **MIDI_PIANO** — 19×20-byte key records `0x08057c60`+ (38 keys: 10 black D4–A#5, 15 white C4–C6, controls; two 10-byte sub-records each) + `0x26`-offset note-remap overlay + `03 3c`-tagged control records.
- **GAMEPAD** — cb3 `0x080450c8` blob `0x08058498`: 23×10-byte preset/event records (no config header), repacked into the widget grid `0x2000cc18`; its tail `0x08058580` is a live 12-byte GPIO descriptor.
- **MEDIA** — 33×20-byte Innovator's-format records `0x08058590` (the same layout `.senselmap` uploads use) + 66×28-byte element geometry table `0x08054c98` driving a 53×93 matrix hit-test.
- **MIDI_DRUMS** — factory preset blob `0x08057fb4`–`0x08058087` (21×10-byte records) consumed by cb3 `0x0804218c`; the earlier "keyboard HID keymap" reading of `0x08057f00`–`0x08058088` was wrong — that region is preset data, not HID usages. The `0x08058088`+ span is the live 999-byte PTP HID report descriptor (see `firmware/analysis/usb-descriptors.md`).
- **Buchla** — 35×28-byte element table `0x08057058` (`{f32 x,y,w,h, u8 shape, u8 rot}` hit-test records).
- **Factory element-geometry tables** `0x08054000`–`0x08057000` — 28-byte `{x, y, w, h}` f32-mm rect records, each binding an element to a 13-byte runtime state object (`0x2000d05c+k·13`) and a 10-byte grid cell (`0x2000cc18+k·10`). The three keyboard blocks (`0x08055650`/`0x08055ef4`/`0x08056798`, 79 records each) carry verified ANSI geometry per layout — QWERTY/DVORAK/AZERTY variants, spacebar 69.99×34.33 mm — i.e. exact physical key positions in mm without parsing `.senselmap` files.
- Element tables share one 28-byte record format hit-tested by `0x08040694` (shape dispatch 2/3/4/default→rounded-rect, rotation-aware); the geometry records above use the same stride with default shape/rotation.

## Region layout (17408 bytes total)

Host-side extraction and backup of the full region is tooling-supported: `sensel-tools/dump-flash` (read-only, two-pass verified), and `sensel-tools/extract-overlays/extract-overlays.py` converts a dump into `.senselmap` interchange files importable by the official app — extraction of overlay configurations from the device is therefore fully tooling-covered (positions excepted: they are not stored in flash for preset overlays).

The overlay flash region begins with a 96-byte header:

```
offset 0x00:  ca fe fe ed          validation magic ("cafefeed")
offset 0x04:  00 44 00 00          le32 = 0x4400 = 17408 — total overlay region size
offset 0x08:  01 00 00 00          le32 = 1 — region format version
offset 0x0c:  slot directory, 0xff-filled when empty
```

The slot directory holds eleven 4-byte entries, one per overlay type, at fixed header offsets. Multiple overlays coexist in flash. **Firmware-proven**: each entry is a raw little-endian flash pointer — the parser `0x08038d28` dereferences it directly with no bounds check (only `!= -1` and first-word version `> 0x10` are tested); the `07 08` high bytes are simply the upper half of `0x0807xxxx` addresses, not a layout declaration. Host-side, `ReadOverlays` treats `[0]` as presence and `[1]` as a 256-byte-unit offset when *writing* entries — the on-flash result is the pointer either way.

| Header offset | Overlay type | Data offset | Data size |
|---:|---|---:|---:|
| 12 | QWERTY Keyboard | 1024 | 1024 |
| 16 | Piano | 2048 | 1024 |
| 20 | Music Production | 3072 | 1024 |
| 24 | Drum Pad | 4096 | 1024 |
| 28 | Art | 5120 | 1024 |
| 32 | Gaming | 6144 | 1024 |
| 36 | Morph (device settings) | 7168 | see below |
| 40 | Video Editing | 8192 | 1024 |
| 48 | No Overlay | 10240 | 1024 |
| 44 | Innovator's | 11264 | 2048 |
| 52 | Buchla Thunder | 13312 | 4096 |

The fixed presets tile 1024 bytes each from 1024 to 9216; Innovator's and Buchla Thunder use larger allocations for their user-configurable content. Hardware-read region counts per overlay type (senseless): QWERTY 79, Piano 38, Music Production 47, Drum Pad 21, Art 20, Gaming 23, Video Editing 66, No Overlay 1, Innovator's 96, Buchla Thunder 306. Slot 36 is not a contact map at all but the **device-settings slot** (9 setting bytes) — the "Morph" entry the app shows for changing default device behavior when no overlay is attached. The region tiles exactly: Innovator's 11264 + 2048 = Buchla's 13312, Buchla + 4096 = region end 17408, No Overlay 10240 + 1024 = Innovator's start. Bytes 256–1023 and 9216–10239 are unused gaps.

The application reads the directory back in `ReadOverlays`: it reads all 17408 bytes, checks each slot's directory entry (non-`0xffffffff`), and parses populated slots. The exact presence-byte offsets, slot-type mapping, `ReadMap` offset/version rules, and the nine device-settings byte meanings are IL-mapped in [app.md](app.md#reading-overlays) and [app.md](app.md#device-settings-slot).

## The write sequence (`SenselAppMapper.FlashMap`)

Uploading an overlay performs exactly this sequence:

1. Read the first 96 bytes of `0xc5` `FLASH_OVERLAYS` (variable-size read) and merge them into the header template, preserving the directory entries of other overlays already on the device.
2. Write the overlay map data: `WriteRegisterVS(0xc5, map_data, param)` where `param` is the byte offset within the flash region (the overlay's data page × 256).
3. Write the 96-byte header: `WriteRegisterVS(0xc5, header, 0)` — **after** the data, a safety ordering: the header carries the validation magic, so an interrupted upload leaves an invalid header rather than a half-written valid image.
4. Reset: `WriteRegister(0xc8 FLASH_APP_RESET, [1])` — plain system reset; the variable-write path has already programmed flash, so the reset makes the new content take effect on the next boot.
5. Close the device and wait ~2 s; the device re-enumerates with the new overlay active.

`ClearMaps` erases overlays by writing 512 × `0xff` at offset 0 (hardware-verified by senseless), then the same reset.

## Map data format

Byte 0 of each overlay's data region is the map format version (`MAP_VERSION` = **19** in the April 2019 build, tracking firmware 0.19), followed by 3 zero bytes, then the cell records.

Cell record layout differs by overlay kind (hardware-verified by senseless):

- **Innovator's** — each cell is a fixed 20-byte record: 7 event-value bytes, 3 LED bytes, 8 position-rectangle bytes (4 coordinates × 2 bytes fixed-point: whole part byte, then fractional part × 256 mm), then settings bytes 0 and 4. Positions are explicit because the blank overlay has no fixed geometry.
- **Physical preset overlays** — the 8 position bytes and 2 settings bytes are absent (region positions are implicit in the printed overlay's design); the record is the 7 event-value bytes plus 3 LED bytes, followed by the label as `0x0d 0x0d` + ASCII + `0x0d 0x0d` (the `.senselmap` file name without extension).

The built-in default layouts for every preset overlay (Art, Buchla, Drum Pad, Gaming, Keyboard, …) are stored as constant arrays in the application binary.

## Event value encoding (7 bytes per cell)

**Byte 0 — widget category** (`SenselWidgetType`):

| Value | Category |
|---:|---|
| 0 | keyboard |
| 1 | MIDI |
| 2 | gamepad |
| 3 | MPE |
| 4 | touchpad |
| 5 | setting |
| 6 | string |

**Byte 1 — event type within the category.** For keyboard cells (`SenselKeyboardWidgetType`): 0 = simple key, 1 = key button, 2/6 = vertical/horizontal slider, 3–5 = key/CC with function-layer variants, 7 = knob, 8 = pressure levels, 9 = knob modifier. For MIDI cells (`SenselMidiWidgetType`): 0/1 = toggle/momentary, 2 = MPC pad, 3 = knob, 4 = slider, 5 = mini piano (black keys), 6 = note toggle, 7/8 = octave down/up, 9/10 = scene down/up, 11 = harmonizer, 12/13 = program down/up, 14 = MMC, 15/16 = sustain (toggle), 17 = velocity, 18 = pitch bend, 19 = white piano key, 20 = vertical slider.

**Bytes 2–6 — type-specific payload**, partially decoded:

- **Simple keyboard key** (`0 0 KK 0 0 0 0` for letters/digits): byte 2 is the **USB HID keycode** — the key rows decode to exactly `q w e r t y u i o p`, `a s d f g h j k l`, `z x c v b n m` (HID usages 20, 26, 8, …), digits 1–0 as usages 30–39, modifiers as usages 224–230 (`0xe0`–`0xe6`).
- **Keys with a function layer** (arrow keys doubling as home/end/page up/down, and the function-key row): byte 2 is the primary HID keycode, byte 3 the function-layer keycode — arrows decode as 79–82 with alternates 74–78; F1–F12 appear as byte1 = 4 with byte 2 = key number 1–12 and byte 3 = HID usages 58–69.
- **Piano keys** (`1 5 0 NN 0 0 0` black, `1 19 0 NN 0 0 0` white): byte 3 is the **MIDI note number** — the default piano layout spans two octaves starting at C4 = 60.
- **MIDI control cells** (octave/program/scene shift, sustain, pitch bend, MMC): type byte only, payload bytes zero.
- **Note event parameters** (from the deserializer, exact byte positions vary by widget type): channel, note, aftertouch mode, threshold index into the app's threshold table, LED mode, and a bitfield with bit 7 = pitch bend enable.

**MPE regions** (hardware-verified decode from senseless): v1 = sub-type (MPE note / XYZ), v2 = MIDI note, v3/v4/v5 = X/Y/Z(pressure) destinations where 0 = off, 1–127 = CC number, 128 = pitch bend, 129 = poly aftertouch, 130 = channel aftertouch; v6 = flags — bit0 14-bit, bit1 absolute X, bit2 absolute Y, bit3 *no* snap-back, bit7 plus bits 4–6 = pitch-bend span index (0 = 460 mm, 1 = 230 mm, 2 = 130 mm, 3 = 920 mm, 4 = 1840 mm finger travel for the full bend range, 5 = no pitch bend).

**The third LED byte (l2) is the touch threshold** — one of 0, 5, 12, 20, 40, 60, 80, 120, 160, 200, 250 (senseless, hardware-verified).

For the remaining widget types, the authoritative parameter lists of the editor deserializers (`SenselApp*Event::SetValues`) define what the payload bytes encode, in order:

```
CC / CCSlider    (type, channel, cc, aftertouch, threshold, led)
Note             (channel, note, aftertouch, threshold, led, pitchbend)
CustomMIDI       (custom, aftertouch, threshold, led)
MMC / Setting    (custom, aftertouch, threshold, led)
Gamepad          (button, custom, threshold, led)
Keyboard         (key, fn_layer, modifiers, threshold, led)
KeyboardSlider   (type, key, fn_layer, modifiers, threshold, led)
Media            (key, fn_layer, modifiers, threshold, led)
MPE / XYZ        (note, x_dest, y_dest, aftertouch(z), settings, led, threshold)
Morph            (note, x, y, aftertouch, x_cfg, y_cfg, led, range, low_power)
Touchpad         (custom, material, click_value, threshold, led)
String           (val, val2, val3, threshold, led)
Layout           (x, y, w, h, hex, shape, rotation)  — positional only, no event bytes
```

Notable semantics visible here: keyboard-family cells carry a modifier bitmask alongside primary and function-layer keycodes; touchpad cells distinguish the emulated tool *material* (stylus/paintbrush/hand) and click behavior; the `Morph` event (the device-settings slot) exposes low-power mode and XY range configuration. The exact byte-index-to-parameter mapping is partially decoded (threshold and LED consistently occupy the trailing bytes, matching the hardware-verified l2 = touch threshold); exported `.senselmap` files provide a user-level ground-truth path for completing it.

## Overlay auto-detection (firmware-proven)

Firmware (application image) resolves the mechanism behind the app's `0xf2` `HALL_EFFECT_STATUS` reads:

- A SPI3 GPIO expander (dev `0x27`, MCP23S17-class — 16 digital inputs, all polarity-inverted, interrupt-on-change on every pin) produces a **16-bit signature** = `GPIOA | GPIOB<<8`, cached and exposed to the host as `0xf2`.
- The signature is **edge-triggered, not polled**: the expander's INT line fires PF10/EXTI10, which re-arms a one-shot latch; the firmware re-reads the expander only after a change interrupt.
- Mode selection matches the signature **verbatim** against a u32 field in each of the 17 mode-descriptor records: low byte = member/variant id (e.g. QWERTY `0x02`, DVORAK `0x22`, AZERTY `0x12`), high byte = product family (`0x38` keyboards, `0x34` MIDI/ART, `0x32` gamepad/media/Buchla). Auto-detect can be disabled via register `0x23` ≠ 0.
- The 16 bits are **magnetically actuated hall sensors** — live-verified: an external magnet swept along the device edges toggles individual bits with no overlay seated (see hardware.md). Overlays carry layout-specific magnets; the signature is the triggered-sensor bitmask. The app's `OVERLAY_REGS` table is the host-side mirror of the same signatures.

## Flash slot → mode consumption (firmware-proven)

Each populated slot has exactly one consumer: dir-readers `0x08038f20`/`0x080390b0`/`0x08039234`/`0x080393f4` serve the preset modes (Piano/MusicProd/DrumPad/Art/Gaming/VideoEditing), `0x08038d28` serves CUSTOM (Innovator's), `0x08038bdc` serves the device-settings slot, and Buchla applies its slot at mode-entry *and* per-page-change. Missing/corrupt slots silently fall back to the factory map — **except CUSTOM, which has no factory fallback and goes inert** when its slot is absent. Only QWERTY consumes the keyboard slot (dir 12); DVORAK and AZERTY read no overlay slot. Validation is thin by design: sentinel magic + non-`0xffffffff` directory/version words only.

## Register configuration

The overlay flash format contains only the directory and map data — no register initialization exists anywhere in the overlay machinery, and the application never writes the tuning registers (see [registers.md](registers.md)). The tuning registers (`0x34`–`0x3b`, `0x4c`–`0x55`, PTP family) are factory-configured only; neither runtime writes nor overlay configuration ever change them after manufacturing.

## The `.senselmap` interchange format

Maps are exported/imported as plain text with newline-separated top-level fields and comma-separated array elements (format of `SenselAppMap::GetMapStr`):

```
SenselMap
<version>
<values dim0>
<values dim1>
<values rows>            comma-separated byte values, one row per line
<values_original rows>
<overlay>
<name>
<led dim0>
<led dim1>
<led rows>
<led_original rows>
<positions dim0>
<positions dim1>
<positions rows>         comma-separated floats
<positions_original rows>
<settings dim0>
<settings dim1>
<settings rows>
<strings rows>           comma-separated label strings
```

`version` tracks the map format version: versions 16–19 compile directly, older versions pass through migrations (`UpgradeValues`), and pre-0.10 maps are .NET `BinaryFormatter` binary rather than this text format. The `*_original` rows preserve the factory layout for editor diff/undo; flash compilers ignore them. Ready-made MPE maps for Thunder, Piano, Music Production, Drum Pad, and Innovator's overlays are in Sensel's [sensel-controller-scripts](https://github.com/sensel/sensel-controller-scripts) repository. Because the format is plain text, third-party tools can author maps without replicating the binary flash format; the official app converts to the flash format on write.

## The visual layout configurator

The app's editor is primarily a configurator for the blank **Innovator's Overlay** (`SenselAppInnovator`): users arrange event cells over a background image ("Import Background") on a hexagonal snapping grid (`IsInsideHex` in the export classes), then export physically producible designs ("Export 2D/3D File"):

| Export | Format | Dimensions | Purpose |
|---|---|---|---|
| `SenselAppExportPNG` | raster print template | 2834×1654 px = 240×140 mm at 300 dpi | paper/printed overlay at true scale |
| `SenselAppExportSVG` | vector template | viewBox `0 0 240 140`, units mm | laser-cut/print production |
| `SenselAppExportSTL` | ASCII STL (`solid pixel`) | 230.8 × 121.9 × 8.1 mm shell | 3D-printed overlay with raised relief at cell positions |
| `SenselAppExportPNGHeight` | grayscale heightmap | 2834×1654 px, black base | embossing relief source for the 3D pipeline |

The 240×140 mm template covers the full Morph footprint (the active sensor area is smaller). Positions in the editor are millimeter-based, consistent with the flash-format position rectangles (whole byte + fraction × 256 mm per coordinate).

## Embedded overlay artwork

`resources.assets` contains print-resolution RGBA artwork for every overlay at 2048×1196 px plus UI-resolution copies at 512×299 px: Piano, Drum Pad, QWERTY Keyboard, Art, Buchla Thunder, Gaming, Video Editing, Music Production, Innovator's, No Overlay, and the bare Morph. These match the physical overlay prints exactly and are the natural reference images for any third-party editor or visualization. They are Unity `Texture2D` assets extractable with UnityPy; as Sensel copyrighted artwork they are not redistributed in this repository.
