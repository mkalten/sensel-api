# `boot-factory.bin`

Artifact: `boot-factory.bin`, 131,072 bytes extracted from flash `0x08000000`–`0x0801ffff` on a production Morph running application firmware 0.19.216. SHA-256 of the artifact: `a614e658db15d6b23f9990dcd55d92c6da32c89cd3edb3e455da5b6443cb76d6`. Vector table at flash base: initial SP `0x2000fff8`, reset handler `0x0801a7f5`.

Unless stated otherwise, offsets below are **file offsets** in `boot-factory.bin`; addresses are STM32 flash/RAM addresses. The image is raw Cortex-M Thumb-2, not an ELF.

## Role

This is not a pure bootloader. At 128KB, with extensive peripheral, protocol, self-test, calibration, flash-update, and factory firmware machinery, it is a self-contained **factory/fallback firmware** with chain-boot arbitration. Factory-mode init at file `0x128ec` (`0x080128ec`) writes the register-file defaults at `0x200007f4`: the `S3NS31` magic occupies `+1`–`+6`, and the version fields at `+7`–`+12` decode as protocol `1`, major `0`, minor `6`, build `22`, release `1`. The 146-entry register template at file `0x1e5b4` maps host registers `0x06`–`0x0b` onto those bytes. In boot context this artifact therefore presents itself as **0.6.22**, not merely an unspecified `0.6.x`. That is consistent with the SenselApp updater's `major==0 && minor<=6` boot-context gate and the release note calling 0.6.20 the update fallback, but the decoded bytes identify this image as 0.6.22 rather than 0.6.20/0.6.24.

It has at least three roles:

1. decide whether to chain-boot the application at `0x0802b000`;
2. run standalone factory/recovery firmware when no valid application exists;
3. service the low-level flash-update register interface.

## Reset and chain-boot decision

The reset handler at file `0x1a7f4` initializes RAM and calls the boot-decision function at file `0x12ddc` from `0x0801a826`. The decision logic decodes as:

1. Read the word at RAM top `0x2000fff8`.
2. If it is `0xdeadbeef`, replace it with `0xcafefeed` and branch through the pointer loaded from `0x1fffd804` in STM32 system memory. This is the recovery path into the ROM bootloader/USB DFU. The application can request it by storing `0xdeadbeef` at RAM top before a soft reset.
3. Otherwise inspect the application flash header at `0x08029000`:
   - word `+0x00` must be `0xcafefeed`;
   - if validation copy 1 at `+0x1c` is erased (`0xffffffff`), the boot image programs `0xcafefeed` at `+0x1c` and chain-boots the application immediately;
   - if `+0x1c` is already `0xcafefeed`, validation copy 2 at `+0x20` must also be `0xcafefeed`;
   - any other state falls through to factory-firmware startup.

   There is **no comparison of `+0x24`** in this boot path. `0x01234567` is the host-written transient magic for header word `+0x00`, not a boot-expected value at `+0x24`; the confusion is easily reinforced visually by the unrelated STM32 flash unlock constants `0x45670123`/`0xcdef89ab`.
4. Chain-boot loads `*(0x0802b004)` — the application vector table's reset-handler slot — stores it temporarily at RAM `0x20000888`, and `blx`es to it. The MSP is **not** taken from the application vector table; it is hardcoded to `0x2000fff8` in every chain-boot path. Each terminal path ends in an infinite loop as a safety net in case the `blx` ever returns. VTOR is not relocated here — the application must do that in its own startup.

