# Boot/update state machine

This document consolidates the boot/update/device-mode state machine recovered by static analysis. Every transition cites its evidence. Facts are marked **[proven]** (instruction-level evidence) or **[inferred]** (consistent theory, not fully traced). File offsets are boot image unless noted; `app:` prefix means application image.

## Actors and storage

- **Boot/factory firmware** at `0x08000000`–`0x0801ffff` — always executes first after reset.
- **Application firmware** at `0x0802b000`, size field at header `+0x18`.
- **Validation header page** at `0x08029000` (region `0xc0`):
  - `+0x00` application-present magic — must be `0xcafefeed` to chain-boot **[proven]**
  - `+0x18` application image length in bytes **[proven]** (read by both images' dynamic-length functions)
  - `+0x1c` validation copy 1 — written by boot on trial boot **[proven]**
  - `+0x20` validation copy 2 word 0 — written by application startup **[proven]**
  - `+0x24` validation copy 2 word 1 — compared against `0` by the application's own seal check only; boot ignores it; **vestigial — nothing writes it** (production reads `0xffffffff`, so the seal's rewrite branch fires every boot harmlessly) **[proven]**
- **SRAM retention sentinel** at `0x2000fff8` (top of the 64KB contiguous SRAM, also the initial stack pointer value):
  - `0xdeadbeef` — request to enter the ROM system-memory bootloader **[proven]**
  - `0xcafefeed` — sentinel-consumed marker written by boot before jumping to ROM **[proven]**
- **STM32F3 ROM system-memory bootloader** at `0x1fffd800`; boot vectors through the reset vector at `0x1fffd804` **[proven]**.
- **Option bytes** at `0x1ffff800` — RDP state **[proven]**; device confirmed **level 1** (`0xc9` read → `0x01` on `SM01172411850`, fw 0.19.216).

## Boot-time decision (executed on every reset)

Boot file `0x12ddc`, called from the reset handler. In priority order **[all proven]**:

```
[reset]
   │
   ▼
┌─────────────────────────────────────┐
│ [0x2000fff8] == 0xdeadbeef ?        │
└─────────────────────────────────────┘
   │ yes                          │ no
   ▼                              ▼
write 0xcafefeed to sentinel    ┌──────────────────────────┐
MSP ← 0x2000fff8                │ [0x08029000]==0xcafefeed?│
jump to [0x1fffd804]            └──────────────────────────┘
(ROM bootloader / DFU)             │ no                 │ yes
                                   ▼                    ▼
                            ┌─────────────┐   copy1=[0x0802901c]
                            │ FACTORY/    │        │
                            │ BOOT FIRMWARE│       ▼
                            │ (serial     │   erased(0xffffffff)?
                            │  update     │     │yes        │no
                            │  interface) │     ▼           ▼
                            └─────────────┘  write copy1=   copy1==0xcafefeed?
                                             0xcafefeed,      │no      │yes
                                             then CHAIN-BOOT  ▼        ▼
                                                          FACTORY   copy2=[0x08029020]
                                                          FIRMWARE     │
                                                                    ==0xcafefeed?
                                                                     │yes   │no
                                                                     ▼      ▼
                                                              CHAIN-BOOT  FACTORY
                                                              (below)     FIRMWARE

CHAIN-BOOT: MSP ← 0x2000fff8 (hardcoded, not the app's vector SP);
            jump to *(0x0802b004) via blx (app reset-handler slot);
            mirror entry point at RAM 0x20000888; infinite-loop safety net.
```

Notes:

- No length, digest, signature, or MAC is checked anywhere in this decision **[proven]**.
- `0x01234567` appears in neither image; a header carrying it at `+0x00` cannot chain-boot **[proven]**.
- Trial-boot copy-1 write mechanism **[proven, instruction-level]**: the erased-copy1 branch (`0x08012e0e`–`0x08012e20`) calls a dedicated flash cluster — unlock `0x0801c520` (FLASH_KEYR key pair), clear status `0x0801c59c` (SR mask `0x34`), program word `0x0801c664` (two halfword writes, same helper shape as app `0x0804f6a4`), lock `0x0801c53c` — writing the value `0xcafefeed` (the already-loaded magic constant) directly to absolute `0x0802901c`. **No readback or error check**: the result is ignored and the app jump is unconditional. Failure mode if the program silently fails: copy 1 stays erased → every subsequent boot takes the trial-boot branch again (app still runs and seals copy 2, so the device remains fully functional — it just never reaches the chain-boot state).
- Chain-boot copy-2 test is `copy2a == copy1` (`cmp` of the two loaded words at `0x08012e3c`), not a literal compare — equivalent in practice because copy 1 must already equal `0xcafefeed` to reach that branch. `+0x24` is never read.

