# sensel-dump-flash

Read-only extraction of the Sensel Morph's flash memory regions over the
serial register protocol. Implements the host-paced chunked variable-size
read protocol decoded from the official SenselApp (see
[`../../sensel-docs/protocol.md`](../../sensel-docs/protocol.md)).

**Strictly read-only** — the tool contains no write or commit capability of
any kind. The worst realistic failure is a hung device, fixed by
power-cycling.

## Scope

| region (`--region`) | register | size | contents |
|---|---|---|---|
| `overlays` (default) | `0xc5` | 17,408 B | Overlay/contact-map flash region — input to `extract-overlays.py` |
| `header` | `0xc0` | 52 B (36 B in boot) | Flash validity/update header (magic, app size, trial-boot seals) |
| `firmware` | `0xc4` | device-side | App window — **read-protected in app context** (empty response); in boot context streams the AES-encrypted view (= the `.sensel` ciphertext, length = header `+0x18`) |
| `factory` | `0xc7` | — | Disabled in both contexts (boot: stream length 0; app: read-protected) |
| `fullflash` | `0xc5` | 512 KiB | Whole flash dump — input to `carve-flash.py`; **application context only** |
| `cali` | `0xc1` | 4 KiB | Calibration page at `0x08020000` — output matches `carve-flash`'s `calibration.bin` |
| `serial` | `0xc2` | 4 KiB | Serial-info page at `0x08028000` — matches `serial-info.bin` |
| `meta-a` | `0xc3` | 2 KiB | Metadata window at `0x0802a000` (empty on fw 0.19.216) |
| `meta-b` | `0xc6` | 2 KiB | Metadata window at `0x0802a800` (empty on fw 0.19.216) |

Reads happen in 128-byte chunks (the device caps responses at 128 B).
Regions with unknown size (`firmware`, `factory`) are discovered by a
zero-length terminator chunk, a short final chunk, or the `--max` cap.

### Firmware context

The tool detects context from the version registers using the updater's
`major==0 && minor<=6` boot/factory gate (the extracted boot image's decoded
defaults report `0.6.22`) and picks the read form accordingly:

- **Application context** — the 11-byte random-access form
  (`81 <reg> 08 <size> <offset>` + `0x01` flow bytes), stateless and
  retryable. This is the only context where `fullflash` works.
- **Boot/factory context** — the autonomous stream form
  (`81 <reg> 00`), the only windowed read boot implements. Each window
  streams its device-side own-length: `0xc0` → 36-byte header,
  `0xc4` → the app-size ciphertext view, `0xc5` → overlay own-len,
  `0xc1`/`0xc2`/`0xc3`/`0xc6` → their region own-lens, `0xc7` → empty.
  `fullflash` is rejected in this context — boot has no offset/seeking
  primitive, so the wrapped-`0xc5` full-dump technique cannot be
  expressed (the boot-factory image itself is only reachable via the
  disabled `0xc7` anyway).

### Full-flash mode

`fullflash` does not use the plain sequential read: it walks window `0xc5`
with wrapping uint32 offsets covering the whole 512 KB flash
(file offset 0 = flash base `0x08000000`). The validated memory geometry
is:

- chunks 0–3582 / rel `-458752..-129` — readable (absolute flash below the
  window base)
- chunk 3583 / rel `-128..-1` — **unreadable boundary zone**, filled with
  `0xff`, never requested
- chunks 3584–4095 / rel `0..+65535` — readable (window forward)

A safety clamp aborts before any request outside rel
`[-458752, +65535]` — reading outside that range wedges the device.
Failed chunks are retried with a resync sequence (flush, flow-control
byte, known-answer read expecting `ca fe fe ed` at rel 0).

## Build

```sh
cmake -S sensel-tools -B sensel-tools/build
cmake --build sensel-tools/build
```

Produces `sensel-dump-flash` (installed to `CMAKE_INSTALL_BINDIR`). It
links the library sources directly rather than `sensel`, because the
chunked read primitive is library-internal and must not become public API.

## Usage

```sh
sensel-dump-flash --region overlays --out overlays.bin   # default region
sensel-dump-flash --region header    --out fwheader.bin
sensel-dump-flash --region firmware  --out firmware.bin
sensel-dump-flash --region factory   --out factory.bin
sensel-dump-flash --region fullflash --out fullflash.bin
```

Options:

- `--region NAME` — one of the regions above (default `overlays`)
- `--out FILE` — required output path
- `--max BYTES` — cap for discovery regions (and target for fixed-size
  regions is min(fixed, cap))
- `--port DEV` — open a specific serial port; skips the device-list scan,
  whose open/probe/close cycle perturbs the autonomous chunk stream
- `--verbose` — per-chunk progress

When `--port` is not given, the tool opens the first device found — but it
deliberately uses `senselSerialOpenDeviceByComPort` directly instead of
`senselOpenDeviceByID`, because the library open path writes a soft reset
to the device and a read-only tool should not write anything.

## Results

Every extraction — including `fullflash` — is read **twice** and the file
is written only if both passes agree:

- For fixed/discovery regions the two passes must be byte-identical.
- For `fullflash`, chunks above flash `+0x60000` may legitimately read as
  all-`0x00` in one pass and all-`0xff` in the other (both mean empty);
  exactly that form is tolerated and normalized to `0xff`, with the count
  reported.

Output is written via temp-file + rename so a failed run never leaves a
partial dump. On success the tool prints a summary:

```
wrote overlays.bin: 17408 bytes, fnv1a64 <hash>, two passes bit-identical
```

For `fullflash` it additionally writes `<out>.meta` containing the
timestamp, byte count, FNV-1a 64-bit hash, resync count,
empty-zone normalizations, and a note about the `0xff`-filled boundary
zone at file `[458624, 458752)`.

On mismatch or read failure it prints an error, writes nothing, and
returns non-zero — re-run or power-cycle the device.
