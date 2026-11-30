#!/usr/bin/env python3
"""
sensel-ble.py — BLE census/evaluation tool for the Sensel Morph.

The Morph's BLE module advertises as "morph-XXXX" (last 4 digits of the
serial, e.g. SM01172411850 -> morph-1850) with services 0x1812 (HID) and a
vendor service 0x0E5A (128-bit 03b80e5a-ede8-4b33-a751-6ce34ec4c700)
whose UART-style characteristic pair bridges BLE <-> the module's USART2
link to the Morph firmware.

The Morph firmware parses the SAME register protocol on USART2 that it
parses on USB CDC (transport loop 0x0802ff8c polls all serial channels),
so register commands written to the BLE write characteristic should reach
the Morph register file — UNVERIFIED until tested on hardware. The
regread/regwrite/bleinfo commands implement that tunnel; `notify` decodes
module-bound {0x01,0xb2,cmd,...} data-mirror frames when they appear.

Usage:
  sensel-ble.py scan [--timeout SEC] [--name PREFIX]
  sensel-ble.py info [--address ID] [--name PREFIX] [--timeout SEC]
  sensel-ble.py read <uuid> [--address ID] [--name PREFIX]
  sensel-ble.py notify <uuid> [--address ID] [--name PREFIX] [--duration SEC]
  sensel-ble.py write <uuid> <hexbytes> [--address ID] [--name PREFIX] [--no-response]
  sensel-ble.py regread <reg> [size] [--wait SEC]
  sensel-ble.py regwrite <reg> <hexbytes> [--wait SEC]
  sensel-ble.py bleinfo [--wait SEC]

Requires: bleak (pip install bleak). On macOS the first run may need
Bluetooth permission for the terminal/Python in System Settings.

Note: on macOS BLEDevice.address is a CoreBluetooth UUID, not a MAC —
pass it back verbatim via --address if you want to skip the scan.
"""

import argparse
import asyncio
import json
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from bleak import BleakClient, BleakError, BleakScanner

DEFAULT_NAME_PREFIX = "morph"
GAP_DEVICE_NAME = "00002a00-0000-1000-8000-00805f9b34fb"
GAP_APPEARANCE = "00002a01-0000-1000-8000-00805f9b34fb"
VENDOR_SERVICE_UUID = "03b80e5a-ede8-4b33-a751-6ce34ec4c700"

# Module-bound frame commands on the Morph->module USART2 link
# ({0x01,0xb2,cmd,len,payload,0x00}); firmware-decoded, journal
# ble-crumbs-resolved. Whether the module forwards them to BLE notify
# is unverified until hardware test.
MODULE_FRAME_CMDS = {
    1: "hid-report-8B-staging",
    2: "usb-hid-ep3-19B-buffer",
    3: "usb-midi-ring-chunk",
}

# Registers that must never be written over ANY transport: flash windows,
# page-0 writer, RDP, DFU/reset. The BLE bridge reaches the same register
# file as USB — same dangers apply (see sensel-docs/registers.md).
BLOCKED_WRITE_REGS = frozenset(list(range(0xC0, 0xCA)) + [0xCA, 0xED])

# Safe read-only snapshot for `bleinfo` (reg, size, description).
# size 0 = variable-size read (81 <reg> 00).
BLEINFO_READS = [
    (0xF2, 2, "hall-effect signature (u16 overlay ID)"),
    (0x70, 1, "battery status"),
    (0x71, 1, "battery percentage"),
    (0xF0, 2, "battery voltage mV"),
    (0xEC, 1, "error code (clears on read)"),
    (0xD1, 1, "device firmware mode"),
    (0xD5, 0, "device info string (variable read)"),
]


def hexdump(data: bytes) -> str:
    text = "".join(chr(b) if 32 <= b < 127 else "." for b in data)
    return f"{data.hex(' ')}  |{text}|"


# ---------------------------------------------------------------------------
# Register-protocol frame parsing (device->host direction)
#
# Wire formats, firmware-verified (sensel-docs/protocol.md):
#   fixed read reply   01 <reg> <size_le16> <payload> <chk8>
#   var/stream reply   03 <reg> 00 <lenword_le16> <payload> <chk8>
#                      (lenword bit15 = more chunks follow)
#   write ack          05 <reg>
#   chunk ack          07 <reg>
#   module frame       01 b2 <cmd> <len> <payload> 00
# chk8 = low 8 bits of the payload byte sum (advisory on writes).
# ---------------------------------------------------------------------------