## Application startup seal

Application startup (app file `0x1e90`) unconditionally calls the validation writer (app file `0xd8d0`) early **[proven]**:

- if the 64-bit pair at `0x08029020` differs from `(0xcafefeed, 0)`, unlock flash, clear status flags, write `0xcafefeed` to `+0x20` only (halfword-pair helper `0x0804f6a4`), relock, and return — **no reset**;
- `+0x24` is never written by any code path (host template is 36 bytes ending at `+0x23`; the window-`0xc0` RMW preserves the flash suffix). Production reads `0xffffffff` there, so the compare always fails and the seal re-programs `+0x20` every boot — a redundant write of an already-correct value. The `(cafefeed, 0)` u64 expectation is a second-word guard that cannot be satisfied through the update protocol = vestigial validation extension.

Net effect: copy 1 marks "boot trial-started the application"; copy 2 marks "the application actually ran". A crashed/broken application leaves copy 2 unwritten, so the next boot falls back to factory firmware — anti-brick, not anti-rollback.

## Host-triggered mode transitions

| transition | trigger | mechanism | evidence |
|---|---|---|---|
| any mode → ROM bootloader (DFU) | write register `0xed` value `1` (either image) | arm flag → after reply: wait TX flush, delay ~100 ms, `0xdeadbeef` → `0x2000fff8`, AIRCR reset | boot `0x14836`/`0x14904`–`0x1493c`; app `0x4900`→`0x4a64` arm, reset body `0x4d30`–`0x4d76` **[proven]** |
| application → application reboot | write register `0xc8` | reply+flush, delay, plain AIRCR reset **without** sentinel | app `0x4626`→`0x4a7a`, reset helper `0x26a4` **[proven]** |
| application → boot/factory firmware | **[proven]** write `0xc0` phase-1 header (magic `0x67452301`, invalid) then `0xc8` reset | boot decision finds `+0x00 != 0xcafefeed` → factory firmware. SenselApp IL confirms: `FirmwareUpdate` writes the `01 23 45 67` header, runs `FirmwareUpdateBLE`, then `WriteRegister(0xc8,{1})`, waits for reconnect | host IL + boot `0x12ddc` **[proven]** |
| boot/factory → application | `0xc8` reset after committed `0xc0` header | boot write-engine entry `0x08014454` special-cases `0xc8` at file `0x144a0`–`0x144bc` → AIRCR reset helper `0x08013058` (earlier "no `0xc8` case in boot" was wrong — the check covered only the register table/VS path, not write-engine entry specials). Reset re-runs `0x08012ddc` → chain-boot | **[proven]** |
| boot/factory → application | automatic | chain-boot on any reset once copies are consistent; boot also chain-boots immediately after writing copy 1 in the trial path | boot `0x12dfe`–`0x12e4e` **[proven]**; boot's main loop does **not** re-evaluate — decision fn `0x08012ddc` has exactly one caller (the reset handler), so every transition requires a reset |
| normal app update | host writes `0xc0` phase-1 header (`0x67452301`) + `0xc8` reset → boot context → `0xc4` AES stream → verify → `0xc0` committed header (`0xcafefeed`) + `0xc8` reset → chain-boot | fully proven end-to-end: SenselApp IL (`FirmwareUpdate`/`VariableWriteLED`) + boot `0xc4` AES write path + boot `0xc8` reset special | **[proven]** |
| factory/provisioning | option bytes via register `0xc9` | erase option block, program RDP halfword, OBL_LAUNCH reset | boot `0x1849c`/`0x184cc`; app `0xd898` **[proven]** |

## Flash write surface (both images)

