# Binary patching of the Morph firmware — feasibility and strategy

Structured assessment of patching the extracted Sensel Morph firmware
(boot/factory `0x08000000`–`0x0801ffff`, application `0x0802b000`–`0x0805c29f`,
fw 0.19.216) directly in flash, based on the analysis documented in
[`FIRMWARE.md`](FIRMWARE.md), [`firmware/analysis/`](firmware/analysis/),
[`sensel-docs/protocol.md`](sensel-docs/protocol.md), and
[`sensel-docs/registers.md`](sensel-docs/registers.md).

> **WARNING — SPECULATIVE AND UNTESTED.** This document describes *what
> is possible and how*, based on static analysis; **no patch described
> here has been built, flashed, or run on hardware.** Every patch spec,
> address, and byte-level claim is a hypothesis pending the write-path
> verification in §7. This is not authorization to flash anything — all
> hardware writes remain governed by the safety ladder in
> [`sensel-tools/flash-firmware/README.md`](sensel-tools/flash-firmware/README.md).

---

## 1. Inventory — what we already have

### 1.1 Read side (hardware-verified, complete)

- **Full 512 KB flash extraction**, bit-exact, two-pass verified
  (`sensel-dump-flash --region fullflash` + `carve-flash`), re-verified
  end-to-end on hardware.
- **Arbitrary absolute-address read** through window `0xc5` with wrapping
  (unchecked) offsets — the read protection on `0xc4`/`0xc7` is
  command-scoped only; the memory itself is readable through the device's
  own firmware. This is how the entire flash was extracted, including the
  read-protected application image.
- **Targeted region reads** (`header`, `cali`, `serial`, `meta-a`,
  `meta-b`, `overlays`) in both application and boot/factory contexts.
- **Chunked autonomous read protocol** decoded and implemented
  (`_senselReadRegVSStream`-style flow in `sensel-lib`), including boot
  context's ≤128-byte chunks, `0x01` flow bytes, and dynamic `0xc4`
  length gating.

### 1.2 Static analysis (complete enough to aim any patch)

- Both images fully disassembled (`*.objdump.asm`), ~78%/76% code
  classified (app 843 / boot 840 Ghidra functions), canonical memory map,
  vector tables, and a SQLite xref database under
  `firmware/analysis/`.
- Every dispatch table, register-file layout, flash window, and write-path
  weakness is decoded at instruction level — patch targets are known
  addresses, not guesses.
- Curated pseudo-C specs in `firmware/pseudocode/` for all major subsystems.

### 1.3 Write-path knowledge (decoded, partially verified)

- **Variable-size write protocol** fully decoded: command head
  `01 <reg> 00 <N>`, `N`=4/8 parameter bytes (length, optional offset),
  `chk8` over parameter bytes only, chunk frames `{u16 len|bit15,
  payload, tail8}`, `07 <reg>` ACK per chunk, ≤4 continuation frames per
  transaction (hence the 2048-byte chunk cap), ≤512-byte observed host
  convention.
- **Region translation** (app writer `0x08038abc` / boot `0x080187c4`):
  `0xc0`→`0x08029000`, `0xc1`→`0x08020000`, `0xc2`→`0x08028000`,
  `0xc3`→`0x0802a000`, `0xc4`→`0x0802b000` (AES in boot context only),
  `0xc5`→`0x08070000`, `0xc6`→`0x0802a800`; `0xc7`→`0x08000000` but
  size 0 = disabled; `0xca` = unbounded raw page-0 writer (dangerous).
- **Missing firmware-side guards, proven**: no `offset+length` check, no
  per-chunk page-crossing guard, ACK-before-checksum ordering, swallowed
  crypto errors in boot, advisory (unenforced) checksums. Host-side guards
  in `protocol.md` are therefore mandatory.
- **Update state machine proven end-to-end**: pre-header `0x67452301` →
  boot context → AES `0xc4` stream → committed header `0xcafefeed` →
  `0xc8` reset → trial-boot (copy1) → app seal (copy2) → permanent
  chain-boot. Anti-brick but no anti-rollback, no signature, no watchdog.
- **Boot decision + header-write mechanics decompile-verified**: boot
  `fn_012ddc` chain-boots iff magic/copy1/copy2@`+0x20` are all
  `0xcafefeed` (no length/digest/MAC check); both `0xc0` writers do a
  2 KB erase + full-page read-modify-write, so the 36-byte header span
  covers every decision word and preserves `+0x24` and the page tail.
  The `--enter-boot`/`--exit-boot` round-trip is hardware-verified on
  `SM01172411850`: verbatim restore returned `0.19.216`/`CHAIN-BOOT`
  with zero image bytes touched.

### 1.4 Tooling (built)

| tool | status |
|---|---|
| `sensel-lib` `_senselWriteRegVS` + read primitives | built, used by official-flow tooling |
| `sensel-tools/repack-sensel/repack-sensel.py` | AES-256-ECB app image → `.sensel`; key auto-extracted from `boot-factory.bin`; NIST self-test + round-trip verify every run; app-image sanity check (MSP in SRAM, reset handler in app window, Thumb bit) |
| `sensel-tools/repack-sensel/simulate-flash.py` | full offline model of the update flow + anti-brick + DFU sentinel |
| `sensel-tools/flash-firmware/` (`sensel-flash-firmware`) | implements the official six-stage sequence; `--probe` and the `--enter-boot`/`--exit-boot` round-trip hardware-verified on `SM01172411850` (header write, `0xc8` reset, re-enumeration, verbatim restore → `CHAIN-BOOT`); `--commit-return`/`0xc4` stream/`--flash` still pending; safety ladder `--dry-run → --simulate → --probe → --enter-boot/--commit-return → --flash --yes`; `--enter-dfu` recovery path |
| `sensel-tools/firmware-analysis/` | Capstone disassembly/xref/classification suite, objdump differential regression, `match_compile.py`/`match_libs.py` library identification |
| `sensel-tools/carve-flash`, `extract-overlays`, `extract-factory-maps` | artifact carving/extraction, all verified |

