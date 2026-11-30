# Sensel Morph Hardware Identification

This document collects what the device firmware shows about the Morph's internal hardware. It is intentionally separate from the firmware-update process in [firmware.md](firmware.md) and from per-image documentation in `../firmware/`.

## Main microcontroller — STM32F3 series, most likely STM32F303xE

**The MCU is an STM32F3.** Confidence is high (~0.9) for the family and strong for the specific part class; the exact marketing part number is not provable from firmware.

### Family-level proof: F1/F3 flash peripheral (rules out L4/G4/F4)

The flash helper library in both images uses the **F1/F3 FPEC register layout** at flash interface base `0x40022000` (boot file offsets cited; the application carries the same library):

| evidence | boot file offset | F1/F3 layout | L4 layout (contradicted) |
|---|---|---|---|
| unlock keys `0x45670123`/`0xcdef89ab` written to `[+0x04]` | `0x1c520` | KEYR at `+0x04` | KEYR at `+0x08` |
| same keys written to `[+0x08]` for option unlock | `0x1c54c` | OPTKEYR at `+0x08` | OPTKEYR at `+0x0c` |
| status clear written to `[+0x0c]` | `0x1c59c` | SR at `+0x0c` | SR at `+0x10` |
| control register manipulated at `[+0x10]` | throughout | CR at `+0x10` | CR at `+0x14` |
| LOCK is bit 7 (`orr #0x80`) | `0x1c53c` | LOCK bit 7 | LOCK bit 31 |
| option-write-enable is bit 9 (`0x200`, OPTWRE) | `0x1c54c`/`0x1c568` | OPTWRE bit 9 | no such bit (OPTLOCK bit 30/31 scheme) |
| page erase writes target address to `[+0x14]` | `0x1c6b4` | FLASH_AR at `+0x14` | **no AR register exists** (PNB bitfield in CR instead) |
| erase sequence `CR|=PER; AR=addr; CR|=STRT(0x40); wait; clear PER` | `0x1c6b4` | canonical F1/F3 sequence | different sequence |
| programming is halfword-based (`strh` low then high) | `0x1c664` | halfword programming | doubleword programming |
| error/option flags read at `[+0x1c]` | `0x1c588` | OBR at `+0x1c` | no OBR (OPTR at `+0x20`) |

Under a real L4 die this code would brick on the first erase: the keys would land in the wrong registers and the LOCK write would target a read-only status register. The layout match to F1/F3 is exact and complete.

### F3 rather than F1

- **FLASH_CR bit 13** (`orr #0x2000` at boot file `0x1c578`, executed after successful option-byte programming) is **OBL_LAUNCH/FORCE_OPTLOAD**, which the F1 flash controller does not have. This is the strongest single F3-over-F1 discriminator in the image.
- GPIO banks are in the `0x48000000` range (AHB2). F1 GPIOs are APB2 devices at `0x40010800`+.
- The images use FPv4-SP floating-point instructions (`vldr`/`vmla.f32`-class encodings), requiring Cortex-M4F; F1 is Cortex-M3. (Note: `movw`/`movt` alone would not discriminate — they exist on ARMv7-M generally — but the FPU encodings do.)

F0/L0 are excluded by the Cortex-M4F instruction set; L4/G4 by the FPEC layout above. Within mainstream STM32 families this leaves **only STM32F3**.

### Part-class estimate: STM32F303xE

- 512KB flash was readable on the validation device, and firmware references extend to `0x08070000`+ — consistent with the xE (512KB) density.
- Initial stack pointer `0x2000fff8` implies 64KB contiguous SRAM at `0x20000000` — the F303xE SRAM1 size (the part also has 16KB CCM at `0x10000000`, not obviously used).
- Flash pages are 2KB (`0x800`) throughout — matching the boot programmer's page size and the high-density F3 organization (low/medium-density F1/F3 use 1KB pages).
- USB device FS peripheral present (see below), touch-sensing controller available in the family, and the `0x50000x00` constant cluster fits the F303's **quad-ADC** die (F302xE has only two ADCs).
- STM32F398xx is a marketing sibling that firmware cannot distinguish from F303xE; treat the exact part as F303xE-class.

