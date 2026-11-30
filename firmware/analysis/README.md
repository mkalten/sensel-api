# Firmware analysis ground truth

This directory is the machine-readable foundation for reverse-engineering the extracted Sensel Morph firmware. It establishes canonical facts, terminology, confidence levels, a journal format, and a reproducible recursive-descent/xref database with objdump regression checks, rizin bootstrap artifacts, and a rizin annotation export/roundtrip path.

Files:

| file | purpose |
|---|---|
| [memory-map.json](memory-map.json) | canonical address model, artifact mapping, logical flash windows, RAM/peripheral landmarks, and extraction caveats |
| [vector-tables.json](vector-tables.json) | exact primary vector-table entries for both firmware images |
| [analysis-schema.md](analysis-schema.md) | schema target and implementation notes for the function/xref database |
| [conventions.md](conventions.md) | confidence levels, naming rules, evidence format, and journal format |
| [journal.md](journal.md) | chronological record of hypotheses, corrections, and open questions |
| [regression-windows.json](regression-windows.json) | known-code windows and direct-control-flow relationships used as analyzer regressions |
| [objdiff-regression.json](objdiff-regression.json) | latest Capstone/GNU-objdump differential regression result |
| [flash-inventory.md](flash-inventory.md) | curated interpretation of direct flash write/erase paths |
| [boot-update-state-machine.md](boot-update-state-machine.md) | consolidated boot/update/DFU state machine with evidence links |
| [architecture.md](architecture.md) | system-level architecture overview (images, transports, subsystems) |
| [app-code-map.md](app-code-map.md) | region map of `application.bin` — every byte classified, decoded structures, known unknowns |
| [boot-code-map.md](boot-code-map.md) | region/vector map of `boot-factory.bin` — IRQ assignments, update engine, DFU |
| [boot-tables.md](boot-tables.md) | boot-image data tables |
| [data-tables.md](data-tables.md) | application data-bank tables — mode blobs, element/factory maps, register metadata |
| [data-usage.md](data-usage.md) | consumers/xrefs for the application data bank |
| [overlay-engine.md](overlay-engine.md) | overlay/mode engine — descriptors, hit-testing, widget grid |
| [sensor-pipeline.md](sensor-pipeline.md) | sensor ingest → contact records → frames pipeline |
| [usb-descriptors.md](usb-descriptors.md) | USB composite descriptor bank — config/string/HID report descriptors, tail table |
| [pseudocode/](../pseudocode/) | curated pseudo-C specifications of documented subsystem semantics (update flow, register protocol, transport, sensor pipeline, overlay engine, crypto/flash windows) — lives at `firmware/pseudocode/`, outside this directory |
| [../ghidra/](../ghidra/) | Ghidra 12.2 decompiled-C corpus — `app/` (843 fns, 12 zones) and `boot/` (840 fns, 12 zones), zone-organized with caller/callee headers; see `ghidra/README.md` |
| [generated/](generated/) | reproducible analyzer output: JSON/SQLite database, reports, rizin bootstrap scripts, and rizin annotation exports — **gitignored, local-only**; rebuild via the commands below |

These files are descriptive analysis metadata. They do not contain firmware images or key material. The binaries themselves and the full linear objdump listings remain untracked copyrighted artifacts.

## Reproducing the analysis

From the repository root, with `capstone`, `rizin`, and `arm-none-eabi-binutils` installed:

```sh
python3 sensel-tools/firmware-analysis/validate_phase1.py
```

The validator regenerates the uncommitted linear objdump listings, runs the differential decoder regressions, rebuilds `generated/analysis-db.json` and `generated/analysis-db.sqlite`, regenerates `generated/peripheral-access-report.md` and rizin bootstrap scripts, verifies that rizin loads both raw images without stderr, exports `generated/rizin-annotations.json`, verifies recovery of annotations saved in a rizin project database, and checks that all configured direct-control-flow regression relationships are present.

Lower-level entry points:

```sh
python3 sensel-tools/firmware-analysis/objdiff.py regress . --json-out firmware/analysis/objdiff-regression.json
python3 sensel-tools/firmware-analysis/fwanalyze.py analyze . --out-dir firmware/analysis/generated
python3 sensel-tools/firmware-analysis/gen_rizin_bootstrap.py .
python3 sensel-tools/firmware-analysis/export_rizin_annotations.py .
```

To include annotations saved in a rizin project, pass one project per image, for example `--project boot_factory=/path/to/boot.rzdb`. The exporter overlays the project with rizin's `Poo` command and records flags, comments, and rizin-discovered functions with both absolute addresses and image-local file offsets.

The generated artifacts are gitignored and exist only in local working copies — they can always be rebuilt with the commands above, so links into `generated/` assume a local analysis run. They contain offsets, instruction mnemonics, names, xrefs, and reports — not raw firmware bytes. Treat `generated/flash-access-report.md` and `generated/peripheral-access-report.md` as machine-generated candidate evidence and [flash-inventory.md](flash-inventory.md) as the curated flash interpretation. Peripheral rows are constants under partial coverage, not proven memory-mapped I/O accesses.

## Operating rules

1. Treat JSON files as the canonical machine-readable input for future tools.
2. Do not hardcode flash bases, artifact sizes, or confidence meanings in analyzers; read them from here or reference the definitions.
3. Record every material hypothesis change in [journal.md](journal.md), especially corrections.
4. Do not upgrade an inference to `confirmed` without direct byte/instruction evidence or explicit hardware validation.
5. Keep copyrighted firmware content out of this directory. Small constants already documented for analysis may be referenced by location, not duplicated when sensitive.
