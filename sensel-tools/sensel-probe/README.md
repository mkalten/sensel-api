# sensel-probe

Hardware diagnostic helper for the firmware-analysis open questions. It
only uses the public libSensel API: register reads plus documented u8 hook
writes (`0xf4` speaker test, `0x68` haptics trigger). Nothing persists —
no flash windows, no reset registers, no serial-block changes.

## Commands

```sh
sensel-probe info                     # serial, firmware, sensor, battery, 0xf2 signature
sensel-probe sig [--once] [--interval MS] [--duration S]
                                      # stream reg 0xf2 overlay signature (~50 ms default)
sensel-probe speaker [--duration MS] [--interval MS]
sensel-probe haptics [--duration MS] [--interval MS]
```

## Crumb tests

### Overlay-ID medium (hall vs contact straps)

1. `sensel-probe info` — record the baseline `0xf2` signature.
2. `sensel-probe sig --once` with each overlay seated, removed, and
   half-seated — build the signature table (matches mode-descriptor
   signatures: QWERTY `0x0238`, DVORAK `0x2238`, AZERTY `0x1238`, …).
3. `sensel-probe sig` (continuous) while slowly moving a small magnet
   around the overlay edges and beneath the device.
   - Bits flip near the magnet → **hall switches**.
   - Signature only changes on mechanical flex/seating → **contact straps**.

### Piezo presence on PB6

1. `sensel-probe speaker` (3 s of `0xf4` writes) while listening at the
   surface for a ~1 kHz tone/burst.
2. `sensel-probe haptics`, or simply touch the surface — the PB6 pulse
   generator fires autonomously on ordinary touch events.
3. Audible output → piezo populated; silence is inconclusive (may be
   unconnected or too quiet).
