# Sensel device, protocol, and API documentation

This directory compiles the documentation relevant to the Sensel pressure sensor devices and the API implemented by this repository.

## Contents

### Using the API

- [api.md](api.md) — how the sensor works (sensels, force image, contacts, polling) and how to use the API
- [api_adv.md](api_adv.md) — advanced API topics
- [sensel.md](sensel.md) — API reference for `sensel.h`
- [sensel_decompress.md](sensel_decompress.md) — API reference for `sensel_decompress.h`

### The device

- [morph.md](morph.md) — the Sensel Morph hardware reference: dimensions, USB/MIDI operation, LEDs, developer cable

### Under the hood (not covered by Sensel's original documentation)

- [protocol.md](protocol.md) — the USB wire protocol: device enumeration, serial register framing, variable-size transfers, frame structure, contact packet fields, and pressure/label compression
- [app.md](app.md) — how the official SenselApp talks to the device: normal register use, overlay flash operations, firmware/BLE update flows, and proven negative results
- [registers.md](registers.md) — the consolidated register reference: every known register from the official API, the Liberation project, and the SenselApp, including the dangerous flash/DFU regions
- [overlays.md](overlays.md) — the overlay flash format: how the SenselApp stores overlay configurations in device flash
- [firmware.md](firmware.md) — the firmware update process: distribution channels, the `.sensel` file, the flash write sequence, and the Nordic BLE module DFU; image-specific detail is in `../firmware/`
- [hardware.md](hardware.md) — internal hardware identification: STM32F3 identification, the pressure-matrix interface, and the Nordic BLE module (USART2 wire protocol decoded)
- [bluetooth.md](bluetooth.md) — the host-visible BLE protocol: advertising, GATT layout, the decoded touch-data notify stream, and what the host→device path does (not) do
- [notes.md](notes.md) — device and firmware behavior notes: contact geometry nuances (one-frame-stale ellipses, coordinate scale conventions), force-image units, serial transport quirks, soft-reset timing, streaming-state recovery

## Sources and license

The API guides and API references (`api.md`, `api_adv.md`) originate from Sensel's documentation repository [github.com/sensel/morph-docs](https://github.com/sensel/morph-docs) and are redistributed here under the MIT license, like the rest of this repository; `morph.md` is a reduced rewrite of the upstream end-user guide, kept to developer-relevant hardware facts. The API references (`sensel.md`, `sensel_decompress.md`) were converted to Markdown from the headerdoc HTML published there.

The wire-protocol document (`protocol.md`) originates from the MIT-licensed [Sensel-Morph-Liberation](https://github.com/GolanLevin/Sensel-Morph-Liberation) project by Golan Levin; the contact-geometry facts in `notes.md` were first documented there as well. Both are included because they document device information that Sensel's original documentation does not cover.

## Related independent projects

- [Sensel-Morph-Liberation](https://github.com/GolanLevin/Sensel-Morph-Liberation) (Golan Levin, MIT) — open reimplementation of the pressure/label decompression that Sensel shipped only as closed binaries, plus the wire-protocol documentation `protocol.md` is based on.
- [senseless](https://github.com/tymcode/senseless) (MIT) — modern macOS support: a universal (arm64 + x86_64) `libSensel` build, a CoreMIDI MPE controller, and hardware-verified overlay-map flashing tools. **This repository's open force decompressor is vendored from senseless** (verified bit-exact against Sensel's binary) (`map-flash`/`backup`/`restore`/`clear`) implementing the format in `overlays.md`. Also ships `senselapp-fix`, a script repairing the broken code signature of Sensel's last SenselApp installer (which current macOS refuses to open), with the original installer available through the Internet Archive.
