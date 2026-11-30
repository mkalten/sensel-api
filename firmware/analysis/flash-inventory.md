# Flash write/erase inventory

This is the static inventory of flash mutation paths recovered by the recursive-descent/xref analyzer and the whole-image aligned-`bl` heuristic scan. Command-level admission checks, length checks, and indirect dispatch are documented in [boot-update-state-machine.md](boot-update-state-machine.md).

Methodology caveats:

- `recursive` call sites were decoded during recursive descent.
- `heuristic-linear-scan` call sites come from decoding every aligned position as a possible instruction; they are useful leads but can include data false positives.
- The flash helper primitives accept target addresses in registers, so the primitive call-site list alone does not prove which logical regions are writable.
- No indirect or computed call path is excluded by this inventory.

## Shared STM32 flash helper library

Both images carry substantially the same STM32L4-style flash helper library. Functional names below are inferred from control-register bit use; they are not vendor symbols.

| operation | boot file offset | application file offset | inferred behavior |
|---|---:|---:|---|
| `flash_unlock` | `0x1c520` | `0x24560` | write STM32 flash key sequence when locked |
| `flash_lock` | `0x1c53c` | `0x2457c` | set flash control lock bit |
| `option_unlock` | `0x1c54c` | `0x2458c` | write option-key sequence when needed |
| `option_lock` | `0x1c568` | `0x245a8` | clear/set option-lock state |
| `flash_control_set_2000` | `0x1c578` | `0x245b8` | set control bit `0x2000` after option programming |
| `flash_error_flags_read` | `0x1c588` | `0x245c8` | inspect error bits |
| `flash_status_clear` | `0x1c59c` | `0x245dc` | write status-clear mask |
| `flash_status_decode` | `0x1c5a8` | `0x245e8` | classify busy/error status |
| `flash_wait_ready` | `0x1c5d0` | `0x24610` | bounded wait/status loop |
| `option_halfword_program` | `0x1c5f4` | `0x24634` | program option halfword at system-flash address `0x1ffff800` |
| `flash_program_u32` | `0x1c664` | `0x246a4` | program one 32-bit value as two halfwords |
| `flash_erase_page` | `0x1c6b4` | `0x246f4` | erase one flash page through the flash interface |

The whole-image direct-`bl` scan found no additional application-side calls to `flash_program_u32` or `flash_erase_page` beyond the flows listed below. Boot-side direct calls are likewise confined to the validation write and region-programming flow. This is strong evidence for the direct-call inventory, not a proof against indirect calls.

## Boot/factory image

### Fixed validation-copy write

The chain-boot decision writes validation copy 1 when it is erased:

- decision/write flow: file `0x12dfe`–`0x12e24`;
- target: `0x0802901c` (application header `+0x1c`);
- value: the already validated header magic from `0x08029000`, normally `0xcafefeed`;
- primitive sequence: unlock at `0x12e0e`, status clear at `0x12e14`, `flash_program_u32` at `0x12e1c`, lock at `0x12e20`.

### Logical-window region programming

The high-level boot region programmer is at file `0x184fc`; the only recovered direct caller is the protected/plain flash write path at `0x18814`.

Current interpretation:

- input target is an absolute flash address computed by region/offset translation function `0x18564`;
- the programmer aligns the target down to an `0x800`-byte page;
- it preserves unaffected leading/trailing bytes in the source staging buffer;
- erases that page through `flash_erase_page`;
- writes `0x800` bytes through repeated `flash_program_u32` calls;
- one invocation therefore programs one aligned flash page, with the command layer apparently responsible for chunking.

Potential target windows are the logical regions handled by the translation function (`0xc0`–`0xc7`). Write-path semantics differ by region: `0xc4`/`0xc7` are AES-decrypted before programming; other regions are copied plaintext. Exact command-level size, offset, and admission checks are documented in [boot-update-state-machine.md](boot-update-state-machine.md).

### Option-byte/system-flash programming

Two boot functions use the option unlock/program/lock sequence:

- file `0x1849c`: programs value `0xbb` through `option_halfword_program`;
- file `0x184cc`: programs value `0xaa` through `option_halfword_program`.

The low-level helper targets system-flash option storage at `0x1ffff800`. The boot call site is in register-write handling around file `0x148a6`/`0x148b0`: register `0xc9` value `1` selects the `0xbb` path, while value `0` selects the `0xaa` path. Semantics are established (see sensel-docs/hardware.md): on the F1/F3 RDPRT byte, `0xaa` = RDP level 0 (unprotected), `0xcc` = level 2, anything else = level 1 — so `0xbb` arms level-1 readout protection. **Live-confirmed**: `0xc9` reads `0x01` on `SM01172411850` (fw 0.19.216), i.e. the shipping device is RDP level 1.

## Application image

### Fixed validation-copy write

The startup confirmation function writes validation copy 2:

- writer: file `0xd8d0`;
- target: `0x08029020` (application header `+0x20`);
- value: `0xcafefeed`;
- primitive sequence: unlock at `0xd8ec`, status clear at `0xd8f2`, `flash_program_u32` at `0xd900`, tail-call lock at `0xd908`.

This is the already-established successful-boot commit mechanism.

### Logical-window write handler

The application contains its own flash write implementation beginning around file `0xdabc`, with staging buffer constants `0x2000bbd4` and `0x2000c3d4` implying a `0x800`-byte page staging range.

Current interpretation:

- `0xc4` and `0xc7` writes are rejected at the entry comparison path (`0xdb4e` returns zero);
- other logical windows are translated to their flash bases:
  - `0xc0` → `0x08029000`
  - `0xc1` → `0x08020000`
  - `0xc2` → `0x08028000`
  - `0xc3` → `0x0802a000`
  - `0xc5` → `0x08070000`
  - `0xc6` → `0x0802a800`
- the implementation copies host data into the page staging buffer, unlocks flash, erases the target page, and programs words through `flash_program_u32`;
- direct primitive call sites include unlock at `0xdaf6`/`0xdb60`, erase at `0xdb14`, program at `0xdb2c`/`0xdb3c`, and lock at `0xdb44`;
- **bounds are nominal only**: the sole check is total-length ≤ the per-window size table (`0x08038918`; `0xc5` = `0x15000` — which already exceeds the `0x10000` of flash remaining after `0x08070000`, so the top `0x5000` is unmapped). The per-chunk offset is an unbounded u32 added to the window base with no validation, so `base + offset` wraps mod 2³² and can address the entire 32-bit space — e.g. offset `0xFFFBB000` reaches app base `0x0802b000`, `0xFFF90000` reaches boot page 0 `0x08000000`. Flash program/erase outside real flash is a controller no-op, but the staging prefix/suffix memcpy reads whatever the bus returns — the read side of `0xc5` is an arbitrary-address read primitive (the full-flash extraction already relies on the wrapping-offset read; the write side is the same unchecked offset).

The precise bounds/chunking contract and the relationship between this application-side implementation and boot/factory update mode are documented in [boot-update-state-machine.md](boot-update-state-machine.md).

### Option-byte/system-flash programming

Application function file `0xd898` performs an option unlock/program/lock sequence programming value `0xbb` through `option_halfword_program`. No application-side `0xaa` counterpart has been found in the direct-call scan. The only recovered caller is file `0x4dba` — the post-store hook case for register `0xc9` (`FLASH_READ_PROTECT`), which requires value `1` before arming RDP (journal register-write-engine decode).

## Host-command write paths

### Boot/factory command path

The boot serial/register dispatcher around file `0x14afc` copies a three-byte command head into RAM buffer `0x20000d3d`. In the currently decoded path it tail-calls the write handler at `0x13eb4` when:

- low seven bits of command byte 0 equal `1`;
- the high bit of command byte 0 is clear;
- command byte 2 is zero.

The write handler reads a variable-length little-endian header into serial buffer `0x2000088d`:

- a 4-byte parameter block encodes only total length and implies initial offset zero;
- an 8-byte parameter block encodes total length followed by initial offset;
- the byte immediately after those parameters is checked as the low 8 bits of the parameter-byte sum, not the sum of the complete serial command head.

Before writing it validates that the region is in `0xc0`–`0xc7` using the `(region + 0x40) & 0xff <= 7` idiom and that total length is at most the static size returned by `0x185d4`. The write loop then reads serial chunks and calls the region write implementation at `0x187c4`. Each chunk begins with a little-endian 16-bit length word whose low 15 bits encode the chunk payload length. The helper then consumes that many payload bytes plus one trailing byte that is neither forwarded nor validated; bit 15 is a continuation marker only for open-ended zero-length writes. Calls use:

- `r0`: logical region;
- `r1`: initial offset plus bytes already written;
- `r2`: serial staging buffer `0x2000088d`;
- `r3`: current chunk length.

No explicit `offset + length <= region_size` check has been observed in this path; the observed check is on total length alone. Likewise, no firmware-side check yet found proves that each serial chunk stays within one `0x800` flash page. Host software may enforce those constraints, but the firmware-side contract is a known robustness/security concern — see [boot-update-state-machine.md](boot-update-state-machine.md).

### Application command path

The application has an analogous serial/register dispatcher. Around file `0x5132` it uses command byte high-bit/low-bit tests and, for byte 2 equal zero, calls the application write handler at `0x382c` with the region byte in `r1`.

The write handler stores the region at `[sp]` and uses the same header/chunk format as boot: 4-byte or 8-byte parameter blocks, a checksum over those parameter bytes, and length-word-framed chunks. It validates the `0xc0`–`0xc7` range and uses static size function `0xd918` in the same total-length check pattern. Dynamic region-length function `0xd95c` is used by the read path, not the write-bounds check. The write loop calls the application logical-window writer at `0xdabc` from `0x3b9c` with:

- `r0`: logical region;
- `r1`: initial/current logical offset;
- `r2`: serial staging buffer `0x20001844`;
- `r3`: current chunk length.

Thus the application path is connected end-to-end from serial command dispatch to flash erase/programming. As in boot, no complete `offset + length` or page-crossing guard has yet been recovered in the command handler.

The application handler is a shared variable-write transport rather than a flash-only writer. After chunk acceptance it dispatches `0x80` to LED-state RAM `0x2000c3dc` with a `<=0x18` total-length admission check, `0xb6`/`0xb9` to BLE-family helper paths, `0xe2` to unresolved helper `0x21698`, and `0xca` anomalously into the logical flash writer even though no translation case matches `0xca`. `0xca` is decoded as a raw flash-page-0 erase/program path with no bounds check (see `sensel-docs/registers.md`). The `0xe2` opcode here is a serial-transport dispatch distinct from register `0xe2` (the tagged-blob fetch register, resolved separately) and remains unresolved. Neither must be treated as a safe host feature.

## Generated evidence

The machine-generated candidate inventory is in `generated/flash-access-report.md`. Treat that report as evidence input; this file is the curated interpretation.