This also explains a boot-chain detail: the system-memory recovery path branches through `0x1fffd804` — `0x1fffd800` is the **STM32F3** system-memory base, not the L4 `0x1fff0000`.

Sensel's discontinuation notice blames "the unavailability of what was once a widely available microprocessor", consistent with a mainstream mature part such as the F303.

## USB — device-only peripheral at `0x40005c00` (not OTG)

The constant cluster `0x40005c40`/`0x40005c44`/`0x40005c50` is the **STM32F1/F3-style USB device full-speed peripheral** register block:

| address | register |
|---|---|
| `0x40005c00`–`0x40005c1c` | EP0R–EP7R endpoint registers |
| `0x40005c40` | USB_CNTR |
| `0x40005c44` | USB_ISTR |
| `0x40005c48` | USB_FNR |
| `0x40005c4c` | USB_DADDR |
| `0x40005c50` | USB_BTABLE |

Under the F3 peripheral map these addresses sit inside the USB device block, not I2C3. Correspondingly, there is **no USB OTG** in this device: constants in the `0x50000000` range attributed to "USB OTG FS" are almost certainly the ADC array instead (see below). The UTF-16LE `STM32` string in the USB descriptor area is family-agnostic boilerplate.

The packet memory area sits at **`0x40006000` (USB_PMA)**: 16-bit-accessed, organised as buffer descriptors of 8-byte stride composed from the BTABLE register. Firmware accessor helpers (application addresses `0x08050c70`–`0x08050d2a`) implement 16-bit get/set with index*8 addressing; the write path applies a nonlinear code transform on one field and the read path masks to the low 10 bits — consistent with endpoint payload-window encoding rather than raw PMA words.

The compiled-in USB descriptor bank lives at flash `0x0805a6cc`–`0x0805ab9d` (249-byte config descriptor declaring all 7 interfaces + endpoints, string table naming every interface) plus the 999-byte PTP HID report descriptor at `0x08058088`–`0x0805846f` — **four** live HID report descriptors in total (trackpad 236 B `0x0805a73c`, digitizer 355 B `0x0805a568`, PTP 999 B `0x08058088`, gamepad 48 B `0x0805a874`) covering report IDs {1–9, 0xd}; class-ops/endpoint callback tables at `0x0805bf00`–`0x0805c29c` (`.data`, copied to RAM at boot). iSerial is **not** in flash — it is a runtime-generated RAM string at `0x200011f0`, which is why USB enumeration never exposes the `snv1` serial (that lives only in the `0xc2` window). Full decode: `../firmware/analysis/usb-descriptors.md`.

## Pressure-matrix interface — ADC-driven polled scan (firmware-proven)

The pressure matrix is scanned by **four ADCs polled synchronously** (CDR reads, no DMA) under a TIM2 pacer at **~123 Hz** frame updates with a ~1 MHz free-running counter timebase. The analog front end is muxed: **GPIOE provides 16 column pins** and **GPIOD.ODR[12:8] carries a 5-bit row-mux code** (≤32 rows per page). The raw output is a **column-major u16 matrix** (row stride 95 u16) at `*0x200038b8`.

Matrix geometry is runtime-selected from a 12-byte-per-mode table at flash `0x08057528` (three records): **53×93** full-resolution for keyboard/trackpad modes (SCAN_DETAIL=0), **27×47** default (detail 1), **14×24** for MIDI_DRUMS (detail 2). The per-mode default comes from descriptor byte `+0x19`; live changes go through register `0x23` `SCAN_DETAIL_CONTROL` (host-clamped to 0–2).

No TSC register references have been found anywhere in the image. TSC shares `EXTI2_TSC_IRQn` (IRQ8) with EXTI line 2; handler `0x0803a4ed` decodes as a pure EXTI2 power-button (PF2) debounce — pending-clear helpers, GPIOF IDR bit-2 read, timestamp-delta debounce, flag `0x200013ce` — with no TSC register sequence. **TSC is unused** [FW]. Bit-banged GPIO scanning in combination with the ADCs also remains possible.

