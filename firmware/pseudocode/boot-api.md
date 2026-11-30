# Boot update-mode API layer — pseudocode

Curated pseudo-C of the boot image's own runtime: vector/init,
cooperative main loop, the shared register protocol over USART1+USB,
the utility API layer (TLV parser, buffer ops), DMA/UART/SPI drivers,
and the GPIO init-table mechanism. Source evidence:
[`../boot-code-map.md`](../analysis/boot-code-map.md) master map + serial/UART/SPI
section, [`../boot-factory.md`](../boot-factory.md)
[`../boot-update-state-machine.md`](../analysis/boot-update-state-machine.md)
[`../../sensel-docs/registers.md`](../../sensel-docs/registers.md)
All addresses are `boot:` (image base `0x08000000`, 128 KB window).

## Startup & runtime shape

```c
// boot is a self-contained update-mode firmware, not a trampoline [confirmed]
// vector table at flash base: SP 0x2000fff8, reset 0x0801a7f5
// early init → heap/stack setup → cooperative scheduler
//   task 0x0801286c called each iteration by scheduler tail 0x080190e4
// main-loop iteration does, in order [confirmed]:
void main_task(void) {
    usart1_pump();          // 0x08014a60 — parse host frames → dispatcher
    hall_poll();            // 0x080195ac — SPI3 expander overlay sig
    task_0x080127c8();      // auxiliary task
    // …scheduler continues to other registered tasks [strong]
}
```

## Shared register protocol (both transports)

```c
// TWO transports feed ONE dispatcher — same command set as app [confirmed]:
//   USB device path: EP data callbacks → register handler 0x08018718
//   USART1 path:     usart1_pump parses {flag&0x7f, opcode, len}
//                    frames → tail-calls shared dispatcher 0x080141ac
// opcode space = register addresses (incl. 0xf2 hall, 0xf5/0xf7/0xf9/0xfb
// BLE ops, 0xc9 RDP, 0xb9 BLE serial)
// param checksum = low 8 bits of parameter-byte sum [confirmed]
// payload chunks are length-framed: u16 LE uses low 15 bits as payload
//   length + 1 consumed-but-unvalidated trailing byte; bit15 = continuation
//   marker only for open-ended zero-length writes [confirmed]
// write-engine entry 0x08014454 specials (before table work):
//   0xc8 → reply 05+reg, TX flush, delay, AIRCR reset via 0x08013058
//          — the commit-reset ending a firmware update [confirmed]
//   0xc9 → RDP arm (0xbb/0xaa halfword at 0x1ffff800) [confirmed]
// register file: 146-entry template 0x0801e5b4, bounds tables
//   0x0801e550/0x0801e581, dispatch tables in RAM 0x200003dc/0x200003f8
// metadata decoder 0x08013d50–0x08013d8a unpacks the same u32
//   bitfield layout as the app: bits 0–3 = class, 4–5 = valoff,
//   6–7 = size/type, 8–15 = file offset, 16–23 = extra [confirmed]
//   template classes {0: 91, 2: 52, 3: 3} — subset of app lanes
```

## Utility API layer (`0x0800afa0`–`0x0800c000`)

```c
// the boot image's internal service library — ~120 external bl into it
// [confirmed]; consumed by protocol handlers, not by host directly:
void *tlv_parse(...)        { /* 0x0800b6b0 — TLV/record parser,
                                 27 callers, error 0x3ed */ }
void  buf_ops(...)          { /* 0x0800b452 — bounds-checked buffer ops */ }
int   bit_reader(...)       { /* bit-reader helper */ }
void  api_helper(...)       { /* 0x0800afa0 — 28 callers */ }
// residual frags 0x0800b9a3 / 0x0800bc4a are code tails [confirmed]
```

## DMA + UART/SPI + board drivers (`0x08013000`–`0x08016000`)

