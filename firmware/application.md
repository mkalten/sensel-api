# `application.bin`

Artifact: `application.bin`, 201,376 bytes extracted from flash `0x0802b000`–`0x0805c29f` on a production Morph. SHA-256: `a06cdb82ae214379828d4e64bfc7e730e9c2770f8162ba9a43b2c813d8c27429`. Vector table: initial SP `0x2000fff8`, reset handler `0x0804d829`.

The size exactly matches the little-endian length field at `0x08029018` in the flash header. It is also divisible by 16, which is compatible with the boot image's 16-byte-block update encryption but is not by itself proof of deliberate padding.

Self-identifying build metadata in the image:

| field | value |
|---|---|
| branch | `release/v0.19` |
| commit | `21a94c4c4a7333dc0ab09af53976a324f58ab568` |
| build time | `2019-11-25 07:07:13.987604` |
| build user | `Alex Grau` |
| tree state | `DIRTY` |

This is the 0.19.216 rollback-stable release, not the final 0.19.298 release.

## Plaintext, strings, and cryptographic inventory

The extracted application image is plaintext firmware. That does not contradict the `encrypted.sensel` distribution format: the boot image exposes the application region through an encrypted command view, while this artifact was extracted through the unchecked `0xc5` wrapping primitive. The encryption analysis belongs to [boot-factory.md](boot-factory.md).

The string scarcity is an encoding artifact, not obfuscation. USB descriptors are UTF-16LE: `Sensel Morph`, `Sensel Trackpad`, `Sensel Digitizer`, `Sensel PTP`, `Sensel Dev Port`, `Sensel MIDI` — the device's full multi-personality USB identity — plus an `STM32` string. Genuine plaintext beyond build metadata is scarce because the firmware is table-driven; repeated structured patterns are lookup tables and overlay definitions, not encrypted sections.

No SHA-256 constants have been found in the application image. No evidence currently points to an application-side secure-boot verifier.

## Boot confirmation and flash writes

The application participates directly in the boot-validity state machine. Early startup code at file `0x1e90` calls the confirmation function at file `0xd8d0` from `0x1e9a`, before the main application initialization sequence.

Function `0xd8d0`:

1. loads the two words at validation copy 2, `0x08029020` and `0x08029024`;
2. compares them against the constant pair `(0xcafefeed, 0)` stored at file `0xd910`;
3. returns if the pair matches;
4. otherwise unlocks the STM32 flash interface and writes only `0xcafefeed` to `0x08029020`;
5. locks the flash interface again.

The write helper at file `0x246a4` programs one 32-bit value as two halfwords. The surrounding helper cluster uses the standard STM32 flash key constants `0x45670123` and `0xcdef89ab`, a flash unlock-like routine at `0x24560`, and a lock-like routine at `0x2457c`. Exact register-offset names should still be treated as variant-dependent, but the unlock/program/lock structure is clear.

This is the writer of validation copy 2. The coherent state machine is:

- the boot image trial-boots the application once when validation copy 1 is erased;
- the application, if it successfully starts, writes `0xcafefeed` to validation copy 2;
- subsequent boots require both validation copies to contain `0xcafefeed`.

The `+0x24` comparison is implemented as a single 64-bit compare — both words are loaded with `ldrd` from flash and from a PC-relative constant pair `(0xcafefeed, 0)` and compared as halves. In other words the C-level intent is closest to `if (*(uint64_t*)copy2 == 0x00000000cafefeedULL) return;`. Because erased flash reads `0xffffffff` at `+0x24` and nothing in either image or the host 36-byte `0xc0` template ever programs zero there (the window-`0xc0` writer preserves the flash page suffix), the compare **cannot** pass: the writer re-programs `+0x20` on every boot. This is harmless — the rewrite path only re-programs `0xcafefeed` (already the stored value) and returns without resetting — and boot ignores `+0x24` entirely, so the `(cafefeed, 0)` u64 expectation is a vestigial second-word guard that the update protocol cannot satisfy. The anti-brick guarantee comes solely from boot's copy-1/copy-2-word-0 checks.

The startup call site at file `0x1e9a` is an **unconditional** `bl` early in the startup function at `0x1e90` — the validation seal is not guarded by any state check; it runs on every application start before peripheral and table initialization. Tracing the caller chain (startup `0x804d862` → `0x1e90`, after the init-array walk `0x804d890`) shows the seal is the second call inside app main, ahead of all GPIO/peripheral bring-up and USB enumeration — so copy 2 is already sealed before the device can answer any host command.

The application contains no immediate or literal `0x01234567` — and neither does the boot image. That value is at most a transient host-side marker; an application header carrying it cannot chain-boot, because boot accepts only `0xcafefeed` at `+0x00`. The production `0xcafefeed` state must be written into the header through the region-`0xc0` write path during update finalization.

