# sensel-disable-serial-block

Community recreation of Sensel's standalone `SenselDisableSerialBlock`
tool (2021), which shipped only as prebuilt binaries. It controls
**serial-block mode** (register `0xd4`): disabling it lets the serial API
and the Morph's USB-MIDI output run at the same time.

Unlike the original — which wrote blindly and asked the user to wait —
this tool verifies every write by readback.

## Scope

- Reads device identity (serial number, firmware version, sensor
  geometry) and the current serial-block state.
- Writes register `0xd4` to enable or disable serial-block mode.
- The setting **persists on the device** across reboots.
- Reversible: `--enable` restores the factory state.

## Build

```sh
cmake -S sensel-tools -B sensel-tools/build
cmake --build sensel-tools/build
```

Produces `sensel-disable-serial-block`, linked against the `sensel`
library target (shared or static, following `BUILD_SHARED_LIBS`).

## Usage

```sh
sensel-disable-serial-block            # disable serial-block (default)
sensel-disable-serial-block --enable   # re-enable (factory state)
sensel-disable-serial-block --status   # report state, change nothing
```

## Results

Typical output:

```
Sensel Device: <serial>
Firmware Version: 0.19.216
Width: 120.000000mm
Height: ...
Cols: ...
Rows: ...
Serial Block: enabled
Disabling serial block...
Serial block disabled (verified).
Wait about 3 seconds before opening the device again.
```

- If the state already matches the request, the tool prints
  `Serial block already ... , nothing to do` and exits 0 without writing.
- Every write is followed by a readback; a mismatch prints
  `Write verification failed` and exits 1.
- `--status` exits after reporting without touching the device.

**After changing the setting, wait about 3 seconds before opening the
device again.**

## Safety

Writes one persistent configuration register only — no flash access, no
firmware update. Fully reversible with `--enable`.