```c
void dma_request_map(...)   { /* 0x08014c88 — DMA1 0x4002006c/0x40020044,
                                 DMA2 0x4002041c channel routing */ }
void gpio_init_core(...)    { /* 0x0801363c–0x08013706 + HAL wrappers
                                 0x0801c6f0/0x0801c77a */ }
// USART1_Init 0x08015840 unconditional @115200; USART1 IRQ37 →
// 0x080159d4 vectored ring-service (base 0x40013800) [confirmed]
// USART2 IRQ38 → 0x08015aac (BLE module link, base 0x40004400);
// USART3 IRQ39 → default = dead [confirmed]
// EXTI15_10 IRQ40 → 0x08019628 sets flag 0x20000590 (expander change)
// SPI3 IRQ51 → 0x08015460 live: hall-expander overlay signature
//   (base 0x40003c00); SPI2 IRQ36 → default = dead vector [confirmed]
// TIM2 IRQ28 → 0x08012da4, TIM3 IRQ29 → 0x08014958,
// TIM4 IRQ30 → 0x080191e8 — all vectored [confirmed]
// aeabi trampolines for libgcc-style helpers [confirmed]
```

## Overlay/hall poll (`0x080195ac`)

```c
void hall_poll(void) {                       // [confirmed]
    // SPI3 channel abstraction 0x080151dc/0x08015254
    // reads MCP23S17 dev 0x27 regs 0x12/0x13 = GPIOA/GPIOB
    u16 v = gpioa | (gpiob << 8);            // instruction-identical
                                             // to app 0xf2 hook
    // called every main-loop iteration AND as dispatcher opcode 0xf2
}
void hall_init(void) {                       // 0x080195e0 [confirmed]
    // dev-0x27 config regs (IOCON/GPPU-style: 0xffff inputs, 0x4848)
}
```

## USB device stack (`0x08016000`–`0x0801a000`)

```c
// class-request router 0x08019d10 — interface × bmRequestType × bRequest
//   × wValue → handler pool 0x08019f35–0x0801a249 [confirmed]
// EP data callbacks 0x08019f04–0x0801a060 [confirmed]
// 146-entry register file; register handler 0x08018718 [confirmed]
// class implementations 0x0801a000–0x0801e000: EP init 0x0801a0a4–
//   0x0801a208, iSerial generator 0x0801a2d8 (chip-UID), handler pool
//   0x0801a277–0x0801a3b4, device-state accessor 0x0801d06a [confirmed]
// descriptors: byte-identical device desc to app; 6-interface config
//   (CDC VCP + HID mouse/consumer + USB-MIDI + 2 vendor HID);
//   descriptor bank 0x0801ed10–0x0801f700 [confirmed]
```

## Data tables consumed by the API layer

```c
// 0x0801e000–0x0801e258  peripheral config records + register bounds
// 0x0801e258–0x0801e552  peripheral records (ADC12/34, GPIOC) —
//                        manually decoded, sits in unresolved class
// 0x0801e552–0x0801e9b4  record-array tail — structured constant
//                        records (u16/u32-stride data), not code;
//                        frag 0x0801e965 (940 B) is record data whose
//                        0.68 Thumb decode was coincidental [confirmed];
//                        six record frags likewise data
// 0x0801e9b4–0x0801ed0c  GPIO pin-init tables A/B — 12-B records
//                        {port, pin, mode, cfg=GPIOx_MODER image};
//                        A = board power-mgmt, B = app pins + boot PF9
// 0x0801f42c–0x0801f44c  AES-256-ECB key abd088f5…4ead → RAM 0x2000018c
//                        (see crypto-flash-windows.md)
```

## Dead code — excluded from this spec

- `0x08007000`–`0x0800adff` dead crypto cluster (SHA-256 module,
  HMAC-style wrappers) — zero external reachability, proven dead
- `0x08004968`–`0x08007000` dead firmware-auth island (CMAC-style
  module; sole caller is the dead cluster)
- `0x0800adff`–`0x0800afa0` unclassified gap — one 205 B frag, no
  inbound found
- `0x08010000`–`0x08011000` internally-wired function island —
  zero vectors/xrefs from outside [confirmed dead]

## Gaps

- Exact task/scheduler registration order and full task table —
  cooperative loop confirmed, scheduler internals only partially
  decoded [unknown].
- BLE link stack on boot — wire parity confirmed; handshake timing
  differences vs app pump not compared instruction-level [strong].
