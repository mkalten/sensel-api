# Extracted firmware — Sensel Morph (serial SM01172411850, fw 0.19.216)

Complete flash extraction from a production Morph, read out through the
wrapping-offset primitive documented in `sensel-docs/protocol.md` — the
read protection on regions `0xc4`/`0xc7` is command-scoped only; the
memory itself is readable through window `0xc5` with negative (wrapping)
offsets. Produced by `sensel-dump-flash --region fullflash` (two-pass
bit-exact verification) and carved by `sensel-tools/carve-flash/carve-flash.py`.

## Artifacts

| file | flash range | content |
|---|---|---|
| `boot-factory.bin` | `0x08000000`–`0x0801ffff` (128KB) | boot/factory image — the device boots here; self-contained factory/fallback firmware whose register defaults report version 0.6.22 and which chain-boots the application. Own vector table at flash base |
| `application.bin` | `0x0802b000`–`0x0805c29f` (201,376 bytes — exactly the size field in the `0xc0` flash header) | the application firmware, self-identifying as `release/v0.19`, `BUILD_TIME=2019-11-25` (= the 0.19.216 release date), `BUILD_COMMIT=21a94c4c4a7333dc0ab09af53976a324f58ab568` |
| `calibration.bin` | 4KB at `cali` magic | per-device factory calibration |
| `serial-info.bin` | 4KB at `snv1` magic | device serial storage (`SM01172411850`) |
| `overlays.bin` | `0x08070000`+ (17,408 bytes) | the overlay-contact-map region — input for `sensel-tools/extract-overlays/extract-overlays.py` |
| `metadata.json` | — | hashes, ranges, vector tables, build metadata |

## Documentation

- [boot-factory.md](boot-factory.md) — boot-chain arbitration, flash-region map, update encryption, and boot-security findings
- [application.md](application.md) — application identity, USB personalities, compiled-in overlay tables, and remaining open questions
- [calibration.md](calibration.md) — factory calibration blob structure and interpretation state
- [serial-info.md](serial-info.md) — serial-number blob structure and interpretation state
- [overlays.md](overlays.md) — overlay region artifact: header, slot directory, populated slots, and extraction tooling
- [analysis/](analysis/README.md) — machine-readable ground truth: canonical memory map, vector tables, xref database/reports, schema design, conventions, and the analysis journal

Integrity: `overlays.bin` is bit-exact identical to the independent
streaming-mode extraction that the overlay tooling was originally
validated against — two independent read paths producing identical bytes.

## Caveats

- File offsets [458624, 458752) of the source dump are `ff`-filled — a
  128-byte boundary zone the read primitive cannot serve; neighbors are
  all `ff`, content loss is virtually impossible.
- Empty flash above `0x08060000` reads as `00` in some sessions and `ff`
  in others (both mean unwritten); normalized to `ff`.
- These binaries are Sensel's copyrighted firmware, extracted from the
  owner's own device for repair/interoperability research.