| region | base | boot write | app write | encryption | notes |
|---|---:|---|---|---|---|
| `0xc0` | `0x08029000` | yes (≤`0x800`) | yes (≤`0x2000`) | none | validation header + overlapping metadata windows |
| `0xc1` | `0x08020000` | yes | yes | none | calibration/factory data (32KB) |
| `0xc2` | `0x08028000` | yes | yes | none | serial-info area (4KB) |
| `0xc3` | `0x0802a000` | yes | yes | none | metadata (2KB) |
| `0xc4` | `0x0802b000` | yes, AES-decrypted | **rejected** | AES-256-ECB static key | application image window (`0x45000`) |
| `0xc5` | `0x08070000` | yes | yes | none | overlay/random-access window (`0x15000` nominal — overshoots the 512KB flash end `0x08080000` by `0x5000`; top of window reads bus garbage, writes no-op) |
| `0xc6` | `0x0802a800` | yes | yes | none | metadata (2KB) |
| `0xc7` | `0x08000000` | size 0 — disabled | **rejected** | AES support vestigial | boot image window; writable only through ROM bootloader |
| `0xca` | *(none — size lookup returns 0)* | **yes — erases+programs boot page 0 `0x08000000`** | **yes — same primitive, app page 0 `0x08000000`** | none | no region case → generic path calls `flash_program_page(0, staging, len)`; host-controlled up to ~2 KB → vector-table/code takeover or brick. Fully traced in journal (`0x08038abc` app / `0x080187c4`→`0x08018564`→`0x080184fc` boot). **Never write** |

Common implementation facts **[proven]**: read-modify-write of full 2KB pages in RAM staging; no `offset+length` guard; no page-crossing guard; ACK before checksum validation; swallowed crypto errors in boot; `0xca` reaches the flash writer with no region translation in **both** images (boot self-page-0 write, app boot-image page-0 write).

## Security posture summary

- **Secure/authenticated boot: no** (proven) — magic/state-machine acceptance only.
- **Update confidentiality: nominal** (proven) — static-key AES-256-ECB with a single key compiled into readable boot firmware at `0x0801f42c` (`abd088f5…4ead`; the only copy in the image — exhaustive byte search; absent from `application.bin`, `overlays.bin`, `calibration.bin`, `serial-info.bin`, and the `.sensel` package, which also contain zero AES S-box/inv-S-box — the app has no AES at all, so there is no second key to be invariant with); fleet-uniformity is proven by the single-`.sensel`-per-release distribution argument); ECB malleable by whole-block substitution/reordering. AES-256 selection, strict 16-byte-multiple length enforcement (`0xc1d` error), and pure-ECB block independence are instruction-verified with complete caller maps.
- **Integrity/authenticity: none** (proven) — boot carries MD5/SHA-1/SHA-256/HMAC libraries, but exhaustive sweeps prove zero references to the entire crypto region: no pointers, constructors, literal loads, or analyzer xrefs. Dead compiled-in code. The `0x08004968`–`0x08007000` island is a second, fully decoded but equally dead firmware-authentication module (AES-CMAC-style MAC verify, alg-select 0x18/0x20→AES-192/256 block fns) — its only entry `fun_0x08006d4c` is called solely from the dead crypto cluster; zero live inbound of any kind.
- **Cross-image calls: none beyond chain-boot** (proven) — exhaustive instruction sweep: application→boot hits are all `0x08000000` flash-base arithmetic; boot→application has only the two known `0x0802b004` vector loads. Application contains zero SHA/AES constants.
- **Anti-brick: yes** — the copy-1/copy-2 trial-boot mechanism.
- **Anti-rollback: none** — no version monotonicity check exists.
- **Off-path AES sites are dead library code** (proven) — the seven extra key-expander call sites sit in an unreached region with identical generic-cipher-context wrappers; instruction-verified unrelated to the BLE stack. No live off-update-path AES consumer exists.
- **Remote-wipe primitive**: `0xc9` value `0` on an RDP-protected device mass-erases all flash — **live-confirmed applicable**: `SM01172411850` runs RDP level 1.
- **Write-path robustness**: multiple proven weaknesses (missing guards, ACK ordering, swallowed errors) — host software must enforce correct framing; see [../../sensel-docs/protocol.md](../../sensel-docs/protocol.md#firmware-side-write-implementation-facts).