### Peripheral inventory (firmware survey)

A systematic scan of MMIO constants across both images yields:

**Confirmed in firmware code (both images unless noted):**

| peripheral | base | notes |
|---|---|---|
| RCC | `0x40021000` | clock init region mapped (HSE/HSI conditional branches) |
| FLASH interface | `0x40022000` | FPEC library, both images |
| DMA1 / DMA2 | `0x40020000` / `0x40020400` | DMA1 ch4–7 serve I2C/USART pairs; **DMA2 proven unused** (all vectors stubbed) |
| EXTI / SYSCFG | `0x40010400` / `0x40010000` | both images |
| USART1 | `0x40013800` | host/sensor serial link (PA9/PA10, 600B ring, DMA ch4/5) |
| USART2 | `0x40004400` | **BLE module link** (PD5/PD6+RTS/CTS, 144B ring, DMA ch6/7) |
| USART3 / UART4 / UART5 | `0x40004800` / `0x40004c00` / `0x40005000` | unused (dead constants only) |
| USB device FS + PMA | `0x40005c00` / `0x40006000` | most-accessed block; ST USB-FS-Device stack |
| TIM1 / TIM6 | `0x40012c00` / `0x40001000` | both images |
| TIM4 / TIM7 / TIM8 | `0x40000800` / `0x40001400` / `0x40013400` | app: button debounce, command pump, speaker-test PWM |
| ADC array | `0x50000000`–`0x500007ff` | matrix scan (polled CDR) + battery/self-test channels; app uses movw/movt construction |
| I2C1 | `0x40005400` | accelerometer `0x18` + AFE scan; polled, no IRQ |
| SPI3 | `0x40003c00` | three MCP23S17-class GPIO expanders (I2C-style framing, CS=PA15): dev `0x20`/`0x25` = self-test row/col strobes; dev `0x27` = overlay-ID signature bank (16 digital inputs, change-interrupt → PF10/EXTI10) |
| TIM2 | `0x40000000` | scan pacer — ~123 Hz frame update IRQ (IRQ28), ~1 MHz CNT timebase; pointer-mediated, invisible to constant scan |

**Boot-image only:** UART5, CRC, TIM3/15/16, GPIOB–GPIOF — consistent with boot's own driver needs (UART console, flash, self-test). (TIM4/TIM7/TIM8 are used by *both* images — see the app column above.)

**Accelerometer — ST LIS2DH12/LIS3DH family (strong inference).** On I2C1 (`0x40005400`), 7-bit address `0x18`: WHO_AM_I (`0x0f`) is read but never validated; `CTRL_REG1` (`0x20`) ← `0x67` (all axes, ~200 Hz ODR); 6-byte auto-increment burst from `0x28` (accel only, no gyro). Firmware uses hand-rolled polled I2C — no DMA, no IRQ. Sampling is demand-driven: on frame ticks when register `0x24` bit3 enables it, and on host reads of accel registers `0x60`/`0x62`/`0x64`, with a 90° axis remap (host X = −sensor Y, host Y = sensor X). Identity rests on the register protocol; the exact ST part (LIS2DH12 vs LIS3DH) is not firmware-distinguishable.

**LEDs — 27-channel strip on I2C1.** The overlay engine writes a 24-byte intensity buffer (`0x2000c3dc`); a change-detector diffs it and calls a per-channel setter (channels 0–26) that applies a calibration table and issues a 2-byte write to **LED driver ICs at I2C1 addresses `0x32`+n** — the same bus as the accelerometer. Register `0x80` writes land directly in the strip buffer. Runs even with no host attached.