def parse_reg_frames(buf: bytes):
    """Walk `buf` and yield complete frames.

    Yields (kind, arg, payload, chk_ok, raw, start, end):
      kind 'read'/'stream'/'ack'/'module'; arg = register or module cmd.
    Tolerant resync: unparseable bytes are skipped one at a time.
    """
    i, n = 0, len(buf)
    while i < n:
        op = buf[i]
        # module-bound frame: 01 b2 <cmd> <len> <payload> 00
        if op == 0x01 and i + 1 < n and buf[i + 1] == 0xB2 and i + 5 <= n:
            cmd, ln = buf[i + 2], buf[i + 3]
            end = i + 5 + ln
            if end <= n and buf[i + 4 + ln] == 0x00:
                yield ("module", cmd, bytes(buf[i + 4:i + 4 + ln]),
                       None, bytes(buf[i:end]), i, end)
                i = end
                continue
        if op == 0x01 and i + 5 <= n:
            size = buf[i + 2] | (buf[i + 3] << 8)
            end = i + 4 + size + 1
            if end <= n:
                payload = bytes(buf[i + 4:i + 4 + size])
                chk = buf[end - 1]
                yield ("read", buf[i + 1], payload,
                       (sum(payload) & 0xFF) == chk,
                       bytes(buf[i:end]), i, end)
                i = end
                continue
        if op == 0x03 and i + 6 <= n:
            lw = buf[i + 3] | (buf[i + 4] << 8)
            ln = lw & 0x7FFF
            end = i + 5 + ln + 1
            if end <= n:
                payload = bytes(buf[i + 5:i + 5 + ln])
                chk = buf[end - 1]
                yield ("stream", buf[i + 1], payload,
                       (sum(payload) & 0xFF) == chk,
                       bytes(buf[i:end]), i, end)
                i = end
                continue
        if op in (0x05, 0x07) and i + 2 <= n:
            yield ("ack", buf[i + 1], b"",
                   None, bytes(buf[i:i + 2]), i, i + 2)
            i += 2
            continue
        i += 1


def format_frame(frame) -> str:
    kind, arg, payload, chk_ok, raw, _s, _e = frame
    if kind == "module":
        name = MODULE_FRAME_CMDS.get(arg, "unknown")
        return (f"module-frame 0xb2 cmd={arg} ({name}) len={len(payload)} "
                f"payload={payload.hex(' ')}")
    if kind == "read":
        ok = "ok" if chk_ok else "BAD"
        return (f"reg-read reg=0x{arg:02x} size={len(payload)} chk={ok} "
                f"payload={payload.hex(' ')}")
    if kind == "stream":
        ok = "ok" if chk_ok else "BAD"
        return (f"reg-stream reg=0x{arg:02x} chunk={len(payload)} chk={ok} "
                f"payload={payload.hex(' ')}")
    if kind == "ack":
        return f"reg-ack op=0x{raw[0]:02x} reg=0x{arg:02x}"
    return ""


# BLE notify data stream (hardware-captured, scripted touch session
# captures/scripted-01.txt — see journal ble-live-capture):
#   13-byte packets = header byte + three 4-byte records
#     <seq> <contact_slot 0xb0+> <field> <value>
#   5-byte packets  = header + <seq> <ctr> 0x3c <value>  (marker)
#
# Decoded semantics (scripted-touch correlation):
#   reg byte 0xb0+n = contact/slot index (b1 activates on 2nd finger)
#   field 0x48 = X position, 0-127 left->right  (monotonic ramp verified)
#   field 0x4a = Y position, 0-127             (corner extremes verified)
#   field 0x68 = secondary value, noisy 0-127 (pressure? size? open)
#   fields {0x6a,0x4c,0x6c} arrive in hdr=0x80 packets — second triplet,
#     semantics open (possibly prev-frame/secondary-contact data)
#   hdr byte: 0x80 vs other values selects which triplet the packet
#     carries; the non-0x80 hdr value itself is an open counter.
BLE_STREAM_FIELDS = {0x48: "x", 0x4A: "y", 0x68: "aux?"}


def decode_ble_stream(data: bytes) -> str:
    """Annotate one notification as a BLE touch-data stream packet."""
    if len(data) == 13:
        recs = []
        for r in range(3):
            seq, slot, field, val = data[1 + 4 * r:5 + 4 * r]
            name = BLE_STREAM_FIELDS.get(field)
            tag = f"{name}" if name else f"f0x{field:02x}"
            recs.append(f"seq=0x{seq:02x} slot={slot - 0xB0} {tag}={val}")
        return f"ble-data hdr=0x{data[0]:02x} | " + " | ".join(recs)
    if len(data) == 5 and data[0] & 0x80:
        return (f"ble-data hdr=0x{data[0]:02x} seq=0x{data[1]:02x} "
                f"ctr=0x{data[2]:02x} field=0x{data[3]:02x} val={data[4]}")
    return ""


def find_bridge_chars(client: BleakClient):
    """Locate the vendor UART pair: the notify/read char and the write char.

    The vendor service exposes two characteristics sharing one UUID —
    one read+notify (module->host), one write (host->module). Resolve by
    properties rather than handle so GATT-layout changes don't break us.
    """
    notify_ch = write_ch = None
    write_resp = False
    for service in client.services:
        if service.uuid.lower() != VENDOR_SERVICE_UUID:
            continue
        for char in service.characteristics:
            props = char.properties
            if notify_ch is None and "notify" in props:
                notify_ch = char
            # prefer a write-with-response char; a notify char may also
            # carry write-without-response (handle 15 on this module)
            if "write" in props:
                write_ch, write_resp = char, True
            elif write_ch is None and "write-without-response" in props:
                write_ch, write_resp = char, False
    return notify_ch, write_ch, write_resp


