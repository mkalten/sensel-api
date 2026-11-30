# firmware-analysis

Python + Capstone static-analysis suite that produced the findings
documented in [`../../firmware/analysis/`](../../firmware/analysis/).
These are **not end-user tools** — they operate on the extracted
`firmware/*.bin` images (`boot-factory.bin` @ `0x08000000`,
`application.bin` @ `0x0802b000`) and emit the analysis database and
reports under `firmware/analysis/generated/`.

All scripts take the repo root (or paths relative to it) and require
`capstone` (`pip install capstone`); `fwcommon.FirmwareContext.load`
verifies each image against `firmware/analysis/memory-map.json` by
SHA-256 and size before analysis.

## Pipeline

```
fwanalyze.py analyze          → analysis-db.{json,sqlite}, rizin-symbols.json,
                                coverage/flash-access/unresolved reports
        │
        ├─ fwdis.py            → ad-hoc disassembly / pointer scans
        ├─ fwramscan.py        → RAM write/call-site reports
        ├─ peripheral_report.py→ peripheral-access-report.md
        ├─ gen_rizin_bootstrap.py → boot-factory.rz / application.rz
        │     (rizin -N -n -a arm -b 16 -e asm.cpu=cortexm ...)
        ├─ export_rizin_annotations.py → rizin-annotations.json
        └─ objdiff.py          → Capstone-vs-objdump regression checks

fwclassify.py / fwflow.py / fwcommon.py are libraries imported by the
tools above, not standalone commands. validate_phase1.py runs the whole
phase-1 chain end-to-end as a harness.
```

## Tools

### `fwanalyze.py` — recursive-descent analyzer

```sh
python3 fwanalyze.py analyze <repo_root> [--out-dir DIR]
```

(Only subcommand: `analyze`.) Recursive-descent Cortex-M (Thumb-2) analysis seeded from
the vector tables plus `EXPLICIT_SEEDS` entry points, with indirect
control-flow recovery delegated to `fwflow`. Writes to
`firmware/analysis/generated/` (or `--out-dir`):

- `analysis-db.json` / `analysis-db.sqlite` — functions, instructions,
  xrefs, byte classifications, peripheral/flash access rows, unresolved
  items, regression relationships
- `rizin-symbols.json` — flags for the rizin export
- `coverage-report.md`, `flash-access-report.md`, `unresolved-report.md`

Stdout prints per-image stats (functions, decoded instructions, code %,
xrefs, unresolved) and regression-relationship found/missing counts.

### `fwflow.py` — indirect control-flow recovery (library)

Reconstructs edges a plain recursive disassembler cannot see:
`tbb`/`tbh` jump tables and `blx rX` built from `movw`/`movt`,
pc-relative literals, register copies, or RAM loads. **Fails closed** —
ambiguous cases return `None`/invalid rather than guess, because a wrong
edge is worse than a missing one in a reversing database.

### `fwclassify.py` — gap byte classification (library)

Subdivides each analyzer "unclassified" gap into tiling runs:
`table`, `literal`, `pointer`, `string`, `empty` (`0xff`/`0x00` runs),
`padding`, and `unresolved` — each with a confidence (`strong` /
`inferred` / `unknown`). `summarize()` totals bytes per class.

### `fwdis.py` — interactive disassembly helper

```sh
python3 fwdis.py <image> --base 0x0802b000 <subcommand>
```

Subcommands:

| subcommand | args | output |
|---|---|---|
| `dis` | `--start OFF` `(--end OFF \| --count N)` | linear Thumb-2 disassembly with PC-relative literal and branch-target annotations (file offsets + resolved values) |
| `ptrscan` | `target [--before N] [--after N]` | every aligned word equal to target±delta |
| `scan-bl` | `[--lo OFF] [--hi OFF]` | heuristic direct `bl`/`blx` target census with caller lists |
| `scan-movw` | `[--lo OFF] [--hi OFF]` | `movw`/`movt` address-pair constructions with resolved values and in-image notes |

Offsets and addresses are interchangeable (base-relative); odd Thumb
addresses are normalized with a warning.

### `fwramscan.py` — RAM access scanner

```sh
python3 fwramscan.py <image.bin> --base 0x08000000 \
    [--db analysis-db.sqlite] [--image-id application] \
    [--kind writes|calls|consts|all]
```