## Application-side logical-window flash writer

A second, much broader flash-mutation path begins around file `0xdabc`. It is separate from the startup validation-copy writer.

The exact algorithm and semantic role:

- entry comparisons reject logical regions `0xc4` and `0xc7` (returning zero);
- accepted windows are translated to their flash bases (`0xc0` → `0x08029000`, `0xc1` → `0x08020000`, `0xc2` → `0x08028000`, `0xc3` → `0x0802a000`, `0xc5` → `0x08070000`, `0xc6` → `0x0802a800`);
- the write offset is masked with `0x7ff` (in-page offset) and the chunk bytes are **unconditionally** copied into the `0x800`-byte page staging buffer at `0x2000bbd4` before any boundary arithmetic;
- the writer then performs a full read-modify-write of one flash page: preserved head bytes are copied from flash into staging before the chunk position, tail bytes after it, the page is erased, and the complete page is re-programmed word by word;
- **no guard exists** on chunk length or page crossing: a length exceeding the remaining page space underflows an unsigned subtraction into a huge copy length, corrupting RAM and neighboring state. Any logical multi-page write must therefore be chunked correctly by the host — the firmware silently folds every offset into a single page.

The serial/register command path is connected end to end: the dispatcher around file `0x5132` calls write handler `0x382c`, whose chunk loop calls `0xdabc` from `0x3b9c` with serial staging buffer `0x20001844`. The handler validates the region number and total length against the static size table — the checks are incomplete.

**Semantic role:** this is the persistent overlay/settings/metadata writer, not the firmware-update path. The decisive evidence is structural: the application explicitly rejects `0xc4` (its own image window) and `0xc7`, so it cannot self-update; updating the application requires the boot/factory firmware, which does accept `0xc4`. What the application writer does cover are exactly the small persistent regions — overlays (`0xc5`), calibration/factory/stats/metadata windows (`0xc1`/`0xc2`/`0xc3`/`0xc6`), and the header window (`0xc0`) — consistent with overlay upload (`0xc5` writes verified in SenselApp IL) plus factory provisioning.

### Static and dynamic region sizes

The static size function at file `0xd918` returns the write-bounds sizes; the dynamic function at `0xd95c` reads per-region length fields for the read path:

| region | flash base | static size (app) | static size (boot) | dynamic length source |
|---|---:|---:|---:|---|
| `0xc0` | `0x08029000` | **`0x2000`** | **`0x800`** | fixed `0x34` |
| `0xc1` | `0x08020000` | `0x8000` | `0x8000` | `[0x08020004]` if `[0x08020000]` not erased |
| `0xc2` | `0x08028000` | `0x1000` | `0x1000` | `[0x08028004]` if valid |
| `0xc3` | `0x0802a000` | `0x800` | `0x800` | `[0x0802a004]` if valid |
| `0xc4` | `0x0802b000` | `0x45000` | `0x45000` | `[0x08029018]` if `[0x08029000]` valid — the application image length lives in the header page |
| `0xc5` | `0x08070000` | `0x15000` | `0x15000` | `[0x08070004]` if valid |
| `0xc6` | `0x0802a800` | `0x800` | `0x800` | `[0x0802a804]` if valid |
| `0xc7` | `0x08000000` | `0` | `0` | none — always zero |

Note the one boot/application difference: boot restricts `0xc0` writes to the single `0x800` header page, while the application accepts writes across the whole `0x2000`-byte window `0x08029000`–`0x0802afff` (which overlaps the `0xc3`/`0xc6` sub-regions). `0xc5` static size `0x15000` is a nominal bound that overshoots the 512KB flash end (`0x08080000`) by `0x5000` — the top of the window reads bus garbage and writes are controller no-ops; the overlay format self-limits at 17,408 bytes. The curated inventory is in [analysis/flash-inventory.md](analysis/flash-inventory.md).

### Variable-write command cases in the application dispatcher

The write handler is not exclusively a flash writer. After accepting the common framed chunks it dispatches on the register byte:

