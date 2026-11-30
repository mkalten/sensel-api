# sensel-flash-firmware

**Experimental** `.sensel` firmware-update tool for the Sensel Morph.
Implements the update sequence verified against the official SenselApp's
IL (see [`../../firmware/analysis/journal.md`](../../firmware/analysis/journal.md)
and [`../../sensel-docs/firmware.md`](../../sensel-docs/firmware.md)).

> **DANGER:** this tool writes the device's flash. Flash writes can brick
> the device; the only mitigations are the device's own
> trial-boot/factory-fallback mechanism and the mode ladder below. The
> default mode touches no device at all.

## Hardware verification status

Verified on hardware (Morph `SM01172411850`, fw 0.19.216):

- `--probe` — serial open, version regs (`0.19.216, protocol 1,
  release 1`), app-context classification, and the `0xc0` header read
  all work; `decode_header` reproduced the known production header
  state (`CHAIN-BOOT — image confirmed valid`) exactly. The header is
  read via the autonomous chunk stream (`81 c0 00`), which works in
  both firmware contexts — re-verified after the boot read-path fix.
- `--probe --ble` — the `0xb0`/`0xb1`/`0xb9` module census reads
  complete successfully; the dormant BLE module returns `0.0` /
  `00 00 00 00` (zeros = "module not answering", not a real version).
- `--enter-boot` → `--exit-boot` round-trip — the app-context `0xc0`
  header write, the boot-context `0xc0` restore write, both `0xc8`
  resets, re-enumeration (~1–1.5 s each way), and boot-context version
  reads (`0.6.22`) all work. The verbatim header restore returned the
  device to `0.19.216` / `CHAIN-BOOT` — byte-identical pre-update
  state, zero image bytes touched.

**Not yet hardware-verified:** the committed-header write semantics of
`--commit-return` (template header → trial-boot → app seal of copy2),
the `0xc4` AES stream and its readback, `--flash` end-to-end, and
`--enter-dfu` (`0xed` write never executed). Per project decision,
hardware testing proceeds one ladder rung at a time with explicit
re-approval; `--enter-dfu` and `--flash` remain gated.

### Boot-context read path (analysis-corrected)

Boot firmware implements **only** the autonomous chunk stream
(`81 <reg> 00`) for window registers `0xc0`–`0xc7`; the 11-byte
random-access form (`81 <reg> 08 <size> <offset>`) is app-context only
(boot read dispatch `0x080141ac` branches solely on param-count `0`).
All header reads and the `0xc4` ciphertext readback therefore use
`_senselReadRegVSStream`, which also handles boot's quirks: ≤128-byte
chunks, lenword bit15 never set, a mandatory `0x01` flow byte after
every chunk (the device blocks without it), and the dynamic length
`0xc4` → `[0x08029018]` gated on `[0x08029000] != 0xffffffff` — which
passes for the `0x67452301` pre-write header, so the readback returns
exactly the streamed file length.

## The update sequence

1. **App context**: write a 36-byte `0xc0` pre-write header
   (magic `0x67452301`, size = file length) via one extended-write
   (`WriteRegisterVS`) transaction at offset 0.
2. Write `0xc8 {1}` → device resets. The invalid magic makes boot fall
   back to factory/boot firmware; the host waits for re-enumeration and
   reopens.
3. Stream the `.sensel` file through `0xc4` (`FLASH_APP`) in 2048-byte
   chunks at page-aligned offsets. Each chunk is one extended-write
   transaction: a 13-byte header (`01 <reg> 00 08 <len_le32>
   <offset_le32> <chk8>`), then ≤4 sub-packets of `{u16 len, payload,
   u8 sum}` — the firmware accepts at most 4 continuation frames, hence
   the 2048-byte cap.
4. Read back `file.Length` bytes of `0xc4` (the ciphertext view in boot
   context) in 512-byte chunks and byte-compare against the `.sensel`
   file; abort on mismatch **without committing**.
5. Write the `0xc0` committed header (magic `0xcafefeed`), then `0xc8`
   reset. The device trial-boots the app (copy1), and a successfully
   booted app seals copy2.
6. Host reopens, reads the version registers, and optionally compares
   the app image plaintext (read via wrapping window `0xc5` — `0xc4` is read-protected in app context) against `--reference application.bin`
   (sampled offsets by default, full with `--verify-full`).

A `.sensel` file is raw AES-256-ECB ciphertext of the application image —
this tool never needs the key (see `../repack-sensel/`). Validation is
only: non-empty and length % 16 == 0 (boot rejects other lengths with
`0xc1d`).

**Failure model:** aborting before step 5 leaves the pre-write header in
place → next reset falls back to factory firmware (recoverable via
`--commit-return` or a re-run of `--flash`). The trial-boot/seal
mechanism protects against a bad image: an app that fails before sealing
copy2 falls back to factory on the next boot.

## Build

```sh
cmake -S sensel-tools -B sensel-tools/build
cmake --build sensel-tools/build
```

Links the library sources directly (like `sensel-dump-flash`) because the
register/serial primitives used are library-internal.

## Usage

```sh
sensel-flash-firmware --file x.sensel [--reference application.bin]
                      [--port /dev/...] [--dry-run] [--simulate]
sensel-flash-firmware --selftest
sensel-flash-firmware --probe [--ble] [--port ...]
sensel-flash-firmware --enter-boot [--file x.sensel] [--port ...]
sensel-flash-firmware --commit-return --file x.sensel [--port ...]
sensel-flash-firmware --exit-boot [--port ...]
sensel-flash-firmware --enter-dfu [--port ...]
sensel-flash-firmware --flash --file x.sensel --yes [--verify-full]
```