This implements a one-shot tentative-boot mechanism: erased copy 1 lets the boot image try the application once after writing copy 1; a permanently valid application has both copies. The copy-2 writer is in the application: early startup code writes `0xcafefeed` to `0x08029020` (see [application.md](application.md#boot-confirmation-and-flash-writes)). The boot image therefore trial-boots once after copy 1 is erased, and the running application confirms itself. If the application fails before that write, the next boot falls back to factory firmware.

The exact decision logic at file `0x12ddc`:

- the RAM sentinel at `0x2000fff8` is checked **first**, before any flash inspection — `0xdeadbeef` takes precedence over a valid application;
- copy 1 is compared against the value read from header `+0x00` (in production `0xcafefeed`), and copy 2 word `+0x20` is compared against copy 1, so the chain is consistent even if the magic value ever changed;
- the only accepted value for header `+0x00` itself is exactly `0xcafefeed`. Since neither image contains the literal `0x01234567` anywhere, an application whose header carries that transient host-side value **cannot chain-boot** — the device falls back to factory firmware. The production transition to `0xcafefeed` must therefore be written into the header by the update flow itself (through a `0xc0` region write), not by any comparison logic.

**No application length, digest, signature, or MAC is checked in this boot decision.** The chain-boot fast path is a magic/state-machine check only.

## Flash regions implemented by the boot image

The region-mapping and size functions at file `0x18564`/`0x185d4` implement these windows:

| register | flash base | static size | content/use |
|---|---:|---:|---|
| `0xc0` | `0x08029000` | `0x800` | application boot header/state |
| `0xc1` | `0x08020000` | `0x8000` | calibration/factory data area |
| `0xc2` | `0x08028000` | `0x1000` | serial-info area |
| `0xc3` | `0x0802a000` | `0x800` | small metadata area before the application |
| `0xc4` | `0x0802b000` | `0x45000` | application image window |
| `0xc5` | `0x08070000` | `0x15000` | overlay/random-access flash window |
| `0xc6` | `0x0802a800` | `0x800` | small metadata area before the application |
| `0xc7` | `0x08000000` | **0** | boot/factory image window, effectively disabled in the normal size-checked path |

Region-length reads are more nuanced than the static table: the read path consults length fields stored in region headers (for example the application length at `0x08029018` for `0xc4`). The static size table above is the write/access bounds table.

### Region-programming primitive

The high-level flash writer at file `0x184fc` takes an absolute target address derived by the region translation function, aligns it down to an `0x800`-byte flash page, preserves unaffected leading/trailing bytes in the staging buffer, erases the page, and then programs the full page through repeated `flash_program_u32` calls. The only direct caller is the write path at `0x18814`.

That write path is host-reachable: serial/register dispatch tail-calls writer `0x13eb4`, which parses a 4-byte length or 8-byte length+offset parameter block and feeds serial chunks into `0x187c4` from `0x14008`. The USART1-side transport is pump `0x08014a60` (polled each main-loop iteration of task `0x0801286c`), which frames `{flag&0x7f, opcode, len}` packets into the shared dispatcher `0x080141ac` — the same register command set the USB transport uses; per-iteration it also polls the SPI3 hall-expander overlay signature (`0x080195ac`, dev `0x27` GPIOA/B → `0xf2` value). The parameter checksum byte is the low 8 bits of the parameter-byte sum. Payload chunks are themselves length-framed: a little-endian 16-bit word uses its low 15 bits as the chunk payload length, followed by one consumed-but-unvalidated trailing byte. Bit 15 is a continuation marker only for open-ended zero-length writes; nonzero lengths terminate by byte count.

The write-path facts (details in [../sensel-docs/protocol.md](../sensel-docs/protocol.md#firmware-side-write-implementation-facts)):

- the initial offset is a byte offset into the region and persists across chunks (`offset + bytes_written` per chunk);
- the `07`+region acknowledgement is emitted **before** the parameter checksum is verified, and checksum failure exits silently;
- there is no `offset + length <= region_size` check and no per-chunk page-crossing guard — both are absent;
- write failures inside the encrypted `0xc4`/`0xc7` write path are swallowed: the chunk is ACKed anyway, so a host ACK is not proof of successful programming;
- zero-length chunks are retried up to four times before giving up; a RAM abort flag can silently terminate the transfer.

The low-level STM32 flash helper library and direct call inventory are curated in [analysis/flash-inventory.md](analysis/flash-inventory.md).

## Register-write dispatch and device-control registers

The boot image implements multi-register writes through a dispatcher chain at file `0x14600` (entered from the serial dispatcher for bit7-set command-byte-1 packets). Special cases:

| register | boot behavior |
|---:|---|
| `0xe0` | written `1`: reinitializes the RAM configuration structure at `0x200007f4` with factory defaults (including the `S3NS31` magic bytes) |
| `0xed` | written `1`: arms the post-packet DFU reset (below) |
| `0x68`/`0x66`/`0xf4` | mode/control hooks — **resolved**: `0x68`→`0x0801931e` bare `bx lr` no-op; `0x66`→`0x0801932c` single PB6 click gated value==1; `0xf4`→`0x08019344` TIM8 PWM `0x40013400` arm/disarm (only value 1 arms, else disarm) |
| `0x25` | scan-family helper call |
| `0xc9` | value `1` → RDP `0xbb` programming; value `0` → `0xaa` programming (see below) |
| `0x33` | post-write hook `0x19c00` invoked after the value-copy step — a commit/apply-style callback for uploaded data |
| other values | copied generically into the RAM configuration structure |

**`0xc8` is also implemented in the boot write chain** — the write-engine entry `0x08014454` special-cases `r1==0xc8` at file `0x144a0`–`0x144bc`: reply `05`+reg, TX flush, delay, then AIRCR reset via helper `0x08013058`. (An earlier note claiming no boot `0xc8` case was wrong — it checked only the register table/VS path, not the write-engine entry specials.) This is the commit reset at the end of a firmware update: after the `0xc0` committed header (`0xcafefeed`) is written, `0xc8` resets and the boot decision re-runs into chain-boot. The boot image also uses `0xed` for its DFU-reset path.

### DFU/system-bootloader entry (`0xed` = 1, proven)

When armed, after reply bytes are emitted the boot firmware waits for transmit completion, delays ~100 ms, stores `0xdeadbeef` at the top-of-SRAM word `0x2000fff8`, and system-resets through AIRCR (`0xe000ed0c ← 0x05fa0004` with PRIGROUP bits preserved). On the next reset the chain-decision logic finds the sentinel and vectors into the STM32F3 ROM system-memory bootloader via the reset vector stored at `0x1fffd804`, first replacing the sentinel with `0xcafefeed` so the entry is one-shot. The device then enumerates as an ST bootloader (USB DFU/UART), not as a Morph — this is the factory/recovery reflash path and the only supported route for rewriting the boot image itself, since region `0xc7` is size-zero through the register interface.

### Readout protection control (`0xc9`, proven semantics)

Boot file `0x1849c`/`0x184cc` erase the entire option block and reprogram the RDP halfword at `0x1ffff800` with `0xbb` (value 1) or `0xaa` (value 0), then force an option-byte reload (FLASH_CR bit 13, OBL_LAUNCH), which itself resets the device. On the STM32F3 these values are readout-protection states: `0xaa` = level 0 (unprotected), any non-`0xaa`/`0xcc` value = level 1. **Reverting level 1 → level 0 mass-erases the entire 512KB main flash in hardware** — `0xc9` value `0` on a protected device is a total wipe. Level 2 (`0xcc`, permanent) is never written. See [../sensel-docs/hardware.md](../sensel-docs/hardware.md#option-bytes-and-readout-protection-rdp) for the full semantics, including the erased-state side effects on the remaining option bytes.

## Update encryption and the meaning of `encrypted.sensel`

The boot image contains a complete software AES implementation:

- encryption T-table first word bytes `a5 63 63 c6` at file `0x17ec`;
- decryption T-table first word bytes `50 a7 f4 51` at file `0x1fd0`;
- inverse S-box leading bytes `52 09 6a d5` at file `0x23d0`;
- AES-128/192/256 key-size support in the key-setup and block routines;
- block wrappers at file `0x251c` (encrypt) and `0x2690` (decrypt).

The protected-region handlers use AES-256 with a static 32-byte key initialized into RAM at `0x2000018c` from boot-image file offset `0x1f42c`. The key bytes are therefore present in `boot-factory.bin`. No runtime diversification or overwrite of that RAM key has been found.

The block wrappers process independent 16-byte blocks, require lengths that are multiples of 16, and use no IV, counter, block index, flash address, or chaining XOR. The mode is therefore **AES-256 ECB**, not CBC/CTR/XTS. Key bytes pass directly into the AES key schedule; no KDF step has been observed.

Boundary mapping (all file offsets, instruction-verified):

- **Key size is structurally proven AES-256**: both update helpers hardcode key length 32 (`movs r3,#32` at `0x186d4` encrypt-side, `0x18780` decrypt-side). The generic set-key routines (`0x24d0`/`0x2604`) accept 16/24/32 and dispatch to per-size block cores, but the update path always selects 32 (encrypt core `0x14fc`, decrypt core `0x1cec`).
- **Length semantics are strict**: wrapper entries reject NULL context/output (`0xc20`), length < 1, and `length % 16 != 0` (`0xc1d`); a context flag bit returns `0xc1e`. Errors propagate — the write path returns zero bytes on crypto failure, matching the finding that failed chunks are still ACKed. No padding or rounding exists upstream: the raw serial chunk length reaches the wrapper, so host `encrypted.sensel` images must be 16-byte multiples.
- **Complete caller map**: key material is copied at reset (`0x1a7f4`–`0x1a810`) from flash `0x0801f42c` to RAM `0x2000018c`; the encrypt helper `0x186c4` is called only by region-read `0x18718` (from dispatch `0x14140`), and decrypt helper `0x18770` only by region-write `0x187c4` (from dispatch `0x14008`). Set-key calls have exactly one site each (`0x186e6`, `0x18792`). No `blx`, pointer, or constructed references reach either wrapper.
- **Off-path AES usage exists**: the key expander `0x1ec` has seven additional call sites (`0x282a`, `0x2f86`, `0x33de`, `0x35e8`, `0x4b5c`, `0x5aa0`, `0x6932`) plus tolerant wrapper variants (`0x2b9c`, `0x2b70`, `0x2b88`, `0x6b9c`, `0x6bbc`) with no direct callers — the boot firmware encrypts something else with AES outside the update path. Resolved (journal `ble-crumbs-resolved`): all seven sites sit in verified-unreached dead-library bytes that the BLE helpers never reference — dead crypto-library code, not a live consumer.

For `0xc4` (and vestigially `0xc7`):

- write dispatch `0x14008` → write path `0x187c4` → inverse wrapper `0x18770`/`0x2690`: decrypts host-supplied ciphertext with the static key, places plaintext in the flash staging buffer, then programs flash through `0x184fc`;
- read dispatch `0x14140` → read path `0x18718` → forward wrapper `0x186c4`/`0x251c`: reads plaintext flash into staging and encrypts it before returning it to the host.
- **The entire AES+flash pipeline has a single consumer chain**: every stage (`0x24d0`/`0x251c`/`0x25e6`/`0x2604`/`0x2690`/`0x2764`) has exactly one caller, the pipeline drivers `0x186c4`/`0x18770`, reachable only via the `0xc4`/`0xc7` dispatch in `0x18718` ← `0x14140` ← the register window-write path. No manufacturing/recovery or other in-image consumer of the helpers exists; `0xc7` is therefore dead in this image beyond a hypothetical external host-side consumer.

The direction assignment is supported by the presence of both forward and inverse AES tables and by which wrapper each path calls. It is not based on the forward table alone.

Consequences:

- Official `encrypted.sensel` images are best interpreted as AES-256-ECB ciphertext for the application window.
- The extracted `application.bin` is plaintext because it was read through the unchecked `0xc5` wrapping primitive, not through the encrypted `0xc4` command view.
- The host-side verification byte-compare does **not** prove that the update file is byte-identical to flash: both the supplied file and the `0xc4` readback are ciphertext.
- ECB encryption provides confidentiality at most — and because the static key is embedded in readable boot firmware, even that confidentiality is ineffective against anyone with this image or the same device firmware. It is not a signature, MAC, or anti-rollback mechanism. Anyone with the static key can produce correctly decrypting firmware ciphertext unless another integrity check is found. ECB also leaves ciphertext malleable by whole-block substitution/reordering.

## SHA/HMAC inventory — present but apparently unused

The boot image also contains a software hash/MAC library:

| file offset | identification |
|---:|---|
| `0x9ee4` | SHA-256 block compression function |
| `0xa7b0` | SHA-256 state initialization (H constants loaded from `0xa808`) |
| `0xa734` | public final/digest-copy wrapper |
| `0xa828` | SHA-256 padding/finalization core |
| `0xa99c` | HMAC-SHA-256 key setup (ipad/opad handling) |
| `0xac5c` | SHA-256 update |
| `0xad20` | HMAC-SHA-256 final path |

The scan is exhaustive: after indirect control-flow closure showed every `blx` in the image is a RAM-structure callback, a full linear sweep of every 2-byte offset in `boot-factory.bin` found **zero** references into the entire crypto-library region `[0x8009000, 0x800d000)` — which spans not only the SHA/HMAC cluster but also MD5 constants at `0x925c` and SHA-1 constants at `0xa2fc` (the boot image carries a fuller hash library: MD5, SHA-1, SHA-256, HMAC-SHA-256):

- zero aligned words pointing into the region;
- zero `movw`/`movt` address constructors into the region;
- zero PC-relative literal loads of pointers into the region;
- zero analyzer xrefs from outside the region into it;
- the region itself is never reached by recursive descent (4,314 bytes unresolved, zero function entries).

Since any runtime invocation would require a reachable writer to construct or store one of these addresses — and all reachable code is scanned — the hash/HMAC/MD5/SHA-1 library is **provably dead code** in this image: compiled in, never called. The only residual exotic path would be arithmetic-computed addresses, which has no precedent in this codebase.

No SHA-256 digest verification occurs anywhere in the boot chain.

The dead region is larger than the scanned window above: a
function-level backward BFS over the boot call graph later proved
the entire `0x08008000`–`0x0800adff` island (~12 KB) unreachable —
including a second hash-round implementation at `0x080086c8` below
the scanned range and HMAC-style wrappers at `0x0800a828`/`0x0800ad20`.
Full census in `analysis/boot-code-map.md`.

## Boot-security conclusion

The evidence is exhaustive:

- **Authenticated/secure boot: no** (confidence: proven) — boot acceptance is magic/state-machine only; the entire hash/MAC library is provably unreferenced.
- **AES key is necessarily fleet-uniform** (proven by distribution argument): Sensel ships a single `.sensel` file per release that must decrypt identically on every device — per-unit keys would make updates fail across the fleet. The key is compiled into boot flash at `0x0801f42c` (copied to `0x2000018c` at reset); the application image contains zero AES code, so no second key exists anywhere in the system.
- **Firmware confidentiality during update: nominal only** (proven) — static-key AES-256-ECB, key compiled into readable boot firmware; ECB malleable by whole-block substitution/reordering.
- **Firmware integrity/authenticity: none** (proven) — no digest/signature/MAC validation anywhere in boot or flash-write paths; the crypto library that could provide it is dead code.
- **Anti-rollback: none** (proven) — the header state machine is anti-brick, not anti-rollback; no version monotonicity check exists.
- **Cross-image calls: none beyond chain-boot** (proven) — exhaustive instruction sweep found the application→boot "references" are all `0x08000000` flash-base arithmetic in region translation, and boot→application has exactly the two known `0x0802b004` chain-boot vector loads. The application additionally contains zero SHA/AES constants — it has no crypto capability at all.
- **Update-length contract** (proven): update payloads must be multiples of 16 bytes or the write fails with error `0xc1d` after ACKing earlier chunks.

These conclusions are about the boot/factory image. The application image contains no SHA-256 constants and has not presented an independent verification mechanism.

## Method and open items

Method: raw Thumb-2 disassembly with Capstone, using flash base `0x08000000`; literal pools and direct branch targets are resolved by `sensel-tools/firmware-analysis/fwdis.py`. Byte-pattern constant scans alone are misleading in Thumb-2 images.

### Open items

1. **`0xc7` vestigial vs. manufacturing path** — same AES helpers as `0xc4` but size-table entry 0. The pipeline's single consumer chain (register window path only, see above) means no in-image consumer exists; only a hypothetical external host-side consumer remains untestable.

### New finding — boot firmware contains the BLE link stack

The boot image implements the same USART2 BLE-module protocol as the application (second pass, instruction-verified): serial byte writer `0x0801553c` (app `0x080313fc` equivalent), `{0x01,cmd,len,payload,tail}` frame writer `0x08018220` invoked with cmd `0xb3`, GPIO pulse helper `0x0801832c` (register-pair OR/BIC + ~300 ms delay — the `0x0803861c` equivalent), and a periodic pair/poll/reset state machine at `0x0801838c` mirroring the app's TIM7 pump `0x080386b0` (flag-gated `0xb3` frames, status poll, >30-failure GPIO reset via `0x08018fc0`). The `{0x01,0x26,…}` host frame emitter `0x08018260` is also present (app `0x0803848c` equivalent). Resolved (journal `ble-crumbs-resolved`): there is no dedicated provisioning register — boot exposes the same `0xb3`/`0xb5`/`0xc8` BLE surface as the app, and the autonomous pair/poll/reset handshake runs from vector.71/IRQ55 (`0x0801838c`, the TIM7 equivalent). The seven off-update-path AES key-expander call sites are **not** on the BLE path — they sit in verified-unreached dead-library bytes that the BLE helpers never reference; the "candidate: BLE/provisioning" hypothesis is refuted and they remain dead crypto-library code.