**Haptics / speaker — no audio engine, but actuator output paths exist and fire autonomously; piezo output CONFIRMED on hardware.** There is no DAC, I2S, or codec in either image. GPIOB **PB6** is configured push-pull, no-pull, idle-low at boot (via the GPIO pin-descriptor table at flash `0x08058470` — three 12-byte `{port, cfg, mask, pin, af}` records covering PB6/piezo, PD13, and PF10/AF5 for the overlay-ID poll) and is pulsed by `0x08043074` (1 ms clicks, double-click, 2.5 kHz burst via BSRR/BRR + SysTick delays) from ~70 sites across the keyboard, type-4, gamepad, and PTP emitters — i.e. on ordinary touch/key events, not only via host registers (`0x66` speaker-trigger → PB6 pulse burst, `0x68` haptics-trigger timestamp latch, `0x6e` no-op, `0xf4` speaker-test → TIM8_CH1 PWM). On device `SM01172411850` (fw 0.19.216) writing `0xf4` produces an audible high-pitched tone and `0x66`=1 produces faint high-pitched PB6 clicks — a physical piezo/buzzer is populated and both actuator paths are live-verified. Helper `0x0804313c` decodes as arm/disarm: **nonzero value → start TIM8 PWM; write `0` → disable path** (`0x08039734` + pin restore) — the tone latches until a zero write, which is why repeated pulses sound continuous.

**Overlay-ID sensor & power button.** The "I2C device `0x27`" is actually **SPI3** with I2C-style register framing and manual chip-select — a GPIO expander. Dev `0x27` is a dedicated **16-bit digital ID bank**: all inputs, polarity-inverted, change-interrupt on every pin (INT→PF10/EXTI10). Its GPIOA/B state lands in host register `0xf2` (`HALL_EFFECT_STATUS`) as `GPIOA | GPIOB<<8` and drives overlay auto-detection — edge-triggered, not polled, with no pull-ups configured (lines externally driven). **Live-verified** on `SM01172411850` (fw 0.19.216): bare surface reads `0x0000`; seating the Inventors overlay changes `0xf2` to **`0x3801`** — family `0x38` matching the keyboard-mode family byte, member `0x01` — confirming the signature is electronically driven by the overlay and edge-detected. Removal shows discrete per-bit drop-out as the overlay's magnets separate from sensors one at a time. **Magnet test decisive**: with no overlay seated, sweeping an external magnet along the edges toggles individual bits in sequence — the array is **magnetically actuated (hall sensors)**, matching the `HALL_EFFECT_STATUS` name; overlays carry layout-specific magnets and the signature is the triggered-sensor bitmask. Position-mapped by directional swipes: **two rows** — top edge has 12 dense sensors spanning the full width (`A0`–`A7`,`B0`–`B3`), bottom edge has 4 sparse ones (`B4`,`B6`,`B7`,`B5`) clustered under top-row positions A1–B2 where overlay tails/magnets typically land. The power button is GPIOF PF2 with EXTI2 and a TIM4-based ~500 ms debounce → register `0x72`.

**Battery — no PMIC.** Battery voltage is measured by the ADC through a GPIO-switched divider on PC12, using the VREFINT-ratio method (channel 18 calibration at `0x1ffff7ba`), converted to mV + a piecewise Li-ion percentage → registers `0x70`/`0x71`/`0xf0`. Charge state is a passive GPIO sense (PF6) with charge-enable on PC14. There is no charger IC, no `PWR` usage, no suspend/ship-mode, and **no temperature sensor** (the "voltage/temperature pairs" are self-test row/column float/ground millivolt readings via the expander, registers `0xf5`–`0xfb`).