class MorphBleBridge:
    """Register-protocol tunnel through the BLE module's UART pair.

    Host->device commands (firmware-verified):
      fixed read    81 <reg> <size>            size 1-7 = fixed, 0 = variable
      variable read 81 <reg> 00
      write         01 <reg> <size> <payload> <chk8>
    Device->host replies are parsed by parse_reg_frames().

    TRANSPARENCY IS UNVERIFIED: this assumes the module forwards raw UART
    bytes both ways. If `request()` times out on hardware, the module
    wraps/framing its UART side and this tunnel needs revisiting.
    """

    def __init__(self, client: BleakClient, wait: float = 3.0):
        self.client = client
        self.wait = wait
        self.buf = bytearray()
        self.notify_ch = None
        self.write_ch = None
        self.write_resp = False

    def _on_notify(self, _sender, data):
        self.buf.extend(data)

    async def open(self):
        (self.notify_ch, self.write_ch,
         self.write_resp) = find_bridge_chars(self.client)
        if self.notify_ch is None or self.write_ch is None:
            raise BleakError(
                "vendor UART characteristic pair not found in service "
                + VENDOR_SERVICE_UUID)
        await self.client.start_notify(self.notify_ch, self._on_notify)

    async def close(self):
        if self.notify_ch is not None:
            try:
                await self.client.stop_notify(self.notify_ch)
            except BleakError:
                pass

    async def request(self, cmd: bytes, reg: int, kinds=("read", "stream"),
                      timeout=None):
        """Send `cmd`, poll for a reply frame for `reg` of kind in `kinds`.

        Returns (kind, payload, chk_ok) or None on timeout.
        """
        wait = timeout if timeout is not None else self.wait
        mark = len(self.buf)
        await self.client.write_gatt_char(self.write_ch, cmd,
                                          response=self.write_resp)
        deadline = asyncio.get_event_loop().time() + wait
        while asyncio.get_event_loop().time() < deadline:
            await asyncio.sleep(0.05)
            for frame in parse_reg_frames(bytes(self.buf[mark:])):
                kind, arg, payload, chk_ok, _raw, _s, _e = frame
                if arg == reg and kind in kinds:
                    return kind, payload, chk_ok
        return None

    async def read_reg(self, reg: int, size: int = 0, timeout=None):
        """Read a register. size 0 = variable read, 1-7 = fixed size."""
        cmd = bytes([0x81, reg & 0xFF, size & 0xFF])
        return await self.request(cmd, reg)

    async def write_reg(self, reg: int, payload: bytes, timeout=None):
        """Write a register (single transaction, <=255 payload bytes)."""
        chk = sum(payload) & 0xFF
        cmd = bytes([0x01, reg & 0xFF, len(payload)]) + payload + bytes([chk])
        return await self.request(cmd, reg, kinds=("ack",), timeout=timeout)


async def scan(timeout: float, name_filter: str):
    found = await BleakScanner.discover(timeout, return_adv=True)
    print(f"{'name':<18} {'address':<38} {'rssi':>5}  uuids / mfr")
    for dev, adv in found.values():
        name = dev.name or adv.local_name or ""
        if name_filter and not name.lower().startswith(name_filter.lower()):
            continue
        uuids = ",".join(adv.service_uuids) or "-"
        mfr = " ".join(f"{cid:04x}:{d.hex()}" for cid, d in adv.manufacturer_data.items())
        print(f"{name or '(no name)':<18} {dev.address:<38} {adv.rssi:>5}  {uuids}  {mfr}")