### 1.5 Toolchain (identified, partially exercised)

- MCU: STM32F303xE-class, Cortex-M4F, Thumb-2, 512 KB flash, 64 KB SRAM,
  single-precision VFPv4 only (all `double` math is ARM fplib soft-float).
- Era-correct compiler pinned in `match_compile.py`: **GCC 8.3.1
  arm-none-eabi** (xpack distribution, invoked as
  `/tmp/arm-gcc/xpack-arm-none-eabi-gcc-8.3.1-1.4/bin/arm-none-eabi-gcc`
  — install separately, not committed), `-mcpu=cortex-m4 -mthumb
  -mfloat-abi=softfp -mfpu=fpv4-sp-d16 -O2/-Os -ffreestanding
  -DSTM32F303xE`. `softfp` is the current matching flag (compute in VFP,
  float args in core registers); `-mfloat-abi=hard` was the earlier
  hypothesis. For extension code, verify the ABI at any float-arg call
  boundary — safest is to pass only integer/pointer arguments across
  the patch boundary.
- `firmware/vendor/` contains `stm32f30x-spl` (CMSIS + StdPeriph),
  `newlib`/`newlib-cygwin`, `mcu_base.zip`, and `inav` (which carries its
  own STM32F3 StdPeriph driver copy) — reference sources for matching and
  for writing extension code against known peripherals.
- Newlib-nano stdio confirmed (`dtoa`, printf fragments, dlmalloc-style
  heap).

---

## 2. Gaps — what is missing

1. **The write path is partially hardware-verified.** `--probe`,
   `--enter-boot`, and `--exit-boot` are proven on `SM01172411850`
   (header write + `0xc8` reset + re-enumeration + verbatim restore →
   `CHAIN-BOOT`). Still unverified: `--commit-return` (committed-header
   semantics → trial-boot → copy2 seal), the `0xc4` AES stream +
   readback, and `--flash` end-to-end. *One staged `--flash` run of the
   unmodified image closes it.*
2. **No patch-authoring pipeline.** Nothing today applies byte edits to
   `application.bin`, links extension code at fixed addresses, fixes the
   header size field, and emits a verified `.sensel`. `repack-sensel`
   handles encryption; the patch/build step is a small missing tool.
3. **Code-cave map — CONFIRMED against `fullflash.bin`.** The `0xc4`
   window spans `0x0802b000`–`0x08070000` (0x45000 B); the last
   non-blank byte is `0x0805c29f` (file off `0x5c29f`) and everything
   from `0x0805c2a0` to `0x08070000` is `0xff`. Usable cave:
   **`0x0805c2a0`–`0x0806fff0` ≈ 81,232 B (~79 KiB)** — keep the last
   256 B (`0x0806fff0`–`0x08070000`, the known-unreadable zone that
   reads back `0xff`) out of bounds. Cave start `0x08060000` from §4.4
   is comfortably inside.
4. **Boot-image patching has no clean in-band path.** `0xc7` is disabled
   (size 0) in both images. Options are the dangerous `0xca` raw page-0
   writer or ROM DFU via `0xed` — and no STM32 ROM-bootloader host tool
   exists yet (only the `--enter-dfu` entry).
5. **RDP level — CONFIRMED level 1** on `SM01172411850` (fw 0.19.216):
   `sensel-probe rd c9 1` returned `0x01` (`rdp_state_read` =
   `FLASH_OBR & 6 != 0`). Readout protection is enabled; level 2 was
   never written by firmware and is indistinguishable via this bool
   anyway. Implication for the `0xed` ROM-DFU path: the STM32F3 ROM
   bootloader still accepts flash write/erase at level 1 but memory
   *readback* is blocked — DFU-based verification would be blind, so
   the in-band `0xc5` plaintext readback remains the only byte-exact
   check. Does not affect the normal `0xc4` update path at all (the
   device programs its own flash).
6. **No hardware test device guaranteed in CI** — patching is inherently
   a hardware-coupled activity; the `hw_*` ctest suite is the
   post-flash functional check.

---

## 3. Patching strategies

Three tiers for the application image, plus separate boot-image options.

### Tier 1 — Data-only patches (lowest risk)

Patch constants, tables, and strings in place; nothing moves, so there
are no relocation or literal-pool concerns.

Targets:

- **Register dispatch table** `0x08057738` (app; 256 × u32): bits 0–3 =
  nibble class encoding read/write semantics; bits 8–15 + 4–5 =
  register-file offset. Flipping the class of `0xc9`/`0xca`/`0xed` to
  read-only **neuters the known brick paths at firmware level** — a
  ~12-byte patch with outsized safety value.
- **Register defaults block**: the `0xe0` soft-reset hook applies ~160
  factory-default bytes over the register file from a flash table — the
  authoritative power-on config. Patch contact thresholds
  (`0x42`–`0x4e`), filter coefficients (`0x34`–`0x37`), frame rate
  (`0x20`), PTP click forces (`0x38`–`0x39`, `0x90`–`0x96`), unit shifts
  (`0xa0`–`0xa4`), scan detail defaults.
- **Flash data tables**: mode descriptor table `0x0805b30c` (17 × 0x28),
  element/widget tables (`0x08057058`, `0x08053e60`, keyboard blocks),
  factory contact maps region, GPIO pin descriptors `0x08058470`,
  scan configs `0x08057528`.
- **USB identity**: config descriptor `0x0805a8a4`, string table,
  HID report descriptors, keyboard keymap `0x08057f00`, build-info
  strings at `0x08057b38` (the `0xd5` ~158-byte info stream). **Keep
  `S3NS31` magic (`0x00`) and VID/PID intact** — `libSensel` probes for
  them.
- **`.data` flash image** `0x0805af70`→`0x20000000` (size `0x1328`):
  overlay descriptors `0x2000039c`, USB EP callback tables
  `0x20001218`/`0x20001238`, and other compile-time `.data` structures
  are copied to RAM at startup — patching the *flash copy* retargets
  runtime callbacks/hooks without touching a single instruction. This is
  the cleanest function-hook mechanism available.

