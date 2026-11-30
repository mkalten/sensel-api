# extract-factory-maps

Carves the **factory contact maps compiled into the application firmware**
out of `application.bin` and writes them as `.senselmap` files.

The firmware's overlay-mode handlers reference built-in 10-byte contact
records in flash. Five modes embed their full geometry in the image —
including firmware-only DVORAK/AZERTY layouts and 9 extra Buchla records
absent from the flash presets.

## Scope

Input: `application.bin` as produced by `carve-flash` (the application
flash image, base `0x0802b000`). Addresses below are flash addresses;
the tool converts them to file offsets via `APP_BASE`.

| key | display name | map label | flash address | records |
|---|---|---|---|---|
| `art` | Art | ART | `0x080588d0` | 20 |
| `qwerty` | QWERTY Keyboard | QWERTY | `0x08058998` | 79 |
| `dvorak` | DVORAK | DVORAK | `0x08058cb0` | 79 |
| `azerty` | AZERTY | AZERTY | `0x08058fc8` | 80 |
| `buchla` | Buchla Thunder | BUCHLA | `0x080592e8` | 315 |

Record format: **10 bytes** — bytes 0–6 event values, bytes 7–9 LED
triple — the same stride used by `extract-overlays`. These offsets are
specific to the analyzed firmware (fw 0.19.216); other versions will need
the addresses re-derived.

Notes on the layouts:

- `art` and `qwerty` match the corresponding flash presets.
- `dvorak` and `azerty` exist only in firmware (no flash preset).
- `azerty` has one more key than qwerty (80 vs 79).
- `buchla` has 315 records: the 306-record flash preset plus 9 extra;
  firmware code holds a pointer to record 306.

## Usage

```sh
python3 extract-factory-maps.py <application.bin> [--outdir DIR]
```

- `<application.bin>` — carved application image
- `--outdir DIR` — output directory (default `overlays/factory/`)

## Results

Writes one `<key>.senselmap` per map and prints a line per extraction:

```
extracted: Art (20 regions, firmware 0x80588d0) -> overlays/factory/art.senselmap
extracted: QWERTY Keyboard (79 regions, firmware 0x8058998) -> overlays/factory/qwerty.senselmap
extracted: DVORAK (79 regions, firmware 0x8058cb0) -> overlays/factory/dvorak.senselmap
extracted: AZERTY (80 regions, firmware 0x8058fc8) -> overlays/factory/azerty.senselmap
extracted: Buchla Thunder (315 regions, firmware 0x80592e8) -> overlays/factory/buchla.senselmap
```

Each `.senselmap` is a `SenselMap` version-19 text file: the contact
values and LED rows (each written twice per the format), display name,
map label, and zeroed position/settings tables — factory records carry no
position or per-key settings.
