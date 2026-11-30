# Device and firmware implementation notes

This document collects lower-level behavioral notes about the Sensel Morph hardware and firmware that are useful when working with this library but are not covered by Sensel's original documentation. The contact-geometry facts were first documented by the MIT-licensed [Sensel-Morph-Liberation](https://github.com/GolanLevin/Sensel-Morph-Liberation) project (Golan Levin); the transport notes were established by direct wire-level measurement.

---

## Contact geometry nuances

- **Firmware contact ellipses are one frame stale** relative to the pressure image: the ellipse fields in a contact packet describe the previous frame's touch geometry. Applications that need current geometry (and have the pressure image enabled) can compute pressure-weighted second moments over the contact's label blob or bounding box themselves.
- **Firmware bounding boxes appear contemporary** with the pressure frame, even though the ellipses are stale.
- **The firmware can emit degenerate bounding boxes** where `min_x == max_x` and/or `min_y == max_y`, even while the pressure image contains a visible contact blob and the contact reports nonzero force. Applications should not assume a nonzero-area box.
- `peak_x`/`peak_y` are an exception to the usual fixed-point convention: contact center, ellipse axes, deltas, and bounding-box coordinates use `raw / 256` millimeter-like units, while peak coordinates empirically arrive as whole-millimeter active-area coordinates.

## Compression metadata and payload format

Register `0x1C` (`SENSEL_REG_COMPRESSION_METADATA`) holds six bytes: format version major/minor, active coarse columns/rows, and the column/row interpolation factors. The coarse grid is upsampled separably to `(cols-1)*col_factor+1` x `(rows-1)*row_factor+1`; interpolation factors outside 1..63 or an upsampled image larger than the sensor dimensions are invalid. Force values are varint-encoded as a base offset followed by alternating zero-run lengths and non-zero values scaled by `force_value_scale`; labels are varint run-length encoded with bit 7 of the label byte chaining consecutive labelled runs. Labels-only frames reuse the coarse pressure image of the most recent pressure frame while reporting a zero force array. (Wire-format details in `protocol.md`.)

## Force-image units

The upsampled force image (185 × 105 on the Morph) is amplitude-preserving, not sum-preserving: summing `force_array` over the full frame yields roughly 15× the total contact force reported in contact packets ((185·105)/(47·27) ≈ 15.3 times more cells cover the same touch). Sensel's original binary decompressor behaves the same way. Treat per-cell values as local intensity, not as a divisible force quantity.

## Serial transport quirks (macOS)

- **The macOS CDC-ACM driver loses bytes when userspace reads byte-at-a-time.** Wire-level measurement shows random bytes missing from the middle of device responses in the large majority of transactions when each `read()` requests a single byte; reading large chunks into a userspace FIFO is reliable. This library's serial layer reads through such a FIFO internally — anyone implementing the protocol directly on macOS must do the same.
- **Responses occasionally arrive missing their first byte** even with large reads, particularly in rapid transaction sequences. The wire protocol has no framing beyond the leading ack byte, so a single lost byte misaligns every following transaction. This library drains and retries register transactions internally; direct implementers need equivalent recovery.
## Device discovery (macOS)

Each Morph exposes two serial nodes on macOS, `/dev/cu.usbmodemX` (callout) and `/dev/tty.usbmodemX` (wait-in) — same hardware, one serial session; opening the `tty.` node while the `cu.` node is in use fails with `Resource busy`, and probing both cycles the same hardware twice. The library scans/validates each physical device once. The device's USB vendor ID is `0x2C2F`, which allows unambiguous discovery through IOKit without probing foreign serial devices. The firmware identifies with serial numbers of the form `SM01172411850` (reported via register `0x0F`).

## LED brightness persistence

LED brightness values written to the device persist across soft resets and open/close cycles — there is no automatic revert to a default. Applications (or tests) that change LED brightness must restore it explicitly, and because writes can occasionally be dropped at the transport level (see below), the restore should be verified by readback.

## Transaction pacing and register access

The firmware drops or mishandles commands that arrive while it is busy processing previous ones: rapid-fire back-to-back register transactions lose a few percent of operations even with client-side retries, while millisecond-scale pacing eliminates the losses entirely. Scan-detail changes are the most fragile operation because they are multi-step internally (detail write, compression-metadata re-read, scan pipeline reconfiguration). Applications should configure the device once at startup rather than in tight loops.

Variable-size register reads must request at least the full register size: the device reports a 16-byte serial number register (of which 13 bytes are significant), and smaller buffer requests fail.

The accelerometer reports a resting magnitude of approximately 16800 units for 1 g, stable across frames (within a few percent) regardless of device orientation.

## Soft reset behavior

