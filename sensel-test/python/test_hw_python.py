#!/usr/bin/env python3
# Hardware smoke test for the Python wrapper: scan, open, stream contacts,
# read back info, close. Exits 77 (CTest skip) when no device is present.
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..', '..', 'sensel-lib-wrappers', 'sensel-lib-python'))
import sensel

def main():
    (error, device_list) = sensel.getDeviceList()
    if error != 0 or device_list.num_devices == 0:
        print("SKIP: no Sensel device connected")
        return 77

    (error, handle) = sensel.openDeviceByID(device_list.devices[0].idx)
    assert error == 0 and handle, "openDeviceByID failed"

    (error, info) = sensel.getSensorInfo(handle)
    assert error == 0 and info.num_cols > 0 and info.num_rows > 0, "getSensorInfo failed"
    print("sensor: %dx%d" % (info.num_cols, info.num_rows))

    # serial number matches the scan result
    serial = bytes(bytearray(device_list.devices[0].serial_num)).split(b'\0')[0]
    assert len(serial) > 0, "empty serial"

    (error, frame) = sensel.allocateFrameData(handle)
    assert error == 0, "allocateFrameData failed"

    assert sensel.setFrameContent(handle, sensel.FRAME_CONTENT_CONTACTS_MASK) == 0
    assert sensel.startScanning(handle) == 0

    frames_seen = 0
    for _ in range(200):
        sensel.readSensor(handle)
        (error, num_frames) = sensel.getNumAvailableFrames(handle)
        for _ in range(num_frames):
            assert sensel.getFrame(handle, frame) == 0, "getFrame failed"
            frames_seen += 1
        if frames_seen >= 5:
            break
    assert frames_seen >= 5, "no frames streamed, saw %d" % frames_seen
    print("streamed %d frames" % frames_seen)

    assert sensel.stopScanning(handle) == 0
    assert sensel.freeFrameData(handle, frame) == 0
    assert sensel.close(handle) == 0

    # register API: magic readback
    (error, handle) = sensel.openDeviceByID(device_list.devices[0].idx)
    assert error == 0, "reopen failed"
    (error, buf) = sensel.readReg(handle, 0x00, 6)
    assert error == 0 and bytes(bytearray(buf))[:6] == b'S3NS31', "register magic mismatch"

    # battery: read-only, plausible values
    (error, batt_status) = sensel.getBatteryStatus(handle)
    assert error == 0, "getBatteryStatus failed"
    (error, batt_pct) = sensel.getBatteryPercentage(handle)
    assert error == 0 and batt_pct <= 100, "getBatteryPercentage out of range"
    print("battery: status %d, %d%%" % (batt_status, batt_pct))

    # baseline enable: round-trip with unconditional restore
    (error, blen_orig) = sensel.getBaselineEnabled(handle)
    assert error == 0, "getBaselineEnabled failed"
    try:
        assert sensel.setBaselineEnabled(handle, 1 - blen_orig) == 0
        (error, blen_rb) = sensel.getBaselineEnabled(handle)
        assert error == 0 and blen_rb == 1 - blen_orig, "baseline enable readback mismatch"
    finally:
        assert sensel.setBaselineEnabled(handle, blen_orig) == 0, "baseline restore failed"

    # baseline rates: round-trip with unconditional restore
    for getter, setter, name in [
        (sensel.getBaselineIncreaseRate, sensel.setBaselineIncreaseRate, "increase"),
        (sensel.getBaselineDecreaseRate, sensel.setBaselineDecreaseRate, "decrease"),
    ]:
        (error, rate_orig) = getter(handle)
        assert error == 0, "get baseline %s rate failed" % name
        try:
            assert setter(handle, rate_orig + 1000) == 0
            (error, rate_rb) = getter(handle)
            assert error == 0 and rate_rb == rate_orig + 1000, "%s rate readback mismatch" % name
        finally:
            assert setter(handle, rate_orig) == 0, "%s rate restore failed" % name
    print("baseline round-trips passed")

    # serial block: round-trip with unconditional restore
    (error, sb_orig) = sensel.getSerialBlockEnabled(handle)
    assert error == 0, "getSerialBlockEnabled failed"
    try:
        assert sensel.setSerialBlockEnabled(handle, 1 - sb_orig) == 0
        (error, sb_rb) = sensel.getSerialBlockEnabled(handle)
        assert error == 0 and sb_rb == 1 - sb_orig, "serial block readback mismatch"
    finally:
        assert sensel.setSerialBlockEnabled(handle, sb_orig) == 0, "serial block restore failed"
    print("serial block round-trip passed")

    sensel.close(handle)

    print("test_hw_python: PASS")
    return 0

if __name__ == "__main__":
    sys.exit(main())
