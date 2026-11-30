#!/usr/bin/env python3
# Offline ctypes marshalling tests for the Python wrapper: struct layouts
# must match the C ABI exactly, library must load, exact signatures present.
import sys, os, ctypes
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                '..', '..', 'sensel-lib-wrappers', 'sensel-lib-python'))
import sensel

failures = []

def check(cond, name):
    if not cond:
        print("FAIL:", name)
        failures.append(name)

# struct sizes/alignment — derived from the C headers on a 64-bit LP64 host
check(ctypes.sizeof(sensel.SenselSensorInfo) == 16, "SenselSensorInfo size")  # ubyte + pad + ushort*2 + float*2
check(ctypes.sizeof(sensel.SenselContact) == 80, "SenselContact size")        # 2 ubyte + pad + int + 18 floats
check(ctypes.sizeof(sensel.SenselAccelData) == 12, "SenselAccelData size")
check(ctypes.sizeof(sensel.SenselDeviceID) == 129, "SenselDeviceID size")  # ubyte idx + 64 + 64 (+pad)
check(ctypes.sizeof(sensel.SenselDeviceList) == 1 + 16 * ctypes.sizeof(sensel.SenselDeviceID), "SenselDeviceList size")

# field offsets spot check
check(sensel.SenselFrameData.contacts.offset % ctypes.sizeof(ctypes.c_void_p) == 0, "contacts pointer alignment")

# exact signatures installed
check(sensel.sensel_lib.senselOpen.argtypes == [ctypes.POINTER(ctypes.c_void_p)], "senselOpen argtypes")
check(sensel.sensel_lib.senselClose.restype == ctypes.c_int, "senselClose restype")

# new battery/baseline entry points: exact signatures present
for name, argtypes in [
    ("senselGetBatteryStatus",        [ctypes.c_void_p, ctypes.c_void_p]),
    ("senselGetBatteryPercentage",    [ctypes.c_void_p, ctypes.c_void_p]),
    ("senselSetBaselineEnabled",      [ctypes.c_void_p, ctypes.c_ubyte]),
    ("senselGetBaselineEnabled",      [ctypes.c_void_p, ctypes.c_void_p]),
    ("senselSetBaselineIncreaseRate", [ctypes.c_void_p, ctypes.c_ushort]),
    ("senselGetBaselineIncreaseRate", [ctypes.c_void_p, ctypes.c_void_p]),
    ("senselSetBaselineDecreaseRate", [ctypes.c_void_p, ctypes.c_ushort]),
    ("senselGetBaselineDecreaseRate", [ctypes.c_void_p, ctypes.c_void_p]),
    ("senselSetSerialBlockEnabled",   [ctypes.c_void_p, ctypes.c_ubyte]),
    ("senselGetSerialBlockEnabled",   [ctypes.c_void_p, ctypes.c_void_p]),
]:
    fn = getattr(sensel.sensel_lib, name, None)
    check(fn is not None, name + " exported")
    if fn is not None:
        check(fn.argtypes == argtypes and fn.restype == ctypes.c_int, name + " signature")

# NULL-handle misuse must return error, never crash (library-side guards)
err = sensel._senselClose(None)
check(err != 0, "close(NULL) returns error")
check(sensel._senselGetBatteryPercentage(None, None) != 0, "getBatteryPercentage(NULL) returns error")
check(sensel._senselSetBaselineEnabled(None, 1) != 0, "setBaselineEnabled(NULL) returns error")

if failures:
    print("test_wrapper: %d FAILURES" % len(failures))
    sys.exit(1)
print("test_wrapper: PASS")