**No peripheral rows found in either image:** SPI1/SPI2/SPI4, I2C2/I2C3 (`0x40007800`), TSC, CAN1, PWR, DAC1/DAC2, RTC, WWDG/IWDG, I2S2/I2S3, TIM17, HRTIM, GPIOA/G/H, CRYP, and the core `0xe000…` block (outside scan scope). (TIM2 *is* used — it paces the scan at `0x40000000` via computed access; DMA2 is likewise proven unused from the vector table rather than constant absence. I2C2 is confirmed unused — the app's only I2C bus is I2C1.)

Caveat: GPIO and USB register accesses are largely computed/struct-mediated and invisible to immediate-constant capture, so "no rows" is coverage-qualified negative evidence, not proof of absence — it does, however, make genuine absence (I2C3, SPI1/2/4, CAN, DAC, TSC) the parsimonious reading for this device class.

## BLE module — Nordic nRF51822

**Working assumption: Nordic nRF51822.** The Morph's BLE module was never productized and is normally dormant, but the SenselApp update implementation is the *legacy* Nordic serial DFU protocol. The nRF52 generation uses a different secure-DFU protocol, so the chip is nRF51-era.

The init-packet template embedded in SenselApp:

```
00 00 00 00 ff ff 01 00 01 00 00 00 01 00 fe ff 00 00 00 00
```

carries classic legacy-DFU fields: device type/revision zeroed, app version `0xffff` wildcard, and a one-entry SoftDevice requirement list accepting `0xfffe` — the SoftDevice S110-era/BLE 4.0 format, matching the product's advertised Bluetooth 4.0 LE. The UART transport with SLIP framing and CRC-16-CCITT is the Nordic SDK 6/7-era serial DFU. The host-visible `0xb5`–`0xbb` register family is the BLE control/update surface.

**Firmware-verified USART2 link** (`0x40004400`, PD5/PD6 TX/RX + PD3/PD4 CTS/RTS, 115200 8N1, IRQ38, DMA ch6 RX into a 144-byte ring / ch7 TX; the USART2 IRQ only clears error flags — all protocol work is polled): the module speaks a proprietary framed register protocol, not AT/HCI/SLIP. Verified wire primitives: query `0x81 <reg>` (helper `0x08038420`, used for `0xb0`/`0xb1`/`0xb9` reads), framed write `{0x01, 0xb2, cmd, len, payload…, 0x00}` (`0x080383e0`), framed write `{0x01, cmd, len, payload…, tail}` (`0x08038444`, used by the `0xb3` passthrough), and a raw byte-at-a-time payload tunnel `0x08038398` used by `0xb6`/`0xb9` writes. Reply sizes: `0xb0`/`0xb1` version reads return 1 byte; `0xb9` `BLE_ADVERTISING_SERIAL` read returns **4 bytes** (a serial, not a single byte); `0xb6` DFU writes get a 6-byte module reply forwarded verbatim into the host response (matches SenselApp's `response6` SLIP decode). `0xb5` `BLE_DFU` emits **no UART frame** — it tail-calls a GPIO strobe (`0x0803861c`, PD2 via GPIOD `0x48000c00`, ~300 ms) that resets/enters the module's DFU mode.

**The link is not DFU-only — firmware streams live sensor data to the module.** All four `0x080383e0` call sites are gated by BLE claim flag `0x200013c1` (read via `0x0803836c`): cmd=1 pushes an 8-byte HID report staging buffer from `0x200013d4`; cmd=2 pushes a 19-byte USB HID EP3 report buffer from `0x2000c6fc`; cmd=3 drains the USB-MIDI IN ring `0x2000c5dc` (192 B, EP `0x84`) in ≤64-byte chunks — i.e. the BLE module receives a byte-mirror of the HID report and the entire MIDI output stream (the "BLE mirror" leg alongside USB HID and USB-MIDI). Module→host `{0x01,0xb2,…}` frames are parsed by the shared transport dispatcher `0x0802ff8c` as ordinary host writes to register `0xb2` (`BLE_EVENT`) — no separate parser exists or is needed. The flag is set on successful `0xb3` writes (`0x08038378`) and cleared by a PD2-pulse reset path (`0x08045974`, event `0x4a`). TIM7 IRQ `0x080386b0` runs an autonomous handshake: emits `0xb3` pair frames when unclaimed, polls `0x81` status expecting reply byte `2` (→ `0x200013c3` ready flag), and pulses the module-reset GPIO after ~30 failed polls; BLE state drives the LED strip via `0x08039f58`/`0x08039f34`/`0x08039ef8`. USART1 is the host/sensor serial link (600-byte ring); USART3/UART4/UART5 are dead. The nRF51822 identity stays inferred: a dedicated flow-controlled UART plus a coprocessor-style framed protocol fits, and the DFU tunnel is consistent with an nRF51-era module, but no string or ID in the firmware names the part.

**Live GATT census** (device `SM01172411850`, fw 0.19.216, untethered, via `sensel-tools/sensel-ble`): advertises as `Morph-1850` with service UUIDs `0x1812` (HID) + `0x0e5a`, no manufacturer data. GATT exposes only two services: `0x180a` Device Information (Manufacturer Name = "Sensel"; PnP ID `02 2f 2c 04 00 03 00` → VID `0x2c2f`, **not a SIG-registered company ID — self-assigned**) and vendor service `03b80e5a-ede8-4b33-a751-6ce34ec4c700` (the `0e5a` in its first bytes explains the advertised UUID) with a UART-style characteristic pair sharing UUID `7772e5db-3868-4112-a1a9-f2669d106bf3` — handle 15 read+notify, handle 18 write. **`0x1812` is advertised but no HID service exists in GATT** — advertising-only, presumably for OS HID treatment; macOS indeed auto-connects it as a generic HID device (mouse icon, no mouse reports). Notify subscription requires a bonded link (CCCD write fails unbonded). The module advertises only in a short window after wake. **The full host-visible BLE protocol — including the decoded touch-data stream on handle 15 — is documented in [bluetooth.md](bluetooth.md).**

## Memory architecture visible to firmware

The firmware uses the normal STM32F3 mapping:

- flash base `0x08000000` — 512KB were readable on the validation device;
- SRAM base `0x20000000` — initial SP `0x2000fff8` (64KB contiguous);
- STM32F3 system-memory bootloader at `0x1fffd800` — the recovery path branches through its reset vector at `0x1fffd804`;
- option bytes memory-mapped at `0x1ffff800` — the correct F1/F3 location (see below).

The logical flash layout and the extracted image boundaries are documented in [firmware.md](firmware.md); the boot-time use of that layout is documented in `../firmware/boot-factory.md`.

## Option bytes and readout protection (RDP)

Both images contain F1/F3-style option-byte programming machinery targeting `0x1ffff800`. The semantics are:

- Boot register `0xc9` value `1` erases the option block and programs halfword `0x00bb`; value `0` programs `0x00aa`. The application has the `0xbb` path (also gated on value `1`, register `0xc9`) but no `0xaa` arm.
- On the F1/F3 option byte at `0x1ffff800`, the low byte is RDPRT: `0xaa` = RDP level 0 (unprotected), `0xcc` = level 2, **anything else = level 1 readout protection**. The observed values are therefore **unprotect (`0xaa`) vs protect level 1 (`0xbb`)**. The FPEC auto-generates the complement byte during programming, so the single-halfword writes are valid and do not corrupt the option block.
- **Critical hazard: reprogramming RDP from level 1 back to level 0 mass-erases the entire main flash array** (all 512KB) by hardware design. A serial command that writes `0xc9` value `0` on a protected device therefore wipes the device completely — a one-command remote brick/anti-forensics primitive, but also the intended unbrick path.
- The option-erase step (OPTER+STRT) erases **all** option halfwords at once (RDP, USER, DATA0/1, WRP0–3); the firmware reprograms only the RDP halfword, leaving the rest at erased `0xff` — which happens to be unprotected/default for WRP but discards any custom USER bits.
- After programming, the firmware sets FLASH_CR bit 13 (OBL_LAUNCH/FORCE_OPTLOAD), which forces an option-byte reload and system reset.
- Level 2 (`0xcc`, permanent/irreversible) is never written by either image.
- **Live-confirmed on `SM01172411850` (fw 0.19.216)**: reading `0xc9` returns `0x01` — the device runs RDP level 1. The read path is safe (the refresh hook only samples `FLASH_OBR & 6` into the register file); all hazard is write-side.
