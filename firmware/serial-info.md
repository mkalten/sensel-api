# `serial-info.bin`

Artifact: `serial-info.bin`, 4,096 bytes carved from the full-flash dump at file range `0x28000`–`0x28fff`, corresponding to flash `0x08028000`–`0x08028fff` on a production Morph running application firmware 0.19.216. SHA-256: `a46aab3c6d4e869d48042fec6a16d749679ce0bb065e0fb20494e24336a7496c`. Carved by `sensel-tools/carve-flash` at the `snv1` magic landmark, 4KB-aligned.

## Region context

This artifact covers logical flash window `0xc2` in its entirety:

| property | value |
|---|---|
| logical window | `0xc2` |
| SenselApp register name | `FLASH_FACTORY` |
| window flash base | `0x08028000` |
| window static write-bounds size | `0x1000` (4KB) — exactly the artifact size |
| dynamic read length | `[0x08028004]` when `[0x08028000]` is not erased |

The register enumeration name `FLASH_FACTORY` is broader than "serial info": the window is the factory-provisioning area, and the serial-number blob happens to be its head (and, on this device, its only populated content). Writes to `0xc2` are accepted by both boot and application firmware; like calibration, this is factory data that cannot be recreated — never write.

## Blob structure

Only 21 bytes are populated; everything after offset `0x14` is erased flash (`0xff`):

```
offset 0x00:  73 6e 76 31          ASCII magic "snv1"
offset 0x04:  18 00 00 00           le32 = 24 — blob length field
offset 0x08:  53 4d 30 31 31 37 32 34 31 31 38 35 30
                                   ASCII serial "SM01172411850" (13 chars — trailing '0' is a serial digit, see below)
```

Observed content: the thirteen-character serial `SM01172411850` — 13 payload bytes total (the trailing `'0'` is a serial digit, not a separate field; see the interpretation note).

## Interpretation state

- The magic plausibly reads as **s**erial **n**umber **v**ersion **1** — a versioned blob format like the overlay region's version field and the calibration blob's `cali` magic. No `snv2` or other variant has been observed anywhere.
- The serial format `SM01172411850` is consistent with a manufacturing encoding (`SM` prefix + date/batch/unit digits), but the digit fields have not been decoded.
- The trailing `'0'` is **part of the serial** [I, strong]: the BLE advertising name observed live is `Morph-1850` — `"Morph-"` + the last four serial digits. Only the 13-character reading `SM01172411850` yields `1850` (the 12-character `SM0117241185` would give `Morph-1185`). The name is built by the BLE module from provisioned serial data (no `Morph` string exists in application flash), so the inference is circumstantial but consistent. The blob length 24 = 8-byte header + 16-byte payload field fits a fixed-width serial field; bytes 13–15 are erased, consistent with a never-written tail of the fixed field.
- Where the serial surfaces at runtime: **no firmware consumer exists in either image.** The application contains no reference to `0x08028000` outside the window-translation table (`0x8038a88` maps window `0xc2` → `offset + 0x8000000 + 0x28000` for verbatim windowed reads/writes); the boot image references it only in its own region table. The serial string `SM01172411850` appears nowhere in application flash — not even as a USB string-descriptor constant — so USB enumeration does not source it from this blob. The `BLE_ADVERTISING_SERIAL` (`0xb9`) path forwards through the USART2 tunnel to the BLE module, which cannot read application flash. Conclusion: the blob is **host-read-only factory data** — consumed by manufacturing tools and host software via window `0xc2`, never by the running firmware.

## Open questions

1. ~~Trailing `'0'` / 16-byte field~~ — resolved above: `'0'` is the 13th serial digit (BLE name `Morph-1850` = last-4 evidence); 24 = 8 + fixed 16-byte field.
2. Does the rest of the `FLASH_FACTORY` window ever carry additional factory provisioning data on other units or after service events? **Resolved for this unit**: the verified full-flash dump shows the entire `0xc2` window holds only these 21 populated bytes — everything past `+0x15` is erased. Multi-unit provisioning remains possible but unobserved.
