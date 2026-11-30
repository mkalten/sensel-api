# Sensel Morph hardware reference for developers

This document is the developer-relevant subset of Sensel's original end-user guide for the Morph, reduced to the hardware facts that matter when using the API. The original full guide lives in the [morph-docs repository](https://github.com/sensel/morph-docs).

## Overview

The Sensel Morph is a multi-touch, pressure sensitive control surface. It connects over USB or wirelessly via Bluetooth 4.0LE — note that the serial API documented here talks to the device over **USB** (or the Developer's Cable serial connection); Bluetooth carries MIDI/HID output, not the API.

Firmware analysis confirms the wireless path is real plumbing, not just a spec-sheet feature: the device streams contact data to the BLE module over USART2 (`{0x01,0xb2,cmd,…}` frames carrying an advertising payload, a config block, and chunked contact data), with pairing/reset handled autonomously and reflected in the status LED. The module-side wire protocol is decoded in [hardware.md](hardware.md#ble-module--nordic-nrf51822); the module's internal BLE stack (GATT services, exact output format) is not visible in the firmware images.

* 185 x 105 sensor elements ("sensels") at a 1.25mm pitch (approx. 20,000 pressure sensors)
* 5g - 5kg sensing range per touch
* Each contact can sense approximately 30,000 levels
* Full Resolution Mode: 125 Hz (8 ms latency); High Speed Mode: 500 Hz (2 ms latency)
* 6502 dpi tracking
* Rechargeable 3.7 V 420 mAh Lithium Ion Polymer battery

![Sensel Morph callouts](img/morph_callouts.jpg)

## LEDs

There are two locations for LEDs on the Morph: the single status LED on the top right corner, which can show a variety of colors, and the LED strip, which is always white.

### Status RGB LED

The status LED indicates device state — useful context when debugging API connections:

* _White_: communication is happening to the device over USB
* _Blue stable_: the device is in Bluetooth mode
* _Blue pulsing_: the device is in Bluetooth pairing mode
* _Yellow_: the device is in update mode
* _Purple_: the device is communicating through the Developer's Cable
* _Red_: low battery or powering off

This LED is driven by the firmware, not by the API.

### LED strip

A strip of 24 white LEDs. These light up when areas are pressed on Overlays and **can be controlled with the API** (`senselSetLEDBrightness` and related functions). Note that brightness state persists on the device — see [notes.md](notes.md).

## Power button

* Press to turn on
* Hold for a few seconds to put in pairing mode (blue pulsing LED)
* Hold for a few seconds to turn off (wait for red LED to flash and then go off)
* Click to see battery level (indicated by the fullness of the LED strip)
* Double click to disconnect from current device and put Morph in pairing mode

Button presses are also readable through the API (`senselGetPowerButtonPressed`).

## USB connector

The Morph has a single USB micro connector for charging and data. The Morph is a **composite USB device**: it simultaneously presents MIDI, keyboard, gamepad, digitizer, mouse and serial interfaces, so the firmware can send events to the appropriate output while the API uses the serial interface. The MIDI output is paused while the serial interface is probed or scanned — see [notes.md](notes.md).

## Force sensor surface

The black pressure-sensing surface is durable PET plastic. Without an overlay it is the bare force-sensing area the API reports on.

## Dimensions

![Sensel Morph dimensions](img/morph_dimensions.jpg)

Thickness measurements include the rubber feet; subtract 0.75 mm without them.