### Tier 2 — In-place code patches (same size)

Rewrite instructions at known addresses; image size and layout are
preserved.

- Change immediates: thresholds, delays, sizes, timing constants.
- Flip conditional branches; NOP out calls — e.g. disable the PB6
  haptic pulse generator `0x08043074`, BLE poll paths, LED animations,
  accelerometer frame emission.
- Retarget direct branches: `b.w`/`bl` have ±16 MB range — covers all of
  flash — so any call site can be redirected to any address.
- Graft behavior: patch a function prologue to branch to a different
  existing routine.
- **Constraints**: Thumb-2 instructions are 16/32-bit aligned — a patch
  must not split an instruction or corrupt literal pools. Verify each
  patch by re-disassembling the window (objdump/capstone tooling already
  in `sensel-tools/firmware-analysis/`).

### Tier 3 — Code-cave extension (new features)

The ~80 KB of unwritten flash inside the `0xc4` window (pending §2.3
verification) is usable as an appendix:

- Compile new code with the identified toolchain (`-ffreestanding`,
  custom linker script placing `.text` at a chosen cave address, e.g.
  `0x08060000`), calling existing firmware routines by absolute address —
  `memcpy`, the flash helper cluster (`0x08024560`–`0x08024700` app-side),
  USB stack, register engines are all at known addresses.
- Patch one branch/call in existing code to reach the cave.
- **Grow the app image**: nothing in the boot chain checks image length —
  only the `0xcafefeed` magic and the copy1/copy2 seals. The `.sensel`
  length field is written by the host, so an image up to the `0xc4`
  window size (282,624 B; ~80 KB over the current 201,376 B) is
  legitimate. New code must respect position-dependent absolute
  addressing (vector table, literal pools, data pointers).

### Boot-image patching (separate, harder)

- **`0xca` register**: decoded as a raw flash-page-0 erase/program path
  with no bounds check — can rewrite `0x08000000` (boot vector table +
  entry) in 2 KB staging granularity. Powerful and dangerous; up to ~30 KB
  of unchecked SRAM overwrite for oversized chunks. Never-probe status.
- **ROM DFU via `0xed`**: writing `0xed`=1 arms `0xdeadbeef` at
  `0x2000fff8` → reset → STM32F3 ROM system-memory bootloader at
  `0x1fffd800`. The device re-enumerates as a standard ST DFU peripheral;
  the entire 512 KB (including boot image and option bytes) is then
  rewritable with DFU host tooling — which does not exist yet and would
  need to be written (or `stm32flash`/`dfu-util` adapted). This is also
  the hardware recovery path if Morph personality is ever lost.
- **Practical stance**: app-image patching needs no boot changes; only
  pursue boot patching for chain-boot policy changes, boot bug fixes, or
  a custom bootloader.

### The flash procedure (existing pipeline)

```
edit application.bin
  → patch tool (to be written): apply edits, optional cave link,
    header size fixup
  → repack-sensel.py → .sensel           (encrypt + self-verify)
  → simulate-flash.py                    (offline state-machine model)
  → sensel-flash-firmware:
      1. app context: write 0xc0 pre-header (magic 0x67452301,
         size = file length)
      2. write 0xc8 → reset → boot/factory context
      3. stream file via 0xc4 in ≤2048 B chunks at page-aligned offsets
      4. read back file-length bytes of 0xc4 (ciphertext view),
         byte-compare vs .sensel; abort uncommitted on mismatch
      5. write 0xc0 committed header (0xcafefeed), 0xc8 reset
      6. trial-boot → app seals copy2 → chain-boot
      7. --verify-full: read plaintext app via wrapping 0xc5 reads,
         byte-compare vs reference image
```

Host-side guards are mandatory (`protocol.md`): chunks ≤512 B, ≤4
continuation frames, every chunk inside one 2 KB flash page
(`(offset % 0x800) + chunk_len <= 0x800`), ACK wait after each chunk.

**Failure model**: a bad image that fails *before* sealing copy2 falls
back to factory firmware — recoverable over serial. The honest worst
case is an image that seals copy2 and then hangs: the boot decision has
no attempt counter, no watchdog is enabled in either image, and the
chain-boot never re-evaluates — recovery then requires hardware access
(BOOT0 → ROM DFU). The only pre-seal gate is the app startup vector-table
sanity check (MSP in SRAM, reset handler in app window, Thumb bit).

---

## 4. Authoring patch payloads

How to actually produce the bytes that go into `application.bin` (or
`boot-factory.bin`). All addresses below are virtual addresses (VA);
conversion to file offsets is covered in §4.1.

### 4.1 Address math and image layout

| image | VA base | file offset of VA `X` |
|---|---|---|
| `application.bin` | `0x0802b000` | `X - 0x0802b000` |
| `boot-factory.bin` | `0x08000000` | `X - 0x08000000` |
| `fullflash.bin` | `0x08000000` | `X - 0x08000000` |

Rules that apply to every patch type:

- **Little-endian** for all multi-byte values (data tables, pointers,
  instructions are already in target byte order).
- **Thumb bit**: function pointers stored in tables (`.data` callback
  tables, dispatch entries, vector table) carry `VA | 1`. Raw code
  addresses do not. When patching a pointer table entry, set bit 0.
- **Patch granularity**: never split a Thumb-16/Thumb-32 instruction;
  stay on 2-byte alignment at minimum. Verify every instruction patch by
  re-disassembling the affected window afterwards.
- **Register dispatch entry format** (table `0x08057738`, one u32 per
  register): bits 0–3 = nibble class (read/write engine routing),
  bits 4–5 = lane, bits 6–7 = storage class {1B,2B,4B}, bits 8–15 =
  register-file offset, bits 16–23 = bounds-table meta index. Nibble
  class `0` = read-only (write → status 3, read → register-file byte);
  class `2` = normal R/W; class `5` = virtual register dispatched to
  `0x0802e82c` (the flash-window/LED/BLE family). **Caveat**: the nibble
  class feeds *both* engines — neutering a register also changes what
  reads return. For `0xc9` the RDP-state read would degrade to a
  register-file byte. Verify per-register read semantics before
  choosing class `0`; a more surgical alternative is patching the
  specific entry-special/hook for that register instead.

