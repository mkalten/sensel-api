# carve-flash

Splits a Sensel Morph **full-flash dump** (512 KB, produced by
`sensel-dump-flash --region fullflash`) into its firmware images and data
regions.

File offset 0 = flash base `0x08000000`. Layout detection is **automatic**
— vector-table scan, magic search, and the embedded flash-header size
field — so the tool works across firmware versions. The validated
fw-0.19.216 landmarks (app vector table at `0x2b000`, size 201,376 B) are
expectations, not assumptions: deviations are reported as warnings but
carving proceeds with what was actually detected.

## Scope

Input must be **exactly 524,288 bytes** (512 KiB) of raw flash dump —
anything else is rejected.

Artifacts written to the output directory:

| artifact | detection | contents |
|---|---|---|
| `boot-factory.bin` | first vector table + `cali` clamp + first all-`0xff` 4 KiB block | boot/factory firmware image (contains the AES key at file offset `0x1f42c`) |
| `application.bin` | first vector table beyond the boot image + embedded `0xcafefeed` header size field | application firmware image (input to `extract-factory-maps.py`, `repack-sensel.py`, `simulate-flash.py`) |
| `calibration.bin` | `cali` magic | 4 KiB calibration blob |
| `serial-info.bin` | `snv1` magic | 4 KiB serial-info blob |
| `overlays.bin` | table-first `0x70000` (validated), magic-search fallback beyond app end; size from blob `+4` | the overlay region — input to `extract-overlays.py`; size comes from the blob's own u32 (17408 on fw 0.19.216), position-independent |
| `meta-a.bin` / `meta-b.bin` | fixed offsets 172,032 / 174,080 | the `0xc3`/`0xc6` metadata windows — emitted **only when populated** (erased on fw 0.19.216) |
| `metadata.json` | — | SHA-256 + size + file/flash ranges for every artifact, all detected vector tables, extracted `BUILD_*` metadata from the app image, magic offsets, boot state, extraction caveats, and warnings (including populated blocks outside known artifacts) |

Detection details:

- **Vector tables**: scanned at 4-byte alignment for a valid SP
  (`0x20000000–0x20020000`), an odd reset handler in flash
  (`0x08000001–0x08080000`), and ≥4 follower pointers into flash.
- **Boot image end**: first fully-`0xff` 4 KiB block after the vector
  table, clamped at the `cali` magic page when present.
- **App size**: the flash header's own-length field (`+4` == 36) and
  size field (`+24`, accepted range 50,000–300,000). Both header magics
  are recognized — committed `0xcafefeed` and the `0x67452301` pre-write
  header left behind by an in-flight update (its `+0x18` still holds the
  file length); falls back to 201,376.
- **Boot state**: the header's copy fields (`+0x1c`/`+0x20`) are decoded
  into the boot decision — `chain-boot`, `trial-boot pending`,
  `factory fallback`, or `factory (magic not boot-valid)` — and recorded
  in `metadata.json` as `boot_state`/`header_offset`.
- **Build metadata**: `BUILD_TIME/USER/BRANCH/COMMIT/DIRTY` strings
  embedded in the app image.

## Usage

```sh
python3 carve-flash.py <dump.bin> [--outdir DIR]
```

- `<dump.bin>` — the `fullflash` output of `sensel-dump-flash`
- `--outdir DIR` — output directory (default `firmware/`)

## Results

Stdout summarizes each artifact with its size; the app line includes the
size source (`embedded-header@0x...` or `fallback`), and build info is
printed when found:

```
boot-factory.bin: 98304 bytes (flash 0x08000000-0x08018000)
application.bin: 201376 bytes (flash 0x0802b000-0x0805c29f, size source: embedded-header@0x...)
calibration.bin: 4096 bytes
serial-info.bin: 4096 bytes
overlays.bin: 17408 bytes
build: <branch> commit <sha> time <...>
```

Warnings go to stderr, e.g. an application vector table not at the
fw-0.19.216 landmark, or a missing `cali`/`snv1`/overlay magic.

`metadata.json` records input and per-artifact SHA-256 hashes, so carved
outputs can be verified and diffed across dumps. Known caveat recorded in
the metadata: file `[458624, 458752)` is `0xff`-filled (the unreadable
boundary zone) and memory above flash `+0x61000` may normalize `00`/`ff`
(both mean empty).

Typical pipeline position: `sensel-dump-flash --region fullflash` →
`carve-flash` → `extract-overlays overlays.bin`, `extract-factory-maps
application.bin`, `repack-sensel application.bin`.