- `0xc0`–`0xc7`: logical flash-window writer `0xdabc`, subject to the `0xc4`/`0xc7` rejection above;
- `0x80`: copies the chunk bytes into the LED-state RAM area at `0x2000c3dc`; a separate admission check requires total length at most `0x18`, matching the 24-LED strip;
- `0xb6` `BLE_FIRMWARE`: streams the staged payload bytes raw to USART2 via `0x08038398` (byte-at-a-time with USART2 status polling), then waits for >5 bytes in the 144-byte USART2 RX ring and reads a 6-byte module reply — the SLIP-encoded legacy Nordic DFU tunnel used by SenselApp's `BLE_FIRMWARE` writes;
- `0xb9` `BLE_ADVERTISING_SERIAL`: write uses the same `0x08038398` raw-stream path with a 1-byte module reply; read sends an `0x81 0xb9` query via `0x08038420` under a TIM7-armed ~7.5 s window and returns a **4-byte** serial to the host;
- `0xb2` `BLE_EVENT` has no write-handler special — it is a plain register-file store, which is exactly how unsolicited module→host `{0x01,0xb2,cmd,len,payload,0x00}` USART2 frames surface: the transport dispatcher `0x0802ff8c` polls channel 1 (USART2) alongside the host channels and feeds module frames into the same command parser, where they parse as writes to `0xb2`;
- `0xe2`: calls helper `0x21698` with the staged bytes, current offset, and chunk length; this is a real but undocumented register implementation rather than a framing accident — the tagged-blob fetch `0x0804c698` (tag from regfile `0x8e`/`0x8f`, RAM ring `0x2000f884`); producers now identified — registrar `0x0804c660` called from `0x08047450` (tags `0x40`–`0x42` = position-normalization scalars consumed by solver `0x80466c0`), `0x08037404`-region (`0x43`–`0x46` contact statistics), `0x0804476e`-region (`0x16`–`0x19` config constants);
- `0xca`: branches into the logical flash writer even though `(0xca + 0x40) & 0xff` is outside the validated `0xc0`–`0xc7` range and none of the writer's translation cases matches `0xca`. no translation case initializes the flash-base register for `0xca`, so the writer operates on a **garbage base pointer** — an actively dangerous corruption primitive, not a hidden feature. Never write it.

These paths explain why the write handler has a shared header/chunk layer: it is a general variable-write transport, with flash windows only one family of consumers. `0xca` is decoded as an anomalous flash-writer dispatch — a raw flash-page-0 erase/program path with no bounds check (see `sensel-docs/registers.md`); `0xe2` is the tagged-blob fetch `0x0804c698` with registrar producers identified and tag families partially decoded (`0x40`–`0x42` = solver normalization scalars). Undocumented addresses must still not be probed.

## Register-write dispatch and reset/DFU controls

The application implements multi-register writes through a dispatcher chain (compare chain at file `0x48f8`–`0x4934`). Special cases:

| register | application behavior |
|---:|---|
| `0xe0` | written `1`: reinitializes the RAM configuration structure (including the `S3NS31` magic) plus helper calls |
| `0xed` | written `1`: arms the post-packet DFU reset — after replies are emitted, the firmware waits for transmit completion, delays ~100 ms, stores `0xdeadbeef` at `0x2000fff8`, and system-resets through AIRCR. Boot then vectors into the STM32F3 ROM system-memory bootloader (`0x1fffd804`) |
| `0x68`/`0x66`/`0xf4`/`0x6e` | mode/control hooks — **semantics resolved**: `0x68`→`0x0804304c` timestamp latch (no peripheral output); `0x66`→`0x08043074` PB6 pulse, gated on value==1, fires hardcoded 8×~200 ms burst; `0xf4`→`0x0804313c` TIM8 PWM arm/disarm (nonzero arms, 0 disarms — latches); `0x6e`→`0x08043048` bare `bx lr` no-op. Live-verified on `SM01172411850`: `0xf4` audible tone, `0x66`=1 faint PB6 clicks |
| `0x25` | scan-family helper call |
| `0xc9` | written `1`: invokes the `0xbb` RDP option-byte writer at file `0xd898` — it is `0xc9`, same as boot. No `0xaa` arm exists in the application |
| `0x33` | post-write hook after the value-copy step |
| `0x6e` | mode helper call (application-only) |
| other values | copied generically into the RAM configuration structure |

### Reset register `0xc8` (proven)

Writing `0xc8` in the application follows a dedicated path: reply bytes are emitted and flushed, then after a delay the firmware tail-calls the plain system-reset function at file `0x26a4` — AIRCR reset **without** the `0xdeadbeef` sentinel. The device therefore simply reboots into the normal boot-chain decision. There is no commit/finalization machinery: the variable-write path programs flash immediately, so `0xc8` is exactly what its host-side name `FLASH_APP_RESET` says. The boot image implements `0xc8` symmetrically — write-engine entry `0x08014454` special-cases it at file `0x144a0` → AIRCR reset helper `0x08013058` (an earlier "no case in boot" note was wrong).

## Factory overlay presets

Factory overlay presets are compiled into the application, not stored in the flash overlay region. This explains why production devices ship with empty flash preset slots: only the No-Overlay trackpad slot and device settings are normally populated, while the flash region is reserved for user customization and runtime state.

A complete overlay-type enumeration sits as a string table at file `0x2d820`:

```
INVALID, STANDBY, PROTOCOL, MIDI_PIANO, DUBSPOT, MIDI_DRUMS, PTP,
GAMEPAD, ART, QWERTY, DVORAK, AZERTY, Trackpad Mouse Overlay, MEDIA,
SINGLE_WIDGET, CUSTOM, Buchla Overlay
```

