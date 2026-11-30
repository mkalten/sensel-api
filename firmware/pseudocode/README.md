# Pseudocode specifications

Curated pseudo-C representations of the firmware's documented
semantics — the "how it works" layer distilled from the evidence docs.
These are **interpretation artifacts**: every load-bearing claim
carries an evidence address and a confidence tag; the linked analysis
docs remain the source of truth.

## Format conventions

- C-like pseudocode: early returns, `switch`/`if`, structs where the
  layout is proven. Not compilable — names express intent, addresses
  express evidence.
- Evidence comments: `// 0x08038abc` cites the boot/app instruction
  address establishing the claim. `// app:` / `// boot:` prefixes used
  where the image matters.
- Confidence tags per [`../conventions.md`](../analysis/conventions.md)
  `[confirmed]` / `[strong]` / `[inferred]` / `[unknown]`.
- Constants use real values (`0xcafefeed`, register numbers); fields
  whose role is unproven are marked `/* unknown */`.
- Each doc ends with a **Gaps** section listing what static analysis
  could not resolve.

## Index

| doc | scope | source evidence |
|---|---|---|
| [update-state-machine.md](update-state-machine.md) | boot/factory chain-boot decision, `0xc0`/`0xc8`/`0xc4`/`0xc9`/`0xed` register flows, AES+flash pipeline, header layout | [boot-update-state-machine.md](../analysis/boot-update-state-machine.md) [boot-code-map.md](../analysis/boot-code-map.md) |
| [register-protocol.md](register-protocol.md) | 256-entry dispatch, read/write engines, register file, special-register hooks, window map | [architecture.md](../analysis/architecture.md) code maps, journal |
| [serial-usb-transport.md](serial-usb-transport.md) | Dev Port framing, opcode dispatch, chunked window protocols, USB composite/EP routing, BLE mirror | [architecture.md](../analysis/architecture.md) [usb-descriptors.md](../analysis/usb-descriptors.md) sensel-docs/protocol.md |
| [sensor-pipeline.md](sensor-pipeline.md) | scan clock → ADC → matrix → contact pipeline → position solver → serializers | [sensor-pipeline.md](../analysis/sensor-pipeline.md) |
| [overlay-engine.md](overlay-engine.md) | mode descriptor table, auto-detect, map commit, `.senselmap` parsers, type dispatchers | [overlay-engine.md](../analysis/overlay-engine.md) |
| [crypto-flash-windows.md](crypto-flash-windows.md) | AES-256-ECB usage, `0xc1`/`0xc4`/`0xc7`/`0xca` window semantics, dead crypto inventory | [boot-factory.md](../boot-factory.md) [flash-inventory.md](../analysis/flash-inventory.md) |
| [ble-link.md](ble-link.md) | USART2 framed BLE-module protocol, claim/handshake state machine, live data mirror, Nordic DFU tunnel | [hardware.md](../../sensel-docs/hardware.md) BLE section, [registers.md](../../sensel-docs/registers.md) BLE family, [bluetooth.md](../../sensel-docs/bluetooth.md) journal |
| [boot-api.md](boot-api.md) | boot image startup/scheduler, shared register protocol (USART1+USB), utility API layer, DMA/UART/SPI drivers, descriptor/record tables | [boot-code-map.md](../analysis/boot-code-map.md) [boot-factory.md](../boot-factory.md) [boot-update-state-machine.md](../analysis/boot-update-state-machine.md) |

## Maintenance

Hand-curated. When analysis findings change, update the affected spec
in the same commit as the evidence doc — the spec must never claim
more than its source. Bulk machine decompilation (`r2 pdc`) is
deliberately not part of this layer; if a reference decompile is ever
needed it can be generated on demand without committing output.