### 4.2 Preparing data patches

Data patches are byte strings at known VAs. Recommended workflow:

1. **Write a patch manifest** — a small Python/JSON spec, one entry per
   patch, so every change is reviewable and re-appliable:

```python
# patches.py — applied to a copy of application.bin
PATCHES = [
    # (va, data_bytes, note)
    (0x08057738 + 0xc9 * 4, ENTRY_CLASS0, "neuter 0xc9 (RDP) writes"),
    (0x08029024,           b"\x00\x00\x00\x00", "seal +0x24 = 0 (stop per-boot rewrite)"),
]
BASE = 0x0802B000  # application.bin

def apply(path_in, path_out):
    img = bytearray(open(path_in, "rb").read())
    for va, data, note in PATCHES:
        off = va - BASE
        assert img[off:off+len(data)] != data or True
        img[off:off+len(data)] = data
        print(f"patched {va:#x} (+{off:#x}) {len(data)}B  {note}")
    open(path_out, "wb").write(img)
```

2. **Source the values from evidence, not guesses**: register defaults
   from the `0xe0` defaults block location (identified in
   `firmware/analysis/`), table entries from `data-tables.md`, pointer
   values = target VA `| 1` for Thumb functions.
3. **Verify statically before flashing**: re-read the patched file at
   the offsets, and for table patches cross-check the entry decode
   against `registers.md` (nibble/lane/class/off/meta fields).