Structured contact-map definitions follow the string blob at flash `0x080588d0`. Reverse-engineering consequence: the complete factory-overlay geometry must be recovered from these compiled-in tables, not from flash.

### Overlay metadata table

The 17-entry overlay/mode descriptor table at flash `0x0805b30c` (stride `0x28`, `.data`-copied to RAM `0x2000039c`) is fully segmented:

| offset | meaning |
|---:|---|
| `+0x00` | u32 pointer to the mode's NUL-terminated name string (packed blob `0x08058824`–`0x080588d0`) |
| `+0x04` | u8 populated/user-facing flag (1 for overlay modes, 0 for internal/protocol modes) |
| `+0x05` | u8 mode key (values seen: 0, 1, 2, 4, 0x12, 0x22) |
| `+0x06` | u8 aux value (0x32/0x34/0x38 seen; semantics open) |
| `+0x09`/`+0x0d`/`+0x11`/`+0x15` | four Thumb callback pointers — lifecycle handlers, individual roles not yet assigned |
| `+0x19`–`+0x27` | 15-byte config tail, near-constant across records with small per-mode variations |

Accessors: invoke-all `0x080475dc`, indexed invoke `0x08047670`, selector `0x08047698` (selected index at `0x20001478`), find-by-key `~0x08047780`.

## Compiled-in overlay tables

The embedded contact maps occupy flash `0x080588d0`–`0x08059f36` as **10-byte records identical in format to the flash preset stride** (bytes 0–6 event values, bytes 7–9 LED triple). Five modes embed their complete geometry:

| mode | flash address | records | notes |
|---|---:|---:|---|
| ART | `0x080588d0` | 20 | ends exactly at the QWERTY table |
| QWERTY | `0x08058998` | 79 | +2 pad bytes; F1–F12 records first (HID `0x3a`–`0x45`) |
| DVORAK | `0x08058cb0` | 79 | +2 pad bytes; same F-row head as QWERTY |
| AZERTY | `0x08058fc8` | 80 | one more record than QWERTY/DVORAK (extra AZERTY key) |
| BUCHLA | `0x080592e8` | 315 | record categories {1:72, 3:216, 5:18}; code holds a pointer to record 306 (`0x08059edc`), suggesting a 306-record flash-equivalent prefix plus 9 appended records (flash preset declares 306) |

The keyboard tables share an identical head record `00 03 29 00 00 00 00 00 00 0c` followed by the F-key row, and all end with the marker record `04 05 00 00 c8 00 00 00 00 14` (AZERTY's penultimate record differs, carrying `0x64`). Category bytes observed: 0 (keyboard keys), 4 (F-key terminator), 1/3/5 (Buchla widget families — free-position cells carry packed coordinates inside the value bytes).

Modes **without** embedded maps — MIDI_PIANO, DUBSPOT, MIDI_DRUMS, GAMEPAD, MEDIA, CUSTOM, Trackpad Mouse Overlay, SINGLE_WIDGET, PTP, PROTOCOL, STANDBY, INVALID — either source geometry from the flash overlay slots at runtime or carry no contact map. MIDI_PIANO's cb3 `0x0803fe4c` instead copies 19×20-byte runtime records verbatim from flash `0x08057c60` to the shared grid `0x2000cc18` — each 20-byte record is two 10-byte key sub-records `{type, key-group, modifier, MIDI note, index, tag}` covering 38 piano keys (10 black + 15 white + non-pitched controls); a dir overlay at offset `0x26` then applies ≤16 user note-remap entries before the flash geometry table `0x08053e60` is committed.

Extraction: `sensel-tools/extract-factory-maps/extract-factory-maps.py` carves all five maps to `.senselmap` (outputs in `../overlays/factory/`).

## Related carved data regions

These are separate flash artifacts rather than parts of `application.bin`, but the application consumes them:

- **Calibration region** (`cali`, 176 bytes used of a 4KB sector): after magic+length, three little-endian float32 values that are the **cubic LUT coefficients** for the 128-entry u16 calibration LUT (built by `0x080479dc` into CCM `0x10003d40`), then eight float32 parameters feeding register-file fields (`+0x1e` rate divisor, `+0x35`/`+0x36`/`+0x38`/`+0x3a`/`+0x3c`/`+0x4a`) — fully decoded in [calibration.md](calibration.md).
- **Serial-info region** (`snv1`): minimal — magic, length `0x18`, the 13-character ASCII serial (`SM01172411850`).

## Method

Method notes: raw Thumb-2 disassembly with Capstone, using application flash base `0x0802b000`. Constant scanning is exhausted; remaining progress requires function-level disassembly and cross-reference construction. All previously-listed open questions are resolved — see journal entries `crypto-reachability`, `boot-factory-protocol`, `overlay-repacker`, `residuals sweep` for proofs.
