## API Advanced Topics

For programmers who need to configure the sensor with custom values, and get all the details from the device, we've extended the API documentation with these Advanced topics.

### Baud Rate
 
For the Sensel Morph Hacker Cable, the communication baud rate is set to 115200. The baud rate value cannot be modified.
 
### Scan Detail
 
Scan Detail determines the spatial resolution and speed of scanning of the Sensel device. There are three supported modes: High Detail (0), Medium Detail (1), Low Detail (2). Medium Detail is the default mode. High Detail gives you finer spatial resolution, but lower speed. The Low Detail mode gives you a faster frame rate but lower spatial resolution. The scan detail can be set using senselSetScanDetail.
 
### Frame Rate
 
By default, the sensor scans at 125 frames per second. You can change the maximum frame rate by using senselSetMaxFrameRate. This can be useful if your application is reading from the sensor significantly slower than the sensor is scanning (i.e. Arduino). The maximum allowable frame rate value is 2000 (value is in Hz). For higher frame rates, however, the actual frame rate is dependent on the Scan Detail. For instance, when the Sensel Morph Scan Detail is set to Medium Detail, the sensor can be scanned up to 250 frames per second, while in Low Detail, the sensor can be scanned up to 1000 frames per second. This detail scanning limit will override the maximum frame rate.
 
### Dynamic Baseline
 
Dynamic Baselining removes unintended forces over time in order to prevent spurious contacts and is on by default. Dynamic Baselining can be enabled and disabled using senselSetDynamicBaselineEnabled.

### Battery

senselGetBatteryStatus and senselGetBatteryPercentage read the battery status byte (register 0x70) and charge percentage (register 0x71). The meaning of the status byte is undocumented; 0 was observed on a charged, USB-connected Morph. Both are read-only.

### Baseline Control

The firmware subtracts a per-sensel resting offset (the baseline) from raw readings and reports force relative to it. Dynamic baselining (above) controls whether the baseline continuously adapts; the baseline control registers expose the subsystem itself.

senselSetBaselineEnabled (register 0x50) appears to be the master switch for baseline subtraction; it is enabled by default. senselSetBaselineIncreaseRate (register 0x51) and senselSetBaselineDecreaseRate (register 0x53) control how fast the baseline adapts in each direction; factory values are 5000 and 10000. The units and exact direction semantics of the rates are undocumented. Tuning adaptation slower is a middle ground between full dynamic baselining — which absorbs sustained touches — and disabling it entirely — which leaves the baseline vulnerable to thermal drift. That trade-off matters for held-contact applications such as musical expression.

Writing register 0x50 does not overwrite the dynamic-baseline flag (register 0x57); the two interact, but their exact relationship is undocumented. All baseline settings persist on the device across soft resets and open/close cycles. Applications that change them should restore the original values and verify the restore by readback.

### Blob Merging
 
As part of our contact detection algorithm, we first detect regions of force that could be contacts, called Blobs. During this contact detection, one or more Blobs can be merged into a single Contact. Larger contacts, like thumbs or wrists, are often made up of two or more Blobs. Blob Merging is on by default. It can be disabled by using senselSetContactsEnableBlobMerge.
 
### Contacts Min Force
 
The Contacts Min Force is the minimum force needed to have a contact reported. The value can be changed using senselSetContactsMinForce. The value being sent should be multiplied by the unit scale for force (by default 8 on the Sensel Morph). The default value of the Contacts Min Force is 160 (20g).
 
### LED Control
 
On Sensel devices with LEDs, like the Sensel Morph, it is possible to discover the number of LEDs, determine the brightness levels available, get the current state of each LED, and set each LED. This is possible through the API using senselGetNumAvailableLEDs, senselGetMaxLEDBrightness, senselSetLEDBrightness, and senselGetLEDBrightness respectively. On the Sensel Morph, there are 24 LEDs, each with 256 levels of brightness.
 
### Power Button Pressed
 
On Sensel devices with a Power Button, the API can be used to detect whether the button is being pressed using senselGetPowerButtonPressed. The value will be 1 if the button is pressed and 0 otherwise.
 
### Buffer Control
 
If frames are not read quickly off a Sensel device, it is possible that a frame of data could be missed. As a result, it is possible to set a buffer on the Sensel device to accumulate frames until the Sensel device is read using senselSetBufferControl. By default, the buffer is disabled. On a Sensel Morph it is possible to set this buffer up to 50 frames.

### Serial-block (MIDI co-existence)

The Morph is a composite USB device presenting both a CDC serial interface — what this library uses — and USB-MIDI/HID personalities. Out of the box, using the serial interface blocks the MIDI personality. Register 0xd4 controls this serial-block mode; it is 1 (blocking) by default. Writing 0 permits simultaneous use of the serial interface and USB-MIDI, e.g. the Morph keeps working as a MIDI controller in a DAW while raw pressure data is streamed over this API.

senselSetSerialBlockEnabled and senselGetSerialBlockEnabled expose the register directly:

```c
senselSetSerialBlockEnabled(handle, 0);   /* disable serial-block */
senselClose(handle);
/* wait ~3 seconds before reopening (upstream's conservative guidance;
   0.5 s sufficed on tested hardware, but firmware behavior may vary) */
```

The setting persists on the device. Pass 1 to restore factory behavior. The `sensel-disable-serial-block` command-line tool — a recreation of the standalone utility Sensel shipped only as prebuilt binaries in 2021 — performs a verified disable (or re-enable with `--enable`) without any programming.

### Measured device behavior

The following facts were established by testing against real Morph hardware during the library modernization; see [notes.md](notes.md) for details.

* **Transaction pacing**: the firmware occasionally drops register transactions when they are issued back-to-back (a few percent even with the library's internal retries), most notably around scan-detail changes. Configure the device once at startup and pace configuration transactions at the millisecond scale rather than rapid-firing them; verify critical writes by readback.
* **LED state persists**: LED brightness set through the API persists on the device across soft resets and open/close cycles. Applications that change LED brightness should restore it explicitly and verify the restore.
* **Accelerometer scale**: on a resting device the accelerometer magnitude is approximately 16800 units per 1 g.
* **Register reads**: variable-size (VS) register reads must request at least the full register size; the serial number register is 16 bytes.
* **Force image units**: the pressure values in `force_array` are scaled by the firmware's amplitude-preserving upsampling — approximately 15x at full resolution — so they are not directly comparable to per-contact force values. See [notes.md](notes.md) before interpreting absolute magnitudes.
* **USB MIDI interaction**: the Morph is a composite USB device; its MIDI output pauses while the serial interface is being scanned or probed.
* **Baseline settings persist**: baseline enable and both adaptation rates survive soft resets and open/close cycles; restore them explicitly after experiments.
* **Device recovery**: a device left streaming by a crashed client is recovered automatically on the next scan. In the rare case that a device stops responding entirely, power cycling (unplug/replug) is the last resort.