4. Data patches need **no code motion** — the only image-level concern
   is the `0xc0` header size field if the file length changes (it
   doesn't for in-place data edits).

### 4.3 Writing assembly patches (Tier 2, in-place)

Two sub-cases:

**(a) Instruction sequences that fit an existing slot.** Compile the
replacement as a standalone function, disassemble it, and splice the
bytes over the original instructions — the slot must be ≥ the new
sequence and the remainder NOP-filled (`mov r8,r8` = `0x46c0`,
Thumb-16 NOP = `0xbf00`).

```sh
# toolchain: xpack arm-none-eabi-gcc 8.3.1 (see match_compile.py)
GCC=/tmp/arm-gcc/xpack-arm-none-eabi-gcc-8.3.1-1.4/bin
$GCC/arm-none-eabi-gcc -c -mcpu=cortex-m4 -mthumb -mfloat-abi=softfp \
    -mfpu=fpv4-sp-d16 -Os -ffreestanding -nostdlib -DSTM32F303xE \
    -I firmware/vendor/stm32f30x-spl/CMSIS/Device \
    -I firmware/vendor/stm32f30x-spl/CMSIS/Core \
    patch.c -o patch.o
$GCC/arm-none-eabi-objdump -d patch.o      # inspect before splicing
$GCC/arm-none-eabi-objcopy -O binary patch.o patch.bin   # raw .text
```

- `-ffreestanding -nostdlib` for anything not using libc; add
  `-fno-stack-protector` (the firmware has no stack protector) and
  `-fomit-frame-pointer` to match era codegen.
- **Literal pools**: GCC emits PC-relative literal pools inside `.text`
  after functions. When copying a function's bytes, include its pool —
  `ldr` literal loads are PC-relative (±4 KB), so code+pool must move
  *together* and stay within range. For functions >4 KB or with pools
  you can't carry, hand-write the patch in asm instead.
- **Branch ranges**: `b`/`bl` (non-.w) have ±2 KB/±16 MB limits
  respectively — `bl` reaches anywhere in flash; short `b` may need
  `b.w`. Let the assembler relax; check `objdump` output for `.w`
  suffixes when range matters.
- **Calls into existing firmware**: declare targets as absolute
  function-pointer casts rather than linker symbols:

```c
#define FW_MEMCPY  ((void (*)(void *, const void *, unsigned))0x08048121UL)
/* ...the |1 Thumb bit is required: indirect calls go through blx,
   which uses bit 0 to select Thumb state */
FW_MEMCPY(dst, src, n);
```

  Get every target address from `firmware/analysis/` docs,
  `ghidra-names-*.txt`, or the SQLite xref DB — never guess. (A linker
  script `PROVIDE(name = 0xADDR|1)` is an alternative for direct `bl`
  calls, but pointer casts are simpler and ABI-proof.)

**(b) Pure-asm patches.** For single instructions or tiny sequences,
`arm-none-eabi-as` (or `llvm-mc`) on a `.s` file is less error-prone
than hand-encoding Thumb-2:

```asm
    .syntax unified
    .thumb
    .global patch_snippet
patch_snippet:
    movs    r0, #1
    bx      lr
```

### 4.4 Compiling C extensions for the code cave (Tier 3)

New functionality lives in the unwritten flash gap inside the `0xc4`
window (confirm bounds per §2.3 first; nominal cave start ~`0x08060000`).

**Source rules:**

- `-ffreestanding -nostdlib`: no libc unless you link the vendored
  newlib yourself. `memcpy`/`memset`-class helpers exist in firmware at
  identified addresses — call them via pointer casts rather than
  pulling in libc.
- **No global constructors, no `.init_array`, no exceptions** — the
  firmware's startup won't run yours. Provide a plain entry function.
- **Position-dependent**: the blob is linked at a fixed flash address;
  all pointers it emits must be absolute and correct for that address —
  a custom linker script handles this (below). Do not use
  position-independent constructs.
- **ABI**: AAPCS — args `r0`–`r3`, stack 8-byte aligned at call, `r4`–
  `r11`/`sp` callee-saved. Match the firmware's float ABI (§1.5) or
  avoid float/double arguments entirely across the boundary.
- **Interrupt safety**: code reachable from ISRs or called while
  interrupts are masked must be short and must not rely on
  non-reentrant firmware state. If the hook runs in thread/dispatch
  context, normal C is fine. Check the caller's context in the
  analysis DB before assuming.
- **Size budget**: ~80 KB nominal total; keep blobs small — dead-code
  elimination (`-ffunction-sections -Wl,--gc-sections`) and `-Os`.

**Minimal compile+link recipe:**

```sh
GCC=/tmp/arm-gcc/xpack-arm-none-eabi-gcc-8.3.1-1.4/bin
$GCC/arm-none-eabi-gcc -mcpu=cortex-m4 -mthumb -mfloat-abi=softfp \
    -mfpu=fpv4-sp-d16 -Os -ffreestanding -nostdlib \
    -fno-stack-protector -ffunction-sections \
    -DSTM32F303xE -I<cmsis-include-dirs> \
    -c cave.c -o cave.o
$GCC/arm-none-eabi-ld -T cave.ld -nostdlib -Wl,--gc-sections \
    cave.o -o cave.elf
$GCC/arm-none-eabi-objcopy -O binary cave.elf cave.bin
```

`cave.ld` (example — adjust to the verified free range):

```ld
ENTRY(cave_init)
MEMORY { FLASH (rx) : ORIGIN = 0x08060000, LENGTH = 0x20000 }
SECTIONS {
  .text : { *(.text*) } > FLASH
  .rodata : { *(.rodata*) } > FLASH
  /* .data must be avoided or explicitly placed: the firmware's own
     .data image is fixed; if the blob needs initialized data, place it
     in the cave too and copy/initialize it yourself, or keep state in
     unused SRAM (verify the map in firmware/analysis/memory-map.json) */
}
```

The output `cave.bin` is a position-correct blob: its VAs equal
`0x08060000 + file_offset`.

### 4.5 Hooking existing code into the cave

Two mechanisms, in order of preference:

1. **`.data` function-pointer retarget** — patch the *flash image* of a
   compile-time `.data` table (e.g. overlay descriptor callbacks
   `0x2000039c`, USB EP callbacks `0x20001218`/`0x20001238`) to point at
   `cave_fn | 1`. No instruction patching, fully reversible, uses the
   cleanest hook point the firmware offers. Requires the table slot to
   be one you want to replace (keep the original value recorded for
   chaining).
2. **Call-site patch** — overwrite a `bl`/`b.w` at a chosen site to
   target the cave entry. Encode the replacement with `arm-none-eabi-as`
   (a 4-byte `bl` reaches ±16 MB — always sufficient). Choose sites
   whose register/stack state you understand from the decompile; a
   function-entry hook is usually safest.

For both: record original bytes in the manifest so the patch is
reversible and diffable.

### 4.6 Rebuilding the image

- In-place edits (Tiers 1–2): file length unchanged — just write the
  patched `application.bin`.
- Cave extension (Tier 3): the blob is appended/placed at its flash VA;
  produce a new image file = patched original + cave bytes at the right
  file offset (`cave_va - 0x0802b000`), pad gaps with `0xff` (matching
  erased flash). The `0xc0` header size fields (`+0x04` own length,
  `+0x18` app size) are written by the host from the file length during
  the update — `simulate-flash.py` models this; confirm the committed
  header decode with `sensel-flash-firmware --probe` afterwards.
- Boot-image edits are out of scope for this pipeline (see §3 "Boot-image
  patching").

### 4.7 Verification checklist (before `--flash`)

1. `arm-none-eabi-objdump -D -b binary -m arm` (or the project's
   `fwanalyze`/objdump regression windows) on the patched regions —
   confirm only intended bytes changed.
2. `python3 repack-sensel/simulate-flash.py patched.sensel
   --reference patched.bin` — full state-machine PASS.
3. Repacked `.sensel` produced by `repack-sensel.py` (self-verified).
4. On hardware: `--verify-full` plaintext readback vs the patched
   reference — byte-exact.
5. Functional: `hw_*` ctest suite + manual protocol spot-checks.

---

## 5. What patching could achieve

### Fixes / hardening (high value, low risk)

- **Self-protection**: make `0xc9` (RDP — value 0 mass-erases all 512 KB),
  `0xca` (boot page-0 writer), `0xed` (DFU entry) read-only via the
  dispatch table — eliminates the three known brick paths for any future
  host-side bug. Best candidate for a first patch.
- **Write-path guards**: add the missing `offset+length` and
  page-crossing checks to the write engine (`0x08038abc` / command
  handler `0x080382c`) — in-place patch or cave extension.
- **Vestigial seal fix**: `+0x24` at `0x08029024` is never written, so
  the app's u64 seal compare fails every boot and it re-programs `+0x20`
  redundantly. Writing `+0x24=0` through the `0xc0` window is a *data*
  write needing no repatch; alternatively patch the compare. Stops
  per-boot flash wear.
- Correct wrong defaults, version/build strings, descriptor bugs found
  during analysis.

### Behavior changes (medium)

- Retune compiled-in constants the registers don't expose: contact
  pipeline internals, scan timing, debounce, position-solver coefficients.
- Disable/enable features: PB6 haptics/acoustic feedback, BLE module
  polling (USART2 link, TIM7 handshake), LED strip animations,
  accelerometer frames, specific overlay emitters/modes.
- Change USB-visible strings/descriptors — within the constraint that
  `S3NS31` and the USB IDs stay intact for `libSensel`.

### Features (Tier 3, real effort)

- New register addresses with custom semantics (256-entry table, ~159
  used; spare slots exist) — e.g. a debug readout exposing the register
  file `0x2000179c`, sensor matrix, or pipeline stats, all already in RAM
  at known addresses.
- New frame types, SysEx handlers, custom overlay behaviors.
- Patched-in security hardening beyond register neutering.
- Custom bootloader via ROM DFU, if ever needed.

### Worked example — the PB6 piezo/haptic output

The richest "change existing behavior" target, because the firmware
already contains a complete actuator subsystem that is only partially
reachable from the host. Full decode:
`firmware/analysis/journal.md` entries `led-haptics-test`,
`haptics-actuator`, `piezo-output-hypothesis`; register semantics in
`sensel-docs/registers.md` / `hardware.md`.

**What exists in the firmware** (all instruction-verified, several
live-verified on `SM01172411850`):

| piece | address | behavior |
|---|---|---|
| Pulse generator | `0x08043074` (app), `0x0801932c` (boot) | bit-banged GPIOB **PB6** BSRR/BRR pulses + SysTick delays; **Ghidra-confirmed signature `void haptic_pulse(int pattern)`** (single `r0` arg, patterns 0–3, others return silently): 0 and 1 = single ~1 ms click (near-duplicates — 0 sets `r0=1` explicitly, 1 reuses the pattern arg), 2 = 8×~200 µs burst (~2.5 kHz), 3 = **triple** ~1 ms pulse. ~71 call sites, only ONE is host-register (`0x66`); the rest fire autonomously on key presses, button edges, PTP tap-clicks, type-4 joystick, subtype-9 haptic FSM |
| Patterns are immediates, not a table | every call site | `data-tables.md`/`data-usage.md` prove **no flash tone/pattern table exists** — `0x08058470` is only the PB6 GPIO pin descriptor, and each emitter hardcodes its own pattern arg + event gating (e.g. unconditional `pulse(2)` after the keyboard HID key sink at `0x0803df58`, gated variants on `desc[6]!=0xFF`/flag `0x2000140d`, subtype-9 FSM's 11 sites, PTP tap/click thresholds, gamepad press/release edges). "Existing piezo patterns" = the set of hardcoded (pattern, trigger-condition) pairs baked into emitter code |
| Timestamp latch | `0x0804304c` | Ghidra shows `void timestamp_latch(void)` — stores `_TIM2_TICK`→`0x20001438`, **ignores its argument**; the `0x68` hook gates on value ∈ {0,1} but either value does the same thing. Paired at the same ~25 sites + reg `0x68`; silent by design |
| PWM-beep helper | `0x08039754` | **generic** `(timer_base, gpio_desc, gpio_val, timebase=1000, {duty=50, count=-1, flag=1})` — computes ARR/duty from the SysTick-derived counter `0x200000e0` via ÷1000/÷100 magic multiplies (`0x10624dd3`/`0x51eb851f`), drives TIM6/7/8/1/15/16 through timer PAL `0x0804fdcc`/`0x0804fe8c`/`0x0804fe5c`. Sole caller: `0x0804313c` `speaker_pwm_arm(int)` — **Ghidra-confirmed**: nonzero → `timer_pwm_config(&TIM8, gpio_desc@0x08058470, 5, 1000, {50,-1,1})` + `tim_moe_write(1)` + `TIM8.CR1|=1`; zero → `tim_pwm_stop` + GPIO deinit. ~1 kHz 50 % duty on PB6 AF5; **arm/disarm latch** — `==1` arms, anything else disarms |
| Host registers | `0x66`,`0x67`,`0x68`–`0x6e`,`0xf4` | write hooks in engine `0x0802f608` — compare-and-call ladder that runs **after the bounds check but before the register-file store** (decompile-verified: `0802f608_write_engine.c`); `0x66` gated on value==1 → calls pulse gen with hardcoded pattern 2; `0x68`→timestamp latch (gate {0,1}, arg ignored); `0x6e`→`reg6e_noop()` @ `0x08043048` — **hook is literally an empty function**, but the *stored byte* is consumed as a haptics-enable gate at ~5 call sites (not free real estate); `0x67` SPEAKER_EFFECT stored but **never consumed** (truly free); `0xf4`→`speaker_pwm_arm(value==1)` TIM8 arm/disarm |

**Level 0 — activate from outside with zero patching (works today):**

Standard fixed register write `01 <reg> <size> <payload> <chk>`,
`chk = sum(payload) mod 256`, ACK `05 <reg>`:

- `01 f4 01 01 01` → start ~1 kHz tone (latches); `01 f4 01 00 00` →
  stop. Live-verified audible.
- `01 66 01 01 01` → one-shot 8×~200 µs click burst. Live-verified
  (faint). Only value `1` fires; other values are ignored by the gate.
- `01 68 01 <v> <chk>` → timestamp latch only — silent, but proves the
  hook path.
- Autonomous patterns need no host at all: they fire on ordinary touch
  events in keyboard/gamepad/PTP modes — i.e. the device already
  "self-activates" the pulse generator. A custom `.senselmap` upload can
  additionally instantiate **type-4 subtype-9 haptic widgets** (the
  dedicated FSM with 11 pulse sites) — honored by the Buchla and QWERTY
  overlay parsers; no factory mode ships them, but the upload path is
  hardware-verified.

**Level 1 — data patches (immediates only):**

Because the patterns are immediates, not table entries, every "change"
is a constant flip at a known site:

- **Change a pattern at one call site**: find the `mov`/`movs`
  immediate feeding `r0` before a `bl 0x08043074` in the objdump/Ghidra
  output and rewrite it — e.g. the keyboard emitter's unconditional
  `pulse(2)` at `0x0803df58` → `3` turns every keypress click into a
  double-pulse. Same technique at any of the ~70 sites gives per-event
  acoustic customization (gamepad edges, PTP tap-clicks, subtype-9 FSM).
- **Retune the tone**: `0x0804313c` passes `{5,1000,50,-1,1}` into the
  generic PWM-beep helper `0x08039754` — patch the frequency (`1000`)
  and/or duty (`50`) argument immediates in `0x0804313c` for a
  different pitch/duty on `0xf4`.
- **Silence the autonomous clicks**: NOP the `bl 0x08043074` (or its
  guard) at chosen emitter sites — e.g. quiet the keyboard emitter
  while keeping `0x66`/`0xf4` host control.
- **Change the `0x66` burst**: the helper's call to `0x08043074` passes
  a hardcoded pattern — patching that immediate selects pattern 0/1/3
  (single or double-click) instead of the 8× burst.

**Level 2 — repurpose dead registers (small code patches):**

- **`0x67` SPEAKER_EFFECT as pattern selector**: it is stored but has
  no consumer — the ideal host knob. Two surgical options:
  (a) retarget the `0x68` write hook (currently → timestamp latch
  `0x0804304c`, silent anyway) to `0x08043074`, so writing `0x68`=pattern
  fires that pattern — the hook already passes the value in `r0`
  (`mov r0,r3` at `0x802fd80`), matching `haptic_pulse(int)`. **Caveat:**
  the `0x68` gate only admits values {0,1} (`cbz`/`cmp r3,#1`/`bne` at
  `0x802fd78`–`0x802fd7c`) — patterns 2/3 need the gate widened too
  (e.g. `cmp r3,#3`+`bls`, +2 bytes of slack or a same-size rewrite);
  or
  (b) add a write hook for `0x67` in the write engine that calls
  `0x08043074` with `0x67`'s value — a few-instruction patch or a tiny
  cave stub. (`0x6e`'s hook is equally dead — it calls an empty
  function — but its stored byte gates haptic feedback at ~5 call
  sites, so repurposing it has a side effect; `0x67` remains the
  cleanest free slot.)
- **Extend `0x66` to accept patterns**: patch its gate (`value==1`) and
  pass-through so `0x66`=0–3 selects the pulse pattern directly (full
  spec below — don't forget the bounds byte).
- **Hook dispatch mechanics**: write hooks are compare-and-call
  sequences inside write engine `0x0802f608`, reached from the compare
  ladder at `0x802f8f8`–`0x802f934` — patch the call target or the
  compared register number. All addresses are in the analysis DB.

**Level 3 — cave extension:** a new register (spare nibble-2 slot) or
extended `0x66`/`0xf4` semantics implemented in the code cave — e.g.
`0xf4`=frequency, `0x67`=pattern, `0x68`=repeat count — calling
`0x08043074`/`0x0804313c` directly. This is the clean way to get real
"speaker control" the stock firmware never shipped.

#### Concrete patch spec — make `0x66` value-select the pulse pattern

The write engine's hook tails are a compare ladder; **`r3` already holds
the assembled register value (`uStack_2c`) at every hook site**, so the
written byte can be passed straight through. The hooks run *after* the
bounds check but *before* the register-file store — irrelevant here
since `r3` carries the value, but it means a hook sees the value even
though the register file isn't updated yet. Disassembly
(`application.objdump.asm`, VA = file offset + `0x0802b000`):

```asm
; compare ladder (fp = register number)
802f910: cmp.w fp, #0x66
802f914: beq.w  0x802fd8e          ; -> 0x66 hook tail

; 0x66 hook tail — today: only value 1 fires, pattern hardcoded 2
802fd8e: 2b01        cmp r3, #1
802fd90: f47f add6   bne.w 0x802f940   ; value!=1 -> skip
802fd94: 2002        movs r0, #2
802fd96: f013 f96d   bl   0x8043074    ; haptic_pulse(2)
802fd9a: e5d1        b.n  0x802f940
```

`haptic_pulse(int pattern)` @ `0x08043074` accepts `r0` ∈ {0,1,2,3}
(0/1 ≈ single ~1 ms click, 2 = 8×~200 µs burst, 3 = triple ~1 ms pulse;
anything else returns silently).

**Patch (4 edits, 9 bytes touched, no size change):**

| VA | was | becomes | effect |
|---|---|---|---|
| `0x0802fd8e` | `cmp r3, #1` (`2b01`) | `cmp r3, #3` (`2b03`) | accept values 0–3 |
| `0x0802fd90` | `bne.w 0x802f940` | `bhi.w 0x802f940` | skip only when value >3 (unsigned) |
| `0x0802fd94` | `movs r0, #2` (`2002`) | `mov r0, r3` (`4618`) | pass the written value as the pattern |
| `0x08057713` | `0x01` | `0x03` | **bounds max for `0x66`: 1 → 3** (required — see below) |

The bounds edit is mandatory, not optional: the write engine runs the
range check *before* the post-store hooks, and register `0x66`'s
dispatch entry (`0x080578d0` = `0x002b5202`) has meta `0x2b` →
`tbl_B[0x2b]` @ `0x08057713` = max `1`. Writing `0x66`=2 or 3 without
this byte would fail the range check (status 2) and never reach the
hook. Meta `0x2b` is used by `0x66` alone (verified: no other of the
256 entries shares it), so the byte is surgical. `0x03` admits
patterns 0–3; `0xff` would admit all values (gate still skips >3).

(`bhi.w` is the same 4-byte wide-branch encoding family as `bne.w` —
re-encode with `arm-none-eabi-as`; `bls`/`bhi` 16-bit forms cannot
reach `0x802f940` from here, so keep the `.w`.)

**Result — host API after patching:**

```text
01 66 01 <pattern> <chk>     ; chk = pattern (sum of 1 payload byte)
```

- `0x00`/`0x01` → single ~1 ms click
- `0x02` → 8×~200 µs burst (~2.5 kHz) — identical to stock `0x66`=1
- `0x03` → double-pulse
- `0x04`–`0xff` → rejected by the bounds check (status 2) since the
  patched max is 3 — raise `tbl_B[0x2b]` to `0xff` if you want them
  accepted-but-silent instead

The `0x68` branch (`0x802fd78`–`0x802fd86`) is an equivalent alternative
site needing **no bounds patch** — `0x68`'s max is already `0xff`
(meta `0x2d`, `tbl_B[0x2d]` @ `0x08057715` = `0xff`) and it already does
`mov r0, r3` before `bl 0x804304c` (timestamp_latch). Retargeting that
`bl` to `0x8043074` (re-encode the full 32-bit `bl` — ±16 MB reaches
everywhere), widening its `{0,1}` gate to `<=3` (`cmp r3,#1`→`cmp r3,#3`,
`bne.w`→`bhi.w`), gives the same host API on `0x68` at the cost of the
timestamp latch. The `0x66` variant is
preferred: it keeps `0x68` intact, matches the register's "trigger"
semantics, and the bounds patch is a single surgical byte.

**Tone retune (`0xf4`, already arms on value `1` — the disassembly shows
`speaker_pwm_arm(uStack_2c == 1)`, i.e. only value 1 arms; other values
take the disarm path):** `speaker_pwm_arm` @ `0x0804313c` loads the
`timer_pwm_config` args as immediates — patch for a different tone:

```asm
804315e: 2132       movs r1, #50        ; duty %   -> e.g. #25 or #75
804316c: 2205       movs r2, #5         ; channel/mode arg
804316e: f44f 737a  mov.w r3, #1000     ; timebase ~1 kHz -> e.g. #2000
```

`mov.w` immediates must be re-encoded via assembler (range limits on
`movw`/`movs`); duty is a plain `movs` (0–255). Both are single-site,
single-instruction patches.

**Boot image**: the same hook pair exists in boot context
(`0x0801932c` pulse / `0x08019344` PWM, regs `0x66`/`0xf4`) — app-side
patches do not affect boot/factory mode; patch boot separately via the
§3 boot-image paths if desired.

**Verification**: `0xf4`/`0x66` paths are live-verified; after patching,
`01 66 01 02` must still produce the stock burst (regression check),
`03`/`00` are audible new behaviors, and `--verify-full` confirms the
image bytes. No register readback reports PB6 state — confirmation is
audible only. **Caveat**: `haptic_pulse` busy-waits on SysTick inside
the write handler — a host spamming `0x66` writes can stall register
processing for the pulse duration (single click ~1 ms, burst longer).
Bounded to patterns 0–3 this is a minor DoS surface, not a brick risk,
but don't stream it.

**General recipe for "change existing behavior" patches:**

1. Find the behavior's evidence address (journal/analysis docs →
   function address).
2. Decide patch tier: immediate/constant (Tier 1–2) vs. hook retarget
   (`.data` table or dispatch call site) vs. new logic (cave).
3. Apply per §4, keeping original bytes in the manifest.
4. Verify: objdump diff of touched windows → `simulate-flash` →
   `--verify-full` → hardware spot-check of the behavior.

### Nuclear option

A from-scratch replacement application: the wire protocol is fully
specified (`sensel-docs/protocol.md`, `registers.md`), `repack-sensel`
accepts any well-formed image ≤282,624 B with a valid vector table, and
the boot chain only checks the magic + seals. Anti-brick protects the
trial boot; full 0.19.216 feature parity is a large project, but a
minimal protocol-speaking firmware (register engine + scan streaming +
USB CDC) is realistic.

---

## 6. Risks

| risk | severity | mitigation |
|---|---|---|
| `0xc4` stream + `--commit-return`/`--flash` not yet hardware-verified | **high** | Header write/reset/restore already proven via the `--enter-boot`/`--exit-boot` round-trip. Remaining: run `--commit-return` same-version sidegrade, then `--flash` of the *unmodified* image with `--verify-full` before any patched image. |
| Sealed-then-hung image (no serial recovery) | **high** | Only the vector-table sanity check gates pre-seal; an app that seals copy2 then hangs chain-boots forever with no watchdog — recovery needs BOOT0/ROM DFU (physical). Keep patches small, verify statically (disassembly diff) and via `--verify-full` readback before functional use. |
| `0xca` register can rewrite boot page 0 / mass SRAM overwrite | **critical if touched** | Never write `0xca`. Tier-1 dispatch-table neutering of `0xca`/`0xc9`/`0xed` is the recommended first patch precisely to remove this class. |
| `0xc9`=0 on RDP device mass-erases all flash | **critical if touched** | Never write `0xc9`; check RDP state first via read (refresh hook `0x0804f5c8`). |
| Missing firmware-side write guards (offset+len, page-crossing, advisory checksum) | medium | Host tooling must enforce `protocol.md` guards; patched firmware could add the missing checks. |
| Boot-context ACKs don't prove AES decrypt+program success (swallowed errors) | medium | `--verify-full` plaintext readback via `0xc5` is the only real check — always run it; `simulate-flash.py --reference` catches wrong-key/corrupt cases offline. |
| ECB malleability / no integrity on `.sensel` | low-medium | Acceptable for own-device patching; ciphertext readback only proves transport fidelity, not correctness — rely on trial-boot + reference compare. |
| Position-dependent code: grown/moved code breaks absolute references | medium | Tier 3 requires manual placement + link map; all absolute refs (vector table, literal pools, `.data` pointers, jump tables) must be preserved or relocated deliberately. |
| Thumb-2 patch atomicity (split instructions, literal pools) | medium | Per-patch disassembly verification with existing capstone/objdump tooling; prefer data patches and table retargets over raw instruction edits. |
| Overlay region `0xc5` writes are survivable but unbacked-up by default | low | Full-region backup exists (`overlays.bin`); restore tooling shipped by prior work. |
| Legal/ToS: firmware is Sensel's copyrighted binary | informational | Extraction is for own-device repair/interoperability (noted in `firmware/README.md`); patches stay on owned hardware. |

---

## 7. Remaining work

1. **Finish hardware verification** on `SM01172411850` (user-run):
   `--enter-boot` → `--commit-return` same-version sidegrade →
   `--flash` of the *unmodified* `application.bin` re-encrypted with
   `--verify-full` — full pipeline, zero behavioral delta.
   (`--probe` and the `--enter-boot`/`--exit-boot` round-trip are done
   — see §1.3/§6.)
2. **Write the patch tool** per §4: byte-patch manifest → optional cave
   link → header size fixup → `repack-sensel` → `simulate-flash`.
3. **First patch**: Tier-1 dispatch-table neutering of `0xc9`/`0xca`/
   `0xed` (+ optionally the `+0x24` data write) — maximum safety value,
   minimal blast radius.
4. **First functional patch**: the §5 `0x66` pattern-select spec —
   bounds byte `0x08057713` `0x01`→`0x03` + the 3 hook-tail edits —
   externally reviewed against disassembly, ready to build once item 1
   closes.
5. Tier-2/3 patches as needed, each gated by disassembly diff +
   `--verify-full` + `hw_*` ctest.
