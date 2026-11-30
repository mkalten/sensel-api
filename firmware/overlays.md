# `overlays.bin`

Artifact: `overlays.bin`, 17,408 bytes carved from the full-flash dump at file range `0x70000`–`0x743ff`, corresponding to flash `0x08070000`–`0x080743ff` on a production Morph running application firmware 0.19.216. SHA-256: `9ce8b38d552f30d98fbc58229842583d7b19518d21d6bef8d3748b3726db8d6e`. This artifact is the complete logical content of the overlay window: its length comes from the region's own header length field, and the same content was independently re-dumped from hardware by `sensel-dump-flash --region overlays` with bit-exact two-pass verification (fnv1a64 `5012b695fa7eb7ed`). The ground-truth backup copy also lives in `../overlays/overlays.bin`.

## Region context

| property | value |
|---|---|
| logical window | `0xc5` |
| SenselApp register name | `FLASH_OVERLAYS` |
| window flash base | `0x08070000` |
| window static write-bounds size | `0x15000` nominal — see caveat below |
| format length field | `0x4400` = 17,408 — the artifact covers exactly this |
| dynamic read length | `[0x08070004]` when `[0x08070000]` is not erased |

The static size `0x15000` is a nominal write-bounds value: `0x08070000 + 0x15000` extends past the end of the 512KB flash array (`0x08080000`), and the actual overlay format occupies only the first `0x4400` bytes. The overshoot is nominal only: the MCU has exactly 512KB flash ending at `0x08080000`, so the top `0x5000` of the declared window is unmapped (reads return bus garbage, writes no-op); the region self-limits because both host tools and the format length use 17,408 bytes.

This is the one flash region where host writes are routine and verified survivable: it is how the SenselApp uploads overlay maps. The write path, slot merge semantics, and `.senselmap` interchange format are documented in [../sensel-docs/overlays.md](../sensel-docs/overlays.md); this document covers the artifact itself.

## Region header (96 bytes)

```
offset 0x00:  ca fe fe ed          validation magic bytes
offset 0x04:  00 44 00 00          le32 = 0x4400 = 17408 — total region length
offset 0x08:  01 00 00 00          le32 = 1 — region format version
offset 0x0c:  slot directory, eleven 4-byte entries at fixed offsets, 0xff when empty
```

Note the magic byte order: the bytes are `ca fe fe ed` as stored, i.e. the big-endian byte sequence of the `0xcafefeed` validation magic used elsewhere in little-endian word form. The firmware compares the first word as a little-endian u32 against `0xedfefeca` (stored bytes `ca fe fe ed`).

Directory entries are **raw little-endian flash pointers** — firmware parser `0x08038d28` loads the entry and dereferences it directly as an address (checks only `!= -1` and first-word version `> 0x10`); there is no presence/offset byte decoding and **no bounds check**, so any u32 value is a valid (if dangerous) pointer. e.g. bytes `00 1c 07 08` at header offset 36 = `0x08071c00`.

## Slot directory as populated on this device

Only three of eleven slots are populated; every other directory entry is `0xffffffff`:

| header offset | slot | data flash address | data file offset | data size | state on this device |
|---:|---|---:|---:|---:|---|
| 12 | QWERTY Keyboard | — | — | 1024 | empty |
| 16 | Piano | — | — | 1024 | empty |
| 20 | Music Production | — | — | 1024 | empty |
| 24 | Drum Pad | — | — | 1024 | empty |
| 28 | Art | — | — | 1024 | empty |
| 32 | Gaming | — | — | 1024 | empty |
| 36 | **Morph (device settings)** | `0x08071c00` | `0x1c00` | 1024 | **populated — 9 setting bytes** |
| 40 | Video Editing | — | — | 1024 | empty |
| 44 | **Innovator's** | `0x08072c00` | `0x2c00` | 2048 | **populated — zeroed (initialized, never customized)** |
| 48 | **No Overlay** | `0x08072800` | `0x2800` | 1024 | **populated — factory "Trackpad" map** |
| 52 | Buchla Thunder | — | — | 4096 | empty |

The data offsets are fixed by the format: presets tile 1KB each within the region, Innovator's gets 2KB and Buchla Thunder 4KB, and the allocations tile exactly to the region end (17,408). Bytes `0x100`–`0x3ff` and `0x2400`–`0x27ff` are unused gaps — unallocated; no firmware path addresses them, though a crafted directory pointer could reach them since entries are unchecked. The preset slots are empty because factory overlay geometry is compiled into the application firmware, not stored in flash — flash slots exist for user customization and runtime state only (see [application.md](application.md#factory-overlay-presets)). The embedded maps sit at flash `0x080588d0`–`0x08059f36` (ART/QWERTY/DVORAK/AZERTY/Buchla, 10-byte records) and `sensel-tools/extract-factory-maps` carves them to `.senselmap` directly from `application.bin`.

## Slot data format

Each populated slot begins with a little-endian u32 **19** (`0x13`) — the map format version, tracking firmware 0.19 — followed by the content:

- **Device settings** (slot 36): 9 raw bytes at data offset +4, here `1,0,0,15,1,1,1,32,0`. Not a contact map. Firmware-side byte mapping resolved (journal `device-settings-consumers`): bytes land at `0x200002f8` via `0x08038bdc`; `[2],[3]`→XY-range pair `0x20000278/9`, `[4]`→`0x20000231`, `[5]`→`0x20000254`+aftertouch reset, `[6]` hi-nibble→`0x2000140a`, `[7]` bitfield→curve index `0x200013dc`+flag `0x20000232`, `[8]`→GPIOB pin13 at boot; `[0],[1]` unread by firmware.
- **Preset maps** (stride 10): fixed 10-byte cell records — 7 event-value bytes + 3 LED bytes (the third LED byte is the touch threshold) — with region positions **absent** because the printed overlay defines the geometry. After the records, the map label is stored as `0x0d 0x0d` + ASCII + `0x0d 0d`. The No-Overlay slot decodes to a single touchpad cell labeled `Trackpad` — the map the device uses with no overlay attached.
- **Innovator's** (stride 20): 7 event bytes + 3 LED bytes + 8 position bytes (4 coordinates × 2 bytes as 8.8 fixed-point mm) + 2 settings bytes per cell, 96 regions. On this device the slot is fully written but zeroed: initialized at some point (e.g. by opening the editor) without any customization.

## Write sequence (host side)

In the SenselApp, hardware-verified by the senseless project: read/merge the 96-byte header, write map data at the slot's offset, write the header **last** (so an interrupted upload leaves an invalid magic rather than a half-written valid image), then reset through `0xc8` — a plain system reset, not a commit, because the variable-write path programs flash immediately. `ClearMaps` erases by writing 512 × `0xff` at offset 0. Details in [../sensel-docs/overlays.md](../sensel-docs/overlays.md).

## Extraction and re-flashing tooling

- `sensel-tools/dump-flash` — read-only, two-pass verified region dump;
- `sensel-tools/extract-overlays/extract-overlays.py` — converts this artifact into `.senselmap` interchange files importable by the official SenselApp (outputs in `../overlays/`);
- the senseless project implements backup/flash/restore/clear against the same format.