Exactly one mode per invocation (no mode = `--dry-run`). Options:

- `--file PATH` — `.sensel` image (required except for `--selftest`,
  `--probe`, bare `--enter-boot`, and `--enter-dfu`); must be non-empty,
  a multiple of 16, and ≤ 282,624 bytes (the `0xc4` app window)
- `--reference PATH` — plaintext `application.bin` for the post-flash
  plaintext compare
- `--port DEV` — specific serial port
- `--dry-run` — validate the file and print the planned sequence; **no
  device access**
- `--simulate` — run `../repack-sensel/simulate-flash.py` on the file
  in memory (override script with `SENSEL_SIMULATE_FLASH`), then print
  the dry-run plan
- `--selftest` — verify the VS-header/packet framing builders offline
- `--probe` — read-only: firmware version regs, decoded `0xc0` header
  (magic/size/copy1/copy2 + interpreted boot decision), and context
  (`boot/factory` vs `application`, derived from the IL version gate:
  major>0 or major==0&&minor>6 → application)
- `--probe --ble` — additionally reads the BLE module census registers
  `0xb0`/`0xb1` (module version) and `0xb9` (4-byte advertising serial)
  over USART2; each read can take several seconds
- `--enter-boot` — write the pre-write header and reset into
  factory/boot firmware; the device will **not** return to the
  application until `--commit-return`, `--exit-boot`, or `--flash` runs.
  Before writing, the current `0xc0` header (the 36-byte span the
  pre-write header overwrites: magic, app size, copy1/copy2 seals) is
  saved to `firmware/sensel-header-backup.bin` (relative to the working
  directory — run from the repo root; falls back to
  `./sensel-header-backup.bin` if `firmware/` can't be created) —
  `--flash` takes the same backup
- `--commit-return` — write the committed header and reset, chain-booting
  whatever application image is already in flash (requires `--file`)
- `--exit-boot` — restore the saved `0xc0` header **verbatim** and
  reset, returning the device to exactly its pre-update boot state.
  No `--file` needed, no image bytes touched — the cleanest way out of
  boot mode. Requires the backup file written by `--enter-boot`/`--flash`;
  without it, use `--commit-return`
- `--enter-dfu` — write register `0xed` and reset into the **STM32 ROM
  system-memory bootloader** (proven in both firmware images): the
  device re-enumerates as an ST DFU peripheral, not as a Morph.
  Power-cycle to return to normal operation. This is the hardware
  recovery path if the Morph personality is ever lost.
- `--flash` — the full update; requires `--yes` as an explicit confirm
- `--verify-full` — with `--flash`: compare the entire app image plaintext (via `0xc5`)
  against `--reference` instead of sampled offsets

## Safety ladder

Progression is deliberately gated:

```
--dry-run (default) → --simulate → --probe → --enter-boot / --exit-boot / --commit-return → --flash --yes
```

Verification progress on `SM01172411850`: `--probe`, `--enter-boot`,
and `--exit-boot` are hardware-verified (full round-trip app → boot →
app with verbatim header restore). `--commit-return` and `--flash`
remain unverified.

`--enter-dfu` sits outside the ladder: it is a recovery path into the
STM32 ROM bootloader (register `0xed`, proven in both firmware images),
not a step toward flashing. The device leaves Morph personality until
power-cycled.

Modes not yet hardware-verified (`--commit-return`, `--flash`,
`--enter-dfu`) print a large `WARNING` banner to stderr before any
device access; hardware-verified modes (`--probe`, `--enter-boot`,
`--exit-boot`) print only a one-line mode description.

**The anti-brick boundary.** The trial-boot mechanism protects against
any failure *before* the app seals copy2 — a bad image falls back to
factory firmware and stays recoverable over serial. It does **not**
protect against a bad image that seals copy2 and *then* hangs: the boot
decision has no attempt counter, and neither firmware image enables the
independent watchdog (no `0x40003000` references in either disassembly),
so the device would chain-boot into the broken app on every reset with
no serial interface ever coming up. Recovery in that scenario requires
hardware access (BOOT0 → STM32 ROM DFU). The tool's app-image sanity
check and ciphertext readback make this unlikely — it requires a
decrypting-to-valid-looking but functionally broken image — but it is
the honest worst case of `--flash`.

## Results

- `--selftest` prints the built header/packet bytes and `selftest PASS`.
- `--dry-run` prints file stats (bytes, AES blocks) and the six-step
  planned sequence.
- `--simulate` prints the simulator's PASS/FAIL checks — file window
  fit, the full header state machine (pre-write → trial-boot → seal →
  chain-boot), the `+0x24` vestigial-seal detail, anti-brick fallback,
  a corrupted-ciphertext demonstration (transport verify is blind;
  trial-boot catches it), and the `0xed` ROM-DFU sentinel path — then
  `SIMULATION PASSED`.
- `--probe` prints firmware version, context (`boot/factory` vs
  `application`, derived from the IL version gate: major>0 or
  major==0&&minor>6 → application), and a decoded `0xc0` header:
  magic, own-length, app size, validation copy 1/2, and the interpreted
  boot decision (factory / trial-boot pending / chain-boot).
- `--flash` prints per-stage progress: version reads, chunk counts during
  streaming, the readback result (`N bytes identical`), the post-commit
  version, post-verify spot checks, and finally `FLASH COMPLETE`.

All register writes retry up to 3 times with input flushes; a stalled
`0xc4` write reports `stalled at N/M bytes`.