async def pick_device(address: str, name_filter: str, timeout: float):
    if address:
        return address, None
    found = await BleakScanner.discover(timeout, return_adv=True)
    for dev, adv in found.values():
        name = dev.name or adv.local_name or ""
        if name_filter and name.lower().startswith(name_filter.lower()):
            return dev.address, name or None
    print("no matching device found", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------------------
# Smart connect: cached address fast-path + bond verification
# ---------------------------------------------------------------------------

DEVICE_CACHE = Path(__file__).with_name(".sensel-ble-device")


def _cached_address() -> str:
    try:
        return DEVICE_CACHE.read_text().strip() or ""
    except OSError:
        return ""


def _cache_address(addr: str):
    try:
        DEVICE_CACHE.write_text(addr + "\n")
    except OSError:
        pass


def _connected_peripheral_ids() -> list:
    """CoreBluetooth UUIDs of BLE peripherals currently connected to
    this Mac — including links held by the system HID profile (the
    "connected as a mouse" case). A second CBCentralManager can share
    such a link for GATT access.

    macOS exposes no API to enumerate *bonded* devices; only live
    connections are visible. Returns [] off-macOS or if PyObjC is
    unavailable.
    """
    try:
        import threading
        import libdispatch
        from CoreBluetooth import (CBCentralManager, CBManagerStatePoweredOn,
                                   CBUUID)
        from Foundation import NSObject
    except ImportError:
        return []
    powered = threading.Event()

    class _Del(NSObject):
        def centralManagerDidUpdateState_(self, cm):
            if cm.state() == CBManagerStatePoweredOn:
                powered.set()

    try:
        q = libdispatch.dispatch_queue_create(b"sensel-ble-cb", None)
        mgr = CBCentralManager.alloc().initWithDelegate_queue_(
            _Del.alloc().init(), q)
        if not powered.wait(5):
            return []
        svc = CBUUID.UUIDWithString_(VENDOR_SERVICE_UUID)
        return [str(p.identifier())
                for p in mgr.retrieveConnectedPeripheralsWithServices_([svc])
                or []]
    except Exception:
        return []


async def _scan_race_connect(name_filter: str, timeout: float):
    """Scan and connect the instant a matching device advertises.

    macOS auto-connects the Morph as a BLE HID device the moment it
    advertises, and the module accepts only one link — so a passive
    discover()-then-connect always loses the race to bluetoothd. This
    fires BleakClient.connect() from the detection callback path,
    minimizing the window.
    """
    found = asyncio.Event()
    seen = {}

    def cb(dev, adv):
        name = dev.name or adv.local_name or ""
        if name_filter and not name.lower().startswith(name_filter.lower()):
            return
        if not found.is_set():
            seen["addr"] = dev.address
            seen["name"] = name or None
            found.set()

    scanner = BleakScanner(detection_callback=cb)
    await scanner.start()
    try:
        await asyncio.wait_for(found.wait(), timeout)
    except asyncio.TimeoutError:
        await scanner.stop()
        raise BleakError("no matching device found — wake it and retry")
    # connect while the scanner is still running: every ms counts
    # against bluetoothd's HID auto-connect
    client = BleakClient(seen["addr"], timeout=20)
    try:
        await client.connect()
    finally:
        await scanner.stop()
    return client, seen["addr"], seen["name"]


@asynccontextmanager
async def morph_client(address: str = None, name_filter: str = DEFAULT_NAME_PREFIX,
                       timeout: float = 60.0, pair: bool = False,
                       on_notify=None):
    """Connect to the Morph BLE module with minimal discovery.

    Fast path: --address or the cached address from a previous session
    goes straight to BleakClient (which does its own internal wait —
    no full BleakScanner pass). If that fails, already-connected
    peripherals are checked via CoreBluetooth (covers the "system
    holds the link as HID" case). Falls back to scanning for the name
    prefix. Yields (client, address, name, notify_char).

    If on_notify is given, the vendor notify characteristic is
    subscribed inside the context with that callback — the subscribe
    IS the bond check (a failed CCCD write means the link isn't
    bonded), so no separate test-subscribe is needed. CoreBluetooth's
    stop_notify is unreliable on this device; callers should still
    wrap their own stop_notify in try/except.
    """
    addr = address or _cached_address()
    name = None
    client = None
    if addr:
        try:
            client = BleakClient(addr, timeout=20)
            await client.connect()
        except Exception as e:
            print(f"morph_client: cached {addr} connect failed: {e}",
                  file=sys.stderr)
            client = None
            addr = ""
    if client is None:
        # the system may already hold the link (HID mouse mode) —
        # a second CBCentralManager can share it for GATT
        pids = _connected_peripheral_ids()
        print(f"morph_client: connected peripherals with vendor svc: "
              f"{pids or 'none'}", file=sys.stderr)
        for pid in pids:
            try:
                client = BleakClient(pid, timeout=15)
                await client.connect()
                addr = pid
                break
            except Exception as e:
                print(f"morph_client: attach to {pid} failed: {e}",
                      file=sys.stderr)
                client = None
    if client is None:
        client, addr, name = await _scan_race_connect(
            name_filter, timeout)
    try:
        if pair:
            try:
                await client.pair()
            except BleakError:
                pass  # CoreBluetooth can't pair programmatically
        notify_ch = None
        if on_notify is not None:
            notify_ch, _w, _wr = find_bridge_chars(client)
            if notify_ch is None:
                raise BleakError(
                    "vendor UART characteristic pair not found in service "
                    + VENDOR_SERVICE_UUID)
            try:
                await client.start_notify(notify_ch, on_notify)
            except BleakError as e:
                raise BleakError(
                    "notify subscribe failed — link is probably not "
                    "bonded. Pair once via System Settings -> Bluetooth "
                    "(forget the device first if it shows as a mouse), "
                    f"then retry. ({e})") from e
        _cache_address(addr)
        yield client, addr, name, notify_ch
    finally:
        try:
            # disconnect() can hang against a sleeping/unreachable
            # device — bound it so callers always exit
            await asyncio.wait_for(client.disconnect(), timeout=5)
        except Exception:
            pass


async def cmd_info(address: str, name_filter: str, timeout: float, pair: bool = False):
    address, name = await pick_device(address, name_filter, timeout)
    async with BleakClient(address) as client:
        if pair:
            await client.pair()
            print("paired")
        print(f"connected: {name or address}  mtu={client.mtu_size}")
        services = client.services
        for service in services:
            print(f"service {service.uuid}")
            for char in service.characteristics:
                props = "".join(
                    c
                    for c, p in (("R", "read"), ("W", "write"),
                                 ("N", "notify"), ("I", "indicate"))
                    if p in char.properties
                )
                print(f"  char {char.uuid}  handle={char.handle}  [{props}]")
                if "read" in char.properties and char.uuid in (GAP_DEVICE_NAME, GAP_APPEARANCE):
                    try:
                        value = await client.read_gatt_char(char.uuid)
                        if char.uuid == GAP_DEVICE_NAME:
                            print(f"    name = {value.decode(errors='replace')!r}")
                        else:
                            print(f"    appearance = {int.from_bytes(value, 'little')}")
                    except BleakError as e:
                        print(f"    read failed: {e}")


async def cmd_dump(address: str, name_filter: str, timeout: float, pair: bool = False):
    """One connection: GATT table + read every readable characteristic."""
    address, name = await pick_device(address, name_filter, timeout)
    async with BleakClient(address) as client:
        if pair:
            await client.pair()
            print("paired")
        print(f"connected: {name or address}  mtu={client.mtu_size}")
        for service in client.services:
            print(f"service {service.uuid}")
            for char in service.characteristics:
                props = "".join(
                    c
                    for c, p in (("R", "read"), ("W", "write"),
                                 ("N", "notify"), ("I", "indicate"))
                    if p in char.properties
                )
                print(f"  char {char.uuid}  handle={char.handle}  [{props}]")
                if "read" in char.properties:
                    try:
                        value = await client.read_gatt_char(char)
                        print(f"    = {hexdump(bytes(value))}")
                    except BleakError as e:
                        print(f"    read failed: {e}")


def resolve_char(client: BleakClient, spec: str):
    """Resolve a characteristic by UUID string or decimal handle."""
    if spec.isdigit():
        handle = int(spec)
        for service in client.services:
            for char in service.characteristics:
                if char.handle == handle:
                    return char
        raise BleakError(f"no characteristic with handle {handle}")
    return spec


async def cmd_read(address: str, name_filter: str, uuid: str, timeout: float,
                   pair: bool = False):
    address, _ = await pick_device(address, name_filter, timeout)
    async with BleakClient(address) as client:
        if pair:
            await client.pair()
        value = await client.read_gatt_char(resolve_char(client, uuid))
        print(hexdump(bytes(value)))


async def cmd_notify(address: str, name_filter: str, uuid: str, duration: float,
                    timeout: float, pair: bool = False):
    address, _ = await pick_device(address, name_filter, timeout)
    rx = bytearray()
    rx_consumed = 0

    def callback(sender, data: bytearray):
        nonlocal rx_consumed
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        print(f"{ts}  {hexdump(bytes(data))}", flush=True)
        rx.extend(data)
        stream_desc = decode_ble_stream(bytes(data))
        if stream_desc:
            print(f"{ts}    -> {stream_desc}", flush=True)
        for frame in parse_reg_frames(bytes(rx)):
            kind, _arg, _payload, _ok, _raw, start, _end = frame
            if start >= rx_consumed:
                rx_consumed = start + len(_raw)
                line = format_frame(frame)
                if line:
                    print(f"{ts}    -> {line}", flush=True)

    async with BleakClient(address) as client:
        if pair:
            await client.pair()
        _ = client.services  # ensure discovery done
        target = resolve_char(client, uuid)
        await client.start_notify(target, callback)
        print(f"subscribed to handle {target.handle} for {duration}s — Ctrl-C to stop",
              flush=True)
        try:
            await asyncio.sleep(duration)
        except asyncio.CancelledError:
            pass
        try:
            await client.stop_notify(target)
        except BleakError as e:
            print(f"stop_notify: {e}", file=sys.stderr)


async def cmd_write(address: str, name_filter: str, uuid: str,
                    hexbytes: str, no_response: bool, timeout: float,
                    pair: bool = False):
    address, _ = await pick_device(address, name_filter, timeout)
    value = bytes.fromhex(hexbytes)
    async with BleakClient(address) as client:
        if pair:
            await client.pair()
        await client.write_gatt_char(resolve_char(client, uuid), value,
                                     response=not no_response)
    print(f"wrote {len(value)} bytes to {uuid}")


async def cmd_regread(address: str, name_filter: str, timeout: float,
                      reg: str, size: int, pair: bool, wait: float):
    """Read a Morph register through the BLE module UART bridge.

    size 0/omitted = variable-size read (81 <reg> 00);
    1-7 = fixed-size read (81 <reg> <size>).
    """
    reg_addr = int(reg, 0)
    address, _ = await pick_device(address, name_filter, timeout)
    async with BleakClient(address) as client:
        if pair:
            await client.pair()
        bridge = MorphBleBridge(client, wait=wait)
        await bridge.open()
        try:
            reply = await bridge.read_reg(reg_addr, size)
        finally:
            await bridge.close()
    if reply is None:
        print(f"no reply to reg 0x{reg_addr:02x} within {wait}s — module may "
              "not bridge raw UART bytes transparently", file=sys.stderr)
        sys.exit(2)
    kind, payload, chk_ok = reply
    ok = "ok" if chk_ok else ("absent" if chk_ok is None else "BAD")
    print(f"reg 0x{reg_addr:02x} ({kind}): {len(payload)} bytes  chk={ok}")
    print(hexdump(payload))


async def cmd_regwrite(address: str, name_filter: str, timeout: float,
                       reg: str, hexbytes: str, pair: bool, wait: float):
    """Write a Morph register through the BLE module UART bridge."""
    reg_addr = int(reg, 0)
    if reg_addr in BLOCKED_WRITE_REGS:
        print(f"refusing to write register 0x{reg_addr:02x} — flash/RDP/reset "
              "family; the BLE bridge reaches the same register file as USB",
              file=sys.stderr)
        sys.exit(1)
    try:
        payload = bytes.fromhex(hexbytes)
    except ValueError:
        print(f"bad hex payload: {hexbytes!r}", file=sys.stderr)
        sys.exit(1)
    if not payload or len(payload) > 255:
        print("payload must be 1-255 bytes", file=sys.stderr)
        sys.exit(1)
    address, _ = await pick_device(address, name_filter, timeout)
    async with BleakClient(address) as client:
        if pair:
            await client.pair()
        bridge = MorphBleBridge(client, wait=wait)
        await bridge.open()
        try:
            reply = await bridge.write_reg(reg_addr, payload)
        finally:
            await bridge.close()
    if reply is None:
        print(f"no ack to write reg 0x{reg_addr:02x} within {wait}s — module "
              "may not bridge raw UART bytes transparently", file=sys.stderr)
        sys.exit(2)
    kind, _payload, _chk = reply
    print(f"write reg 0x{reg_addr:02x} ({len(payload)} bytes): ack {kind}")


async def cmd_bleinfo(address: str, name_filter: str, timeout: float,
                      pair: bool, wait: float):
    """One-connection snapshot of safe read-only Morph registers."""
    address, _ = await pick_device(address, name_filter, timeout)
    async with BleakClient(address) as client:
        if pair:
            await client.pair()
        bridge = MorphBleBridge(client, wait=wait)
        await bridge.open()
        try:
            for reg, size, desc in BLEINFO_READS:
                reply = await bridge.read_reg(reg, size)
                if reply is None:
                    print(f"0x{reg:02x} {desc}: <no reply>")
                else:
                    _kind, payload, chk_ok = reply
                    ok = "ok" if chk_ok else ("absent" if chk_ok is None
                                              else "BAD")
                    print(f"0x{reg:02x} {desc}: {payload.hex(' ')} "
                          f"(chk={ok})")
        finally:
            await bridge.close()


# ---------------------------------------------------------------------------
# Stream tools: contacts / probe / capture (formerly separate scripts)
# ---------------------------------------------------------------------------

CONTACT_FIELDS_A = {0x48: "x", 0x68: "aux", 0x4A: "y"}
CONTACT_FIELDS_B = {0x6A: "b1", 0x4C: "b2", 0x6C: "b3"}

PROBE_VARIANTS = [
    ("raw reg-read 81 f2 02", "81 f2 02"),
    ("reg-read magic 81 00 06", "81 00 06"),
    ("SLIP c0 81 f2 02 c0", "c0 81 f2 02 c0"),
    ("0x01-frame b2", "01 b2 01 02 f2 02 00"),
    ("query 81 b9", "81 b9"),
    ("write 01 71 01 64 chk", "01 71 01 64 64"),
]


def is_ble_data(b: bytes) -> bool:
    """True if packet matches hdr + N*4B records with slot 0x80-0xbf."""
    if len(b) < 5 or (len(b) - 1) % 4:
        return False
    k = (len(b) - 1) // 4
    return all(0x80 <= b[1 + 4 * r + 1] <= 0xBF for r in range(k))


def _iter_stream_records(b):
    if len(b) < 5 or (len(b) - 1) % 4:
        return
    for r in range((len(b) - 1) // 4):
        yield tuple(b[1 + 4 * r:5 + 4 * r])


async def cmd_contacts(a):
    """Extract live touch contacts from the BLE notify stream."""
    t0 = time.monotonic()
    slots = {}
    pending = {}

    def emit_changes():
        now = time.monotonic()
        dead = [s for s, st in slots.items()
                if (now - st["t"]) * 1000 > a.expire]
        for s in dead:
            slots.pop(s)
            if a.json:
                print(json.dumps({"t": round((now - t0) * 1000, 1),
                                  "slot": s, "event": "end"}), flush=True)
            else:
                print(f"t={(now - t0) * 1000:8.1f}ms slot={s} END",
                      flush=True)
        dirty = [s for s in slots if pending.pop(s, False)]
        if a.json:
            for s in sorted(dirty):
                st = dict(slots[s])
                st["t"] = round((now - t0) * 1000, 1)
                st["slot"] = s
                st["event"] = "update"
                print(json.dumps(st), flush=True)
        else:
            def label(s):
                return f"slot={s}" if s <= 4 else f"aux0x{s:02x}"
            line = "  ".join(
                f"{label(s)} x={slots[s].get('x','-')} "
                f"y={slots[s].get('y','-')} aux={slots[s].get('aux','-')} "
                f"t2=({slots[s].get('b1','-')},{slots[s].get('b2','-')},"
                f"{slots[s].get('b3','-')})"
                for s in sorted(dirty))
            if line:
                print(f"t={(now - t0) * 1000:8.1f}ms {line}", flush=True)

    def ncb(_sender, data):
        b = bytes(data)
        now = time.monotonic()
        for seq, slot, field, val in _iter_stream_records(b):
            if 0xB0 <= slot <= 0xB4:
                key = slot - 0xB0
            elif a.all and 0x80 <= slot <= 0x9F:
                key = slot
            else:
                continue
            st = slots.setdefault(key, {"t": now})
            name = CONTACT_FIELDS_A.get(field) or CONTACT_FIELDS_B.get(field)
            if name:
                st[name] = val
            st["t"] = now
            pending[key] = True
        if a.raw:
            print(decode_ble_stream(b), flush=True)

    async def emitter():
        while True:
            await asyncio.sleep(0.1)
            emit_changes()

    async def one_session():
        async with morph_client(address=a.address, name_filter=a.name,
                                timeout=a.timeout, pair=a.pair,
                                on_notify=ncb) as (client, addr, _n, n):
            print(f"connected {addr} — subscribed, touch the Morph",
                  file=sys.stderr, flush=True)
            emit_task = asyncio.create_task(emitter())
            try:
                if a.duration and not a.hold:
                    await asyncio.sleep(a.duration)
                else:
                    while client.is_connected:
                        await asyncio.sleep(1)
            finally:
                emit_task.cancel()
                try:
                    await client.stop_notify(n)
                except Exception:
                    pass

    if a.hold:
        while True:
            try:
                await one_session()
            except KeyboardInterrupt:
                raise
            except Exception as e:
                print(f"link lost: {e} — reconnecting in 3s "
                      "(if the device shows as a mouse in Settings, "
                      "disconnect it there once)", file=sys.stderr, flush=True)
                await asyncio.sleep(3)
    else:
        await one_session()


async def cmd_probe(a):
    """Fire arbitrary hex at the write characteristic; watch all RX."""
    loop = asyncio.get_event_loop()
    stdin_queue = asyncio.Queue()

    def ncb(_sender, data):
        b = bytes(data)
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        if is_ble_data(b):
            print(f"{ts}  ble-data  {decode_ble_stream(b)}", flush=True)
        else:
            print(f"{ts}  RX {b.hex(' ')}", flush=True)
            for frame in parse_reg_frames(b):
                line = format_frame(frame)
                if line:
                    print(f"{ts}    -> {line}  <<<<< INTERESTING",
                          flush=True)

    async def stdin_reader():
        while True:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                return
            await stdin_queue.put(line.strip())

    async def probe_loop(tx, write_desc):
        print(f"=== subscribed; writing to h{a.handle} ({write_desc}) ===",
              flush=True)
        print("TOUCH THE MORPH to generate stream traffic.", flush=True)

        async def fire(payload_hex: str, tag: str = ""):
            payload = bytes.fromhex(payload_hex)
            try:
                await tx(payload)
                print(f">> {tag or payload_hex}  ({payload.hex(' ')})",
                      flush=True)
            except Exception as e:
                print(f">> {tag or payload_hex} FAILED: {e}", flush=True)

        reader = asyncio.create_task(stdin_reader())
        try:
            if a.watch:
                await asyncio.sleep(a.watch)
            for payload in a.send:
                await fire(payload)
                await asyncio.sleep(1)
            if a.script:
                for _round in range(2):
                    for name, payload in PROBE_VARIANTS:
                        await fire(payload, name)
                        await asyncio.sleep(3)
            if a.interactive or sys.stdin.isatty():
                print("interactive: type hex payload + Enter to send, "
                      "'q' to quit", flush=True)
                while True:
                    try:
                        line = await asyncio.wait_for(stdin_queue.get(), 0.2)
                    except asyncio.TimeoutError:
                        continue
                    if line in ("q", "quit", ""):
                        break
                    try:
                        await fire(line)
                    except ValueError:
                        print("bad hex", flush=True)
            else:
                await asyncio.sleep(10)
        finally:
            reader.cancel()

    async with morph_client(address=a.address, name_filter=a.name,
                            timeout=a.timeout, pair=a.pair,
                            on_notify=ncb) as (client, addr, _n, n):
        print(f"connected {addr} — subscribed (notify h{n.handle})",
              flush=True)
        chars = {c.handle: c for s in client.services
                 for c in s.characteristics}
        if a.handle not in chars:
            raise BleakError(f"no char handle {a.handle}")
        target = chars[a.handle]
        resp = not a.no_response and "write" in target.properties

        async def tx_gatt(payload):
            await client.write_gatt_char(target, payload, response=resp)

        await probe_loop(tx_gatt,
                         f"{'with' if resp else 'without'} response")
        try:
            await client.stop_notify(n)
        except Exception:
            pass


async def cmd_capture(a):
    """Subscribe to the notify stream and log packets with timestamps."""
    out = open(a.out, "a") if a.out else None
    t0 = datetime.now()

    def ncb(_sender, data):
        ms = (datetime.now() - t0).total_seconds() * 1000
        raw = bytes(data).hex(" ")
        desc = decode_ble_stream(bytes(data))
        print(f"{ms:9.1f}  {raw}" + (f"  | {desc}" if desc else ""),
              flush=True)
        if out:
            out.write(f"{ms:.1f} {raw}\n")
            out.flush()

    async with morph_client(address=a.address, name_filter=a.name,
                            timeout=a.timeout, pair=a.pair,
                            on_notify=ncb) as (client, addr, _n, n):
        print(f"connected {addr} — capturing {a.duration}s, "
              "TOUCH SCRIPT BELOW", flush=True)
        await asyncio.sleep(a.duration)
        try:
            await client.stop_notify(n)
        except Exception:
            pass
    if out:
        out.close()


def main():
    parser = argparse.ArgumentParser(
        description="Sensel Morph BLE census tool (bleak backend)")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p):
        p.add_argument("--address", help="device address/UUID from `scan` (skips scan)")
        p.add_argument("--name", default=DEFAULT_NAME_PREFIX,
                       help=f"name prefix filter (default {DEFAULT_NAME_PREFIX!r}; '' = any)")
        p.add_argument("--timeout", type=float, default=10,
                       help="scan timeout when --address is not given")
        p.add_argument("--pair", action="store_true",
                       help="pair/bond after connecting (may show a system dialog)")

    p = sub.add_parser("scan", help="scan and print advertisement summary")
    p.add_argument("--timeout", type=float, default=5)
    p.add_argument("--name", default=DEFAULT_NAME_PREFIX,
                   help=f"name prefix filter (default {DEFAULT_NAME_PREFIX!r}; '' = any)")
    p.set_defaults(fn=lambda a: scan(a.timeout, a.name))

    p = sub.add_parser("info", help="connect and dump GATT services/characteristics")
    common(p)
    p.set_defaults(fn=lambda a: cmd_info(a.address, a.name, a.timeout, a.pair))

    p = sub.add_parser("dump", help="GATT table + read all readable characteristics in one connection")
    common(p)
    p.set_defaults(fn=lambda a: cmd_dump(a.address, a.name, a.timeout, a.pair))

    p = sub.add_parser("read", help="read a characteristic")
    p.add_argument("uuid")
    common(p)
    p.set_defaults(fn=lambda a: cmd_read(a.address, a.name, a.uuid, a.timeout, a.pair))

    p = sub.add_parser("notify", help="dump notifications from a characteristic")
    p.add_argument("uuid")
    p.add_argument("--duration", type=float, default=10)
    common(p)
    p.set_defaults(fn=lambda a: cmd_notify(a.address, a.name, a.uuid, a.duration, a.timeout, a.pair))

    p = sub.add_parser("write", help="write hex bytes to a characteristic")
    p.add_argument("uuid")
    p.add_argument("hexbytes")
    p.add_argument("--no-response", action="store_true")
    common(p)
    p.set_defaults(fn=lambda a: cmd_write(a.address, a.name, a.uuid,
                                          a.hexbytes, a.no_response,
                                          a.timeout, a.pair))

    p = sub.add_parser("regread", help="read a Morph register via the BLE UART bridge "
                                     "(81 <reg> <size>; size 0/omitted = variable read)")
    p.add_argument("reg", help="register address, hex (0xf2) or decimal")
    p.add_argument("size", type=int, nargs="?", default=0,
                   help="fixed read size 1-7 (default 0 = variable-size read)")
    p.add_argument("--wait", type=float, default=3.0,
                   help="reply timeout seconds (default 3)")
    common(p)
    p.set_defaults(fn=lambda a: cmd_regread(a.address, a.name, a.timeout,
                                            a.reg, a.size, a.pair, a.wait))

    p = sub.add_parser("regwrite", help="write a Morph register via the BLE UART bridge "
                                      "(01 <reg> <size> <payload> <chk8>)")
    p.add_argument("reg", help="register address, hex (0x80) or decimal")
    p.add_argument("hexbytes", help="payload bytes as hex")
    p.add_argument("--wait", type=float, default=3.0,
                   help="ack timeout seconds (default 3)")
    common(p)
    p.set_defaults(fn=lambda a: cmd_regwrite(a.address, a.name, a.timeout,
                                             a.reg, a.hexbytes, a.pair, a.wait))

    p = sub.add_parser("bleinfo", help="snapshot of safe read-only Morph registers "
                                     "via the BLE UART bridge (one connection)")
    p.add_argument("--wait", type=float, default=3.0,
                   help="per-register reply timeout seconds (default 3)")
    common(p)
    p.set_defaults(fn=lambda a: cmd_bleinfo(a.address, a.name, a.timeout,
                                            a.pair, a.wait))

    p = sub.add_parser("contacts", help="extract live touch contacts from "
                                        "the notify stream (slots 0-4, x/y/aux)")
    p.add_argument("--duration", type=float, default=0,
                   help="seconds (0 = until Ctrl-C or link drop)")
    p.add_argument("--expire", type=float, default=300.0,
                   help="ms of silence before a slot is dropped")
    p.add_argument("--raw", action="store_true",
                   help="also print every raw packet")
    p.add_argument("--json", action="store_true",
                   help="JSON Lines output")
    p.add_argument("--all", action="store_true",
                   help="also show non-touch record classes (0x80-0x9f "
                        "slots, field 0x3c)")
    p.add_argument("--hold", action="store_true",
                   help="auto-reconnect forever while running")
    common(p)
    p.set_defaults(fn=cmd_contacts)

    p = sub.add_parser("probe", help="fire hex at the write char and watch "
                                     "all RX (host->device path tester)")
    p.add_argument("--send", action="append", default=[],
                   help="hex payload to send (repeatable)")
    p.add_argument("--handle", type=int, default=18,
                   help="target characteristic handle (default 18)")
    p.add_argument("--no-response", action="store_true")
    p.add_argument("--script", action="store_true",
                   help="fire the built-in register/module framing battery")
    p.add_argument("--interactive", action="store_true",
                   help="prompt for hex payloads")
    p.add_argument("--watch", type=float, default=0,
                   help="seconds to watch before sending")
    common(p)
    p.set_defaults(fn=cmd_probe)

    p = sub.add_parser("capture", help="record the notify stream with "
                                        "timestamps to stdout/file")
    p.add_argument("--duration", type=float, default=60)
    p.add_argument("--out", default=None,
                   help="also append raw hex lines to file")
    common(p)
    p.set_defaults(fn=cmd_capture)

    args = parser.parse_args()
    try:
        asyncio.run(args.fn(args))
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
    except BleakError as e:
        print(f"ble error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
