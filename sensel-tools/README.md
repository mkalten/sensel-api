# sensel-tools

Community tooling for the Sensel Morph, developed alongside the firmware
reverse-engineering documented in [`../firmware/`](../firmware/) and
[`../sensel-docs/`](../sensel-docs/). Three groups: hardware tools (C,
built with CMake against `sensel-lib`), offline Python converters, and the
firmware-analysis suite.

## Hardware tools (require a connected Morph)

| tool | what it does | safety |
|---|---|---|
| [`sensel-dump-flash`](dump-flash/) | Read-only extraction of flash regions via the chunked variable-size read protocol. Regions: `overlays` (17,408 B, default), `header`, `firmware`, `factory`, `fullflash` (whole 512 KB). Every dump is read twice and written only if both passes agree byte-for-byte. | Read-only — worst case is a hung device, fixed by power-cycle. |
| [`sensel-disable-serial-block`](disable-serial-block/) | Recreation of Sensel's standalone `SenselDisableSerialBlock` (2021, binary-only). Disables serial-block mode (register `0xd4`) so the serial API and USB-MIDI work simultaneously; the setting persists. Verifies every write by readback. | Writes one persistent config register; reversible with `--enable`. |
| [`sensel-flash-firmware`](flash-firmware/) | **Experimental** `.sensel` firmware update tool implementing the IL-verified SenselApp sequence (pre-header → `0xc8` reset → boot → 2048 B-chunked `0xc4` stream → ciphertext readback verify → committed header → reset). | **Never run on hardware.** Mode ladder: `--dry-run` (default, no device) → `--simulate` → `--probe` (read-only) → `--enter-boot`/`--commit-return` → `--flash --yes`. Prints a large warning before any device access. |
| [`sensel-probe`](sensel-probe/) | Hardware diagnostic helper for the firmware-analysis open questions: streams the `0xf2` overlay signature (bit-level transitions), fires the `0xf4` speaker-test / `0x66` speaker-trigger hook registers, and prints a device census. | Register reads + documented u8 hook writes only; nothing persists. |
| [`sensel-ble`](sensel-ble/) | BLE census/evaluation tool (Python + bleak): scan, GATT dump, characteristic read/notify/write against the Morph's BLE module (`morph-XXXX`). | Read/notify/write on documented GATT characteristics; pairing may be required. |

Build all three:

```sh
cmake -S sensel-tools -B sensel-tools/build
cmake --build sensel-tools/build
```

## Offline Python tools (no device needed)

| tool | input → output | purpose |
|---|---|---|
| [`carve-flash/carve-flash.py`](carve-flash/) | `sensel-dump-flash --region fullflash` dump → carved firmware images + data regions | Splits a 512 KB flash dump into `boot-factory.bin`, `application.bin`, `overlays.bin`, `calibration.bin`, `serial-info.bin`, plus `metadata.json` with hashes and ranges. Layout detection is automatic (vector-table scan, magic search); validated fw-0.19.216 landmarks are expectations, deviations are reported. |
| [`extract-factory-maps/extract-factory-maps.py`](extract-factory-maps/) | `application.bin` → `.senselmap` files | Carves the five factory contact maps compiled into the firmware image (Art, QWERTY, DVORAK, AZERTY, Buchla Thunder — including firmware-only DVORAK/AZERTY layouts and 9 Buchla records absent from flash presets). |
| [`extract-overlays/extract-overlays.py`](extract-overlays/) | `0xc5` overlay-region dump (17,408 B) → `.senselmap` files | Converts a flash overlay dump into one `.senselmap` per populated slot plus the raw device-settings slot. Format reference: `../sensel-docs/overlays.md`. |
| [`repack-sensel/repack-sensel.py`](repack-sensel/) | `application.bin` ⇄ `.sensel` | Pure-Python AES-256-ECB repack/decrypt. The `.sensel` format is raw ciphertext — no container, header, or checksum. Key is read from `boot-factory.bin` @ `0x1f42c`. Self-tests against a NIST vector and round-trips its own output. |
| [`repack-sensel/simulate-flash.py`](repack-sensel/) | `.sensel` file → PASS/FAIL report | In-memory model of the full update flow (header magics, `0xc4` decrypt-write, ciphertext readback, committed header, trial-boot/seal, anti-brick fallback). `--reference application.bin` adds a plaintext compare — the only check that catches a wrong-key or corrupted image, since every firmware-side check compares ciphertext-to-ciphertext. |
| [`sensel-app-il/sensel-app-il.py`](sensel-app-il/) | `Assembly-CSharp.dll` → types/methods/fields/strings, IL disassembly, call sites, RVA dumps | Offline `dnfile`+`dncil` inspector for the official SenselApp (default: installed April 2019 build, overridable via `--dll`/`SENSEL_APP_DLL`). Used for the register-inventory and update-flow findings in `../sensel-docs/app.md`. |

## firmware-analysis/ — the static-analysis suite

Python + Capstone pipeline that produced the findings in
[`../firmware/analysis/`](../firmware/analysis/). Not end-user tools; they
operate on the extracted `firmware/*.bin` images and emit the analysis
database and reports under `firmware/analysis/generated/`.

| script | role |
|---|---|
| [`fwanalyze.py`](firmware-analysis/) | Recursive-descent Cortex-M analyzer and report generator (`python3 fwanalyze.py analyze <repo_root>`). |
| [`fwflow.py`](firmware-analysis/) | Indirect control-flow recovery: `tbb`/`tbh` jump tables, `blx` via movw/movt, literals, RAM callbacks. Fails closed on ambiguity. |
| [`fwclassify.py`](firmware-analysis/) | Byte classification of analyzer gaps (code/data/`0xff` runs). |
| [`fwdis.py`](firmware-analysis/) | Interactive disassembly helper over a raw image (`dis`, `ptrscan`, `scan-bl`, `scan-movw` subcommands). |
| [`fwramscan.py`](firmware-analysis/) | RAM write-site and indirect-call scanner against the analysis DB (`--kind writes\|calls\|consts\|all`). |
| [`fwcommon.py`](firmware-analysis/) | Shared loaders, address helpers, manifest verification — library, not a tool. |
| [`gen_rizin_bootstrap.py`](firmware-analysis/) | Generates reproducible rizin bootstrap scripts from phase-0/1 metadata. |
| [`export_rizin_annotations.py`](firmware-analysis/) | Exports annotations for rizin/Poo overlay. |
| [`objdiff.py`](firmware-analysis/) | Cross-checks Capstone decoding against objdump listings. |
| [`peripheral_report.py`](firmware-analysis/) | Caveated peripheral-candidate report from the analysis DB. |
| [`validate_phase1.py`](firmware-analysis/) | End-to-end phase-1 validation harness. |

## Typical workflows

- **Back up a device**: `sensel-dump-flash --region fullflash` → `carve-flash` → `extract-overlays` / `extract-factory-maps` for the `.senselmap` files.
- **Repack a firmware image**: `repack-sensel application.bin` → `firmware-0.19.216.sensel` → `simulate-flash.py` to validate → (eventually) `sensel-flash-firmware --flash`.
- **Analyze firmware**: the `firmware-analysis/` suite against `firmware/*.bin`; results land in `firmware/analysis/`.