Forward pass over every function in the analysis DB with simple constant
propagation (movw/movt pairs, mov, add #imm, PC-relative literals).
Records `str`-family writes to constant RAM addresses (with constant
stored values → static callback-registration detection), `blx` register
call sites with their defining loads and resolved table addresses, and
established RAM constants.

### `fwcommon.py` — shared library

`FirmwareContext.load(repo_root)` reads `firmware/analysis/
memory-map.json` + `vector-tables.json`, loads `boot_factory` and
`application` images, and **verifies SHA-256 and size** for each.
`FirmwareImage` provides offset↔address conversion and checked `u32`
reads; `atomic_write_text`, `hex32`, `parse_hex` are shared helpers.
Not a runnable tool.

### `gen_rizin_bootstrap.py` — rizin bootstrap generator

```sh
python3 gen_rizin_bootstrap.py <repo_root> [--analysis-db PATH] [--out-dir DIR]
```

Generates reproducible `boot-factory.rz` / `application.rz` bootstrap
scripts from phase-0/1 metadata (vector table flag, explicit seeds,
analysis-derived symbols). Header documents the intended invocation:
`rizin -N -n -a arm -b 16 -e asm.cpu=cortexm -m <base> -i <stem>.rz
firmware/<stem>.bin`.

### `export_rizin_annotations.py` — rizin annotation export

```sh
python3 export_rizin_annotations.py <repo_root> [--script-dir DIR]
    [--no-bootstrap] [--project IMAGE_ID=PATH ...] [--out FILE]
```

Runs rizin non-interactively (`flj`/`CClj`/`aflj`) per image — with the
generated bootstrap preloaded and optional `Poo` project overlays — and
writes `rizin-annotations.json` (schema 0.1.0): flags, comments, and
analyzed functions with both virtual addresses and file offsets.
Requires `rizin` on PATH.

### `objdiff.py` — Capstone↔objdump cross-check

```sh
python3 objdiff.py parse <listing> [--json-out F]
python3 objdiff.py compare <image> <listing> --base 0x... --start 0x... --end 0x... [--json-out F]
python3 objdiff.py regress <repo_root> [--json-out F]
```

`parse` turns an objdump listing into structured JSON; `compare`
decodes the same window with Capstone and reports mnemonic/operand/raw
mismatches; `regress` runs the windows configured in
`firmware/analysis/objdiff-regression.json`. Guards against Capstone
decoding bugs before trusting the analysis DB.

### `peripheral_report.py` — peripheral candidate report

```sh
python3 peripheral_report.py <repo_root> [--db DB] [--out FILE]
```

Reads `analysis-db.sqlite` and emits
`firmware/analysis/generated/peripheral-access-report.md`: every
access into the `0x40000000–0x5fffffff` MMIO space, bucketed by STM32
peripheral slot (TIMn, USARTn, SPIn, GPIOx, ADC1, CRYP, FLASH_INTERFACE,
… — see `SLOTS` in the source), classified as `exact_base`, `in_slot`,
`unaligned_in_slot`, `bitband_or_literal_candidate`,
`float_or_literal_candidate`, or `outside_known_slot`. **Caveated**:
address-shaped literals can be floats or jump-table data, so the report
is a candidate list, not a proven register map.

### `validate_phase1.py` — validation harness

```sh
python3 validate_phase1.py
```

End-to-end phase-1 check: runs the analysis/export chain in a temp
layout and asserts the generated artifacts exist, parse, carry schema
version `0.1.0`, include non-empty flags/comments/functions tables, and
that rizin-reported functions map back into image file offsets. Prints
`error:` diagnostics and exits non-zero on any failure.

## Results / outputs

Everything lands under `firmware/analysis/generated/` (override with
`--out-dir`/`--out`):

| file | producer |
|---|---|
| `analysis-db.json`, `analysis-db.sqlite` | `fwanalyze.py` |
| `rizin-symbols.json` | `fwanalyze.py` |
| `coverage-report.md` | `fwanalyze.py` |
| `flash-access-report.md` | `fwanalyze.py` |
| `unresolved-report.md` | `fwanalyze.py` |
| `boot-factory.rz`, `application.rz` | `gen_rizin_bootstrap.py` |
| `rizin-annotations.json` | `export_rizin_annotations.py` |
| `peripheral-access-report.md` | `peripheral_report.py` |
| objdiff JSON | `objdiff.py --json-out` |

Human-readable findings derived from these outputs live in
`../../firmware/analysis/*.md` and `../../firmware/*.md`.
