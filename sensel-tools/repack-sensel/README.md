# repack-sensel

Pure-Python AES-256-ECB **repack/decrypt** for Sensel Morph `.sensel`
firmware-update files, plus an in-memory simulator of the device-side
update flow.

## The `.sensel` format

The official `*.sensel` file is **raw AES-256-ECB ciphertext** of the
application flash image:

- no container, no header, no MAC, no signature
- the host streams the file verbatim into register `0xc4` (`FLASH_APP`)
- the boot firmware decrypts each 16-byte block independently — no IV,
  no chaining — and writes plaintext flash
- the file length is copied into the `0xc0` flash header by the host, so
  the file must be *exactly* the image — nothing more

**Length contract:** input must be a multiple of 16 bytes; boot rejects
other lengths with error `0xc1d`. `application.bin` is 201,376 bytes =
12,586 blocks, so no padding is ever needed.

**Key:** the static 32-byte AES key lives in the boot/factory image at
file offset `0x1f42c` (copied to RAM `0x2000018c` at reset; see
[`../../firmware/boot-factory.md`](../../firmware/boot-factory.md)).
The tool reads it from `boot-factory.bin` automatically; no crypto
dependency — it carries a compact public-domain-style AES-256
implementation and self-tests against a NIST vector on every run.

## repack-sensel.py

```sh
python3 repack-sensel.py <application.bin> [--boot boot-factory.bin]
                         [--out FILE.sensel] [--decrypt] [--force]
```

- `<application.bin>` — plaintext application image (or a `.sensel` file
  with `--decrypt`)
- `--boot PATH` — boot/factory image to read the key from (default:
  `../../firmware/boot-factory.bin` relative to this script)
- `--out PATH` — output file (default: input name with `.sensel` /
  `.bin` suffix swapped)
- `--decrypt` — treat input as `.sensel` ciphertext, write plaintext;
  verifies by re-encrypting
- `--force` — skip the application-image sanity check (encrypt only)

**Safety checks (encrypt path):**

- *App-image sanity* — the plaintext input must look like a Morph
  application image: size ≤ the `0xc4` window (282,624 B), vector-table
  MSP inside SRAM `0x20000000–0x20010000`, reset handler inside the app
  window `0x0802b000+size` with the Thumb bit set. Catches the classic
  mistake of encrypting `boot-factory.bin` or a flash dump — such a file
  would still produce a well-formed `.sensel` that only fails
  trial-boot on hardware. Override with `--force`.
- *Key verification* — the extracted key must match the known
  fleet-uniform value (`abd088f5…f2964ead`); a wrong `--boot` image
  aborts before any output is written.
- *Size note* — inputs differing from the reference 201,376-byte
  application image print an informational note (other firmware
  versions are legitimate).

Encrypt mode round-trip-checks its own output (decrypt the result and
compare); decrypt mode re-encrypts and compares. Either failure aborts
with an error — the tool never writes an unverified file.

Results:

```
encrypted: application.bin (201376 bytes, 12586 blocks)
key: ../../firmware/boot-factory.bin @0x1f42c
output: application.sensel (201376 bytes)
note: .sensel is AES-256-ECB ciphertext of the application image — no
container/header/MAC. The host writes the file length into the 0xc0
flash header itself.
```

`firmware-0.19.216.sensel` in `../../firmware/` is an example output.

## simulate-flash.py

In-memory model of the **full update flow** — no device, no hardware.
Validates a `.sensel` file against the proven sequence documented in
[`../../firmware/analysis/journal.md`](../../firmware/analysis/journal.md):

1. Host writes the `0xc0` pre-write header (magic `0x67452301`, size =
   file length); boot decision → factory fallback.
2. Host streams `0xc4` in 2048-byte chunks; boot AES-256-ECB decrypts
   blockwise to app window `0x0802b000`. The `0xc4` readback is the
   *encrypted* view → byte-compared against the file.
3. Host commits the header (magic `0xcafefeed`) and resets → trial-boot:
   boot seals copy1 (`+0x1c`) and chain-boots the app **in the same
   reset**.
4. App startup sanity-checks the vector table (MSP in RAM
   `0x20000000–0x20010000`, reset handler in the app window with Thumb
   bit) and seals copy2 word0 (`+0x20`) → permanent chain-boot.
   (`+0x24` is never written — the app's u64 seal compare is vestigial
   and re-programs `+0x20` every boot.)
5. **Anti-brick**: an image that fails before sealing copy2 falls back to
   factory on the next reset — demonstrated explicitly, including a
   corrupted-ciphertext case proving the `0xc4` readback cannot detect
   it (it compares against the host file, not known-good plaintext).
6. **ROM DFU sentinel**: register `0xed` arms `0xdeadbeef` at
   `0x2000fff8`; the next reset diverts into the STM32 ROM
   system-memory bootloader before the header decision runs — the
   `--enter-dfu` recovery path in `sensel-flash-firmware`.

```sh
python3 simulate-flash.py <file.sensel> [--boot boot-factory.bin]
                          [--reference application.bin]
```

- `--boot` — key source (default `../../firmware/boot-factory.bin`)
- `--reference` — plaintext `application.bin`; adds a decrypted-image
  byte-compare — **the only check that catches a wrong-key or corrupted
  image**, since every firmware-side check compares ciphertext to
  ciphertext

Each stage prints `PASS:`/`FAIL:`/`INFO:` lines and the run ends with
`VERDICT: PASS` (exit 0) or `VERDICT: FAIL (N checks failed)` (exit 1).
`--flash-firmware --simulate` invokes this script automatically.
