# `calibration.bin`

Artifact: `calibration.bin`, 4,096 bytes carved from the full-flash dump at file range `0x20000`–`0x20fff`, corresponding to flash `0x08020000`–`0x08020fff` on a production Morph running application firmware 0.19.216. SHA-256: `b3e282242305bca6919438252ae49ccda55e6835b7b3995eb854ffbd8ce90aba`. Carved by `sensel-tools/carve-flash` at the `cali` magic landmark, 4KB-aligned.

## Region context

This artifact is the head of logical flash window `0xc1`, which the SenselApp register enumeration names `FLASH_CALIBRATION`:

| property | value |
|---|---|
| logical window | `0xc1` |
| window flash base | `0x08020000` |
| window static write-bounds size | `0x8000` (32KB) |
| artifact coverage | first 4KB only |
| dynamic read length | `[0x08020004]` when `[0x08020000]` is not erased |

The artifact therefore covers only the first eighth of the logical window. **The rest is now verified erased**: the full-flash dump (`/tmp/fullflash.bin`, 512KB two-pass verified) shows the entire `0x08021000`–`0x08027fff` span is `0xff` on this unit — 52 populated bytes total in the whole 32KB window. Other units may carry more (factory provisioning is per-unit), but this device's window holds only the 176-byte-claimed blob head. Writes to `0xc1` are accepted by both boot and application firmware, and the register documentation warns that factory calibration **cannot be recreated outside the factory** — never write.

Notably, the SenselApp binary never references `FLASH_CALIBRATION` at all: the window is factory-provisioned only, consumed directly by the firmware.

## Blob structure

Only 52 bytes are populated; everything after offset `0x33` is erased flash (`0xff`):

```
offset 0x00:  63 61 6c 69          ASCII magic "cali"
offset 0x04:  b0 00 00 00          le32 = 176 — blob length field
offset 0x08:  three opaque 32-bit values
offset 0x14:  eight little-endian float32 parameters
offset 0x34:  erased (0xff) to end of artifact
```

### Observed values

| offset | raw u32 | as float32 | interpretation |
|---:|---:|---:|---|
| `+0x08` | `0x328157fe` | 1.506e-08 | opaque — implausible as a physical float; possibly an identifier or revision hash |
| `+0x0c` | `0xb6e89093` | -6.931e-06 | opaque — as above |
| `+0x10` | `0x3cdf8849` | 0.0273 | opaque, though plausible as a float |
| `+0x14` | — | **40.0** | float parameter 0 |
| `+0x18` | — | **0.0** | float parameter 1 |
| `+0x1c` | — | **0.05** | float parameter 2 |
| `+0x20` | — | **3.0** | float parameter 3 |
| `+0x24` | — | **15.694** | float parameter 4 |
| `+0x28` | — | **20.234** | float parameter 5 |
| `+0x2c` | — | **0.4266** | float parameter 6 |
| `+0x30` | — | **0.5494** | float parameter 7 |

## Interpretation state

**Consumer proven** (journal `calibration-lut`): loader `0x080479dc` does `memcpy(0x2000f038, 0x08020000, 72)` — the first 72 bytes of this artifact are copied verbatim to RAM `0x2000f038` at boot/re-init. Magic gates: `"cali"` (byte `+3 == 'i'`) selects the standard path; `"cal1"` (`+3 == '1'`) loads an alternate set of floats. Callers include the transport dispatch and re-init `0x080479dc` itself; the window-`0xc1` length reader `0x0803895c` returns `[0x08020004]` = 176.

**The three "opaque" u32s are the cubic LUT coefficients.** The 128-entry u16 calibration LUT at CCM `0x10003d40`–`0x10003e3f` is built by `0x080479dc` as `entry[i] = u16(min(8.0*(a·i³ + b·i² + c·i), ~131068))` else `0xFFFE`, with `a`/`b`/`c` = the f32 values at blob `+0x08`/`+0x0c`/`+0x10`. Their tiny magnitudes (1.5e-08, -6.9e-06, 0.027) are exactly what cubic coefficients over a 0–127 index need — they are not identifiers or hashes. LUT construction is gated by register-file byte `+0x2a` and sets `+0x6c = 3`.

**LUT semantics**: reader `0x0804793a` (via dispatcher `0x080478e4`) maps an input u16 ≤127 through the LUT, else evaluates the cubic directly — raw capacitive/force magnitude → calibrated units, consumed by ~20 call sites across the contact pipeline pre-thresholding. A secondary per-pixel correction table at blob `+0x44` is read by `0x08047980` (called once from the contact-classification pixel loop).

**The eight floats** at `+0x14`–`0x30` feed register-file fields (`+0x1e` rate divisor, `+0x35`/`+0x36`/`+0x38`/`+0x3a`/`+0x3c`/`+0x4a`) and scale factors; the `"cal1"` path additionally loads floats at blob `+0x24`/`+0x30`/`+0x34`/`+0x38`. Their per-parameter physical meaning is still tentative, but they are confirmed live pipeline inputs, not decoration.

The length field (176) is inconsistent with the 52 populated bytes: either the blob format reserves room for additional per-unit content this device never received (for example per-row/per-column correction tables — 176 − 52 = 124 bytes would hold 31 further floats), or the length describes a fixed record capacity rather than the used content. The dynamic read length uses exactly this field, so a host reading `0xc1` receives 176 bytes, of which 124 are `0xff`. Note the loader only consumes the first 72 bytes, so bytes `0x48`–`0xaf` are currently unread by known code.

## Open questions

1. Is the 124-byte tail ever populated on other units? On this device it is erased; the only proven past-`0x48` consumer is the `+0x44` window pointer (absent here). Whether factory provisioning fills it on other units is a multi-unit hardware question.