- The write acknowledgement for a soft reset (register `0xe0`) itself takes about 100 ms to arrive.
- The device reinitializes its firmware state after a soft reset and can drop or delay serial bytes while doing so; measured recovery to reliable responses is within ~220 ms of the reset write. This library waits 100 ms after the reset acknowledgement before re-reading the device state.

## Streaming state and probing

- The device streams scan frames unsolicited once scanning is enabled and keeps streaming if the host application exits without disabling scanning. In that state, register responses are interleaved with frame data and a single magic probe usually fails. Writing SCAN_ENABLED=0 (register `0x25`), draining the pending frames, and re-probing reliably recovers the device — the library does this automatically when the first probe fails.
- Upstream's own examples note that after disabling the serial-block mode (register `0xd4`, which re-enables simultaneous USB-MIDI), the device needs a timeout of about 3 seconds before it can be opened again. Verified on hardware: the write persists across close/reopen, and reopening succeeded after 0.5 s on the tested unit — the 3-second rule is conservative. The device continued to stream and answer registers normally with serial-block disabled. The register is exposed as `senselGet/SetSerialBlockEnabled`, and the `sensel-disable-serial-block` tool recreates Sensel's 2021 standalone utility (originally shipped only as prebuilt binaries) with verified writes; see api_adv.md.

## Position filter validation

The contact position filter coefficients (registers `0x34` FILTER_XY_BETA=90, `0x35` FILTER_XY_FCMIN=75) were validated end-to-end: a stationary fingertip's median frame-to-frame position step measures 0.000 mm at factory settings, 0.072 mm with both coefficients at 255, and 0.192 mm with both at 0, returning to 0.000 mm after restore. The non-monotonic response is consistent with an interacting two-coefficient filter; firmware decode shows the mechanism — writes to `0x34`–`0x37` trigger `0x08047450`, which normalizes the coefficients to f32 and rebuilds 16 per-channel cascaded-EMA filter configs at `0x2000d978` (leaf primitive `0x0804757c`: `state = (1-α)·state + α·target`, α = `1/(1+k·param)` per stage). The live per-frame consumer is `0x8046518` — a dt-scaled dual EMA (`α = Δt × coef`, coefs `0x34`×0.002 / `0x35`×0.0002) on the `0x2000ecb8` state table — making the smoothing frame-rate independent. Writes are runtime config and were restore-verified.

## USB-MIDI interaction

While the API scans the device (serial scanning active), the Morph's USB-MIDI output pauses. This is firmware behavior, not a bug in the library.

## Transaction retry exhaustion under load

`test_hw_getset` intermittently fails at varying positions (observed at the power-button read and scan-detail changes) even though every register transaction already retries three times internally. The same register reads pass 20/20 when probed standalone with millisecond pacing. This indicates the firmware occasionally stays busy longer than the retry window covers, or drops bursts of commands; failures cluster positionally rather than distributing uniformly. Mitigation for applications: pace configuration transactions (millisecond scale) and verify critical writes by readback. A timing-instrumented investigation (42 full `hw_getset` runs, about 3,400 transactions, standalone and stress-preceded) did not reproduce a single retry or failure: normal transactions take 2–5 ms, the soft-reset write acknowledgement about 105 ms. The flakiness appears environment/device-state dependent rather than a constant-rate process; if it resurfaces, per-transaction timing instrumentation must be re-added to the register layer.

## Input flush against continuously streaming sources

The input flush (`senselSerialFlushInput`) used to read until a full 500 ms of silence. Against a source that never pauses that long it never returned, and every path that flushes hung with it: the scan probe before its first magic read (so wedged-device recovery never engaged) and `senselClose` on a device still streaming (its soft-reset write retries flush between attempts). The flush is now bounded (at most 64 reads of up to 128 bytes per call), and the callers already tolerate residue: transactions retry, and the wedge recovery drains on its own until the wire is quiet.

This was found offline with the register-aware pty fake, which streams continuously while scanning is enabled. It has **not** been observed on real hardware: the hardware wedge-recovery tests passed both before and after the change, so the real Morph evidently pauses long enough on reopen for the old flush to return. It is also **not** an explanation for the unreproduced hard wedge described below — in that incident scan and open returned failure rather than hanging, which a flush livelock would not do.

## Streaming-stop timing and wedge recovery

A device left streaming (client exited without `senselStopScanning`) keeps flooding frames. Register writes still reach it in that state — the firmware processes commands interleaved with frame production — but the write's ack bytes are buried in the frame flood and cannot be parsed reliably. In-flight and USB-buffered frames keep arriving well beyond 50 ms after the device processes a scan-disable; recovery must drain continuously and treat the wire as stopped only after a quiet window (~150 ms). Ordinary streaming wedges were recoverable even before the hardening; one observed hard wedge (scan finds nothing, direct open fails, only power cycle helps) could not be reproduced and is suspected to be a firmware-level command-parser state rather than a streaming wedge — power cycling is the last resort.
