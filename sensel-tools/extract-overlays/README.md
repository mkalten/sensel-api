# extract-overlays

Converts a Sensel Morph **overlay-flash binary dump** into `.senselmap`
text files — one per populated contact-map slot.

Input is the 17,408-byte dump of flash region `0xc5` produced by
`sensel-dump-flash --region overlays` (or the `overlays.bin` carved out of
a full-flash dump by `carve-flash`). Format references:
[`../../sensel-docs/overlays.md`](../../sensel-docs/overlays.md) and the
hardware-verified senseless project documentation.

## Scope

The region has a fixed slot table; each slot has a header offset, an
overlay key, a display name, a data size, a region count, and a kind:

| slot key | display name | regions | kind |
|---|---|---|---|
| `qwerty` | QWERTY Keyboard | 79 | preset |
| `piano` | Piano | 38 | preset |
| `music_production` | Music Production | 47 | preset |
| `drum_pad` | Drum Pad | 21 | preset |
| `art` | Art | 20 | preset |
| `gaming` | Gaming | 23 | preset |
| `morph` | Morph | — | **settings** |
| `video_editing` | Video Editing | 66 | preset |
| `innovators` | Innovator's | 96 | innovators |
| `no_overlay` | No Overlay | 1 | preset |
| `buchla` | Buchla Thunder | 306 | preset |

- **preset** slots store 10-byte records: bytes 0–6 event values, bytes
  7–9 LED triple. A `0x0d0d`-wrapped ASCII label after the records
  supplies the map label (falling back to the slot key).
- **innovators** uses a 20-byte record stride: the same 10-byte header,
  then 32-bit fixed-point x/y/w/h position (byte + byte/256) and a
  5-field settings row `(record[18], 0, 0, 0, record[19])`.
- **settings** (`morph`) is not a contact map: its 9 bytes after a 4-byte
  header are written raw to `morph-settings.txt`.

Empty slots (header byte `0xff`) are skipped silently.

## Usage

```sh
python3 extract-overlays.py <dump.bin> [--outdir DIR]
```

- `<dump.bin>` — must be exactly 17,408 bytes and start with magic
  `ca fe fe ed`; header must carry size 17,408 and version 1
- `--outdir DIR` — output directory (default `overlays/`)

## Results

Writes `<key>.senselmap` for every populated map slot plus
`morph-settings.txt` for the settings slot, then prints one line per
extraction:

```
extracted: QWERTY Keyboard (79 regions) -> overlays/qwerty.senselmap
extracted: Morph (device settings) -> overlays/morph-settings.txt
```

Each `.senselmap` is a `SenselMap` version-19 text file with the contact
values and LED rows written twice (the format's duplication), the display
name and map label, and the positions/settings tables — zeroed for
presets, decoded from the 20-byte records for innovators. These files are
directly loadable by Sensel's overlay tooling.

Failures (wrong size, bad magic, unsupported header) print an error and
exit 1 before writing anything.
