#!/usr/bin/env python

##########################################################################
# MIT License
#
# Copyright (c) 2013-2017 Sensel, Inc.
#
# Permission is hereby granted, free of charge, to any person obtaining a copy of this
# software and associated documentation files (the "Software"), to deal in the Software
# without restriction, including without limitation the rights to use, copy, modify, merge,
# publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons
# to whom the Software is furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all copies or
# substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED,
# INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR
# PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE
# FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR
# OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
# DEALINGS IN THE SOFTWARE.
##########################################################################

import sys

from ctypes import *
from sensel_register_map import *
import platform

sensel_lib = None
sensel_lib_decompress = None

SENSEL_MAX_DEVICES  = 16

FRAME_CONTENT_PRESSURE_MASK = 0x01
FRAME_CONTENT_LABELS_MASK   = 0x02
FRAME_CONTENT_CONTACTS_MASK = 0x04
FRAME_CONTENT_ACCEL_MASK    = 0x08

CONTACT_MASK_ELLIPSE        =   0x01
CONTACT_MASK_DELTAS         =   0x02
CONTACT_MASK_BOUNDING_BOX   =   0x04
CONTACT_MASK_PEAK           =   0x08

CONTACT_INVALID = 0
CONTACT_START   = 1
CONTACT_MOVE    = 2
CONTACT_END     = 3

platform_name = platform.system()

import os

def _load_first(candidates, loader, required=True):
    override = os.environ.get("SENSEL_LIBRARY") or os.environ.get("SENSEL_LIB")
    if override:
        candidates = [override] + candidates
    for path in candidates:
        try:
            return loader(path)
        except OSError:
            continue
    if required:
        raise OSError("libsensel not found; searched: " + ", ".join(candidates))
    return None

if platform_name == "Windows":
    python_is_x64 = sys.maxsize > 2**32
    arch = "x64" if python_is_x64 else "x86"
    base = "C:\\Program Files\\Sensel\\SenselLib\\" + arch
    sensel_lib_decompress = _load_first(
        [base + "\\LibSenselDecompress.dll"], windll.LoadLibrary, required=False)
    sensel_lib = _load_first([base + "\\LibSensel.dll"], windll.LoadLibrary)
elif platform_name == "Darwin":
    # libSensel.dylib links the decompressor itself; no separate preload needed.
    sensel_lib = _load_first([
        "/usr/local/lib/libSensel.dylib",
        "/opt/homebrew/lib/libSensel.dylib",
        "libSensel.dylib",
    ], cdll.LoadLibrary)
else:
    sensel_lib_decompress = _load_first([
        "/usr/local/lib/libSenselDecompress.so",
        "/usr/lib/libSenselDecompress.so",
    ], cdll.LoadLibrary, required=False)
    sensel_lib = _load_first([
        "/usr/local/lib/libsensel.so",
        "/usr/lib/libsensel.so",
        "libsensel.so",
    ], cdll.LoadLibrary)

# Exact signatures: ctypes otherwise truncates pointer-sized values and
# guesses argument conversions. Status returns are ints everywhere.
def _sig(name, restype, argtypes):
    fn = getattr(sensel_lib, name)
    fn.restype = restype
    fn.argtypes = argtypes
    return fn

_senselOpen               = _sig("senselOpen", c_int, [POINTER(c_void_p)])
_senselOpenDeviceByID     = _sig("senselOpenDeviceByID", c_int, [POINTER(c_void_p), c_ubyte])
_senselGetDeviceList      = _sig("senselGetDeviceList", c_int, [c_void_p])
_senselClose              = _sig("senselClose", c_int, [c_void_p])
_senselSoftReset          = _sig("senselSoftReset", c_int, [c_void_p])
_senselGetSensorInfo      = _sig("senselGetSensorInfo", c_int, [c_void_p, c_void_p])
_senselAllocateFrameData  = _sig("senselAllocateFrameData", c_int, [c_void_p, c_void_p])
_senselFreeFrameData      = _sig("senselFreeFrameData", c_int, [c_void_p, c_void_p])
_senselSetScanDetail      = _sig("senselSetScanDetail", c_int, [c_void_p, c_int])
_senselGetScanDetail      = _sig("senselGetScanDetail", c_int, [c_void_p, c_void_p])
_senselGetSupportedFrameContent = _sig("senselGetSupportedFrameContent", c_int, [c_void_p, c_void_p])
_senselSetFrameContent    = _sig("senselSetFrameContent", c_int, [c_void_p, c_ubyte])
_senselGetFrameContent    = _sig("senselGetFrameContent", c_int, [c_void_p, c_void_p])
_senselStartScanning      = _sig("senselStartScanning", c_int, [c_void_p])
_senselStopScanning       = _sig("senselStopScanning", c_int, [c_void_p])
_senselReadSensor         = _sig("senselReadSensor", c_int, [c_void_p])
_senselGetNumAvailableFrames = _sig("senselGetNumAvailableFrames", c_int, [c_void_p, c_void_p])
_senselGetFrame           = _sig("senselGetFrame", c_int, [c_void_p, c_void_p])
_senselSetLEDBrightness   = _sig("senselSetLEDBrightness", c_int, [c_void_p, c_ubyte, c_ushort])
_senselSetContactsMask    = _sig("senselSetContactsMask", c_int, [c_void_p, c_ubyte])
_senselGetContactsMask    = _sig("senselGetContactsMask", c_int, [c_void_p, c_void_p])
_senselReadReg            = _sig("senselReadReg", c_int, [c_void_p, c_ubyte, c_ubyte, c_void_p])
_senselWriteReg           = _sig("senselWriteReg", c_int, [c_void_p, c_ubyte, c_ubyte, c_void_p])
_senselReadRegVS          = _sig("senselReadRegVS", c_int, [c_void_p, c_ubyte, c_ubyte, c_void_p, c_void_p])
_senselWriteRegVS         = _sig("senselWriteRegVS", c_int, [c_void_p, c_ubyte, c_ubyte, c_void_p, c_void_p])
_senselGetBatteryStatus   = _sig("senselGetBatteryStatus", c_int, [c_void_p, c_void_p])
_senselGetBatteryPercentage = _sig("senselGetBatteryPercentage", c_int, [c_void_p, c_void_p])
_senselSetBaselineEnabled = _sig("senselSetBaselineEnabled", c_int, [c_void_p, c_ubyte])
_senselGetBaselineEnabled = _sig("senselGetBaselineEnabled", c_int, [c_void_p, c_void_p])
_senselSetBaselineIncreaseRate = _sig("senselSetBaselineIncreaseRate", c_int, [c_void_p, c_ushort])
_senselGetBaselineIncreaseRate = _sig("senselGetBaselineIncreaseRate", c_int, [c_void_p, c_void_p])
_senselSetBaselineDecreaseRate = _sig("senselSetBaselineDecreaseRate", c_int, [c_void_p, c_ushort])
_senselGetBaselineDecreaseRate = _sig("senselGetBaselineDecreaseRate", c_int, [c_void_p, c_void_p])
_senselSetSerialBlockEnabled = _sig("senselSetSerialBlockEnabled", c_int, [c_void_p, c_ubyte])
_senselGetSerialBlockEnabled = _sig("senselGetSerialBlockEnabled", c_int, [c_void_p, c_void_p])

class SenselSensorInfo(Structure):
    _fields_ = [("max_contacts", c_ubyte), 
                ("num_rows", c_ushort), 
                ("num_cols", c_ushort), 
                ("width", c_float), 
                ("height", c_float)] 

class SenselContact(Structure):
    _fields_ = [("content_bit_mask", c_ubyte), 
                ("id", c_ubyte), 
                ("state", c_int), 
                ("x_pos", c_float), 
                ("y_pos", c_float), 
                ("total_force", c_float), 
                ("area", c_float),
                ("orientation", c_float), 
                ("major_axis", c_float), 
                ("minor_axis", c_float), 
                ("delta_x", c_float),
                ("delta_y", c_float), 
                ("delta_force", c_float), 
                ("delta_area", c_float), 
                ("min_x", c_float),
                ("min_y", c_float), 
                ("max_x", c_float), 
                ("max_y", c_float),
                ("peak_x", c_float), 
                ("peak_y", c_float), 
                ("peak_force", c_float)] 

class SenselAccelData(Structure):
    _fields_ = [("x", c_int), 
                ("y", c_int), 
                ("z", c_int)] 

class SenselFrameData(Structure):
    _fields_ = [("content_bit_mask", c_ubyte),
                ("lost_frame_count", c_int), 
                ("n_contacts", c_ubyte), 
                ("contacts", POINTER(SenselContact)),
                ("force_array", POINTER(c_float)),
                ("labels_array", POINTER(c_ubyte)),
                ("accel_data", POINTER(SenselAccelData))]

class SenselDeviceID(Structure):
    _fields_ = [("idx", c_ubyte), 
                ("serial_num", c_ubyte*64), 
                ("com_port", c_ubyte*64)] 

class SenselDeviceList(Structure):
    _fields_ = [("num_devices", c_ubyte), 
                ("devices", SenselDeviceID*SENSEL_MAX_DEVICES)] 

def open():
    handle = c_void_p(0)
    error = _senselOpen(byref(handle))
    return (error, handle)

def getDeviceList():
    device_list = SenselDeviceList(0)
    for i in range(SENSEL_MAX_DEVICES):
        device_list.devices[i] = SenselDeviceID(0)
    error = _senselGetDeviceList(byref(device_list))
    return (error, device_list)

def openDeviceByID(idx):
    c_idx = c_ubyte(idx)
    handle = c_void_p(0)
    error = _senselOpenDeviceByID(byref(handle), c_idx)
    return (error, handle)

def close(handle):
    error = _senselClose(handle)
    return error
    
def softReset(handle):
    error = _senselSoftReset(handle)
    return error

def getSensorInfo(handle):
    info = SenselSensorInfo(0,0,0,0,0)
    error = _senselGetSensorInfo(handle, byref(info))
    return (error, info)

def allocateFrameData(handle):
    frame_pointer = POINTER(SenselFrameData)()
    error = _senselAllocateFrameData(handle, byref(frame_pointer))
    return (error, frame_pointer.contents)

def freeFrameData(handle, frame):
    error = _senselFreeFrameData(handle, byref(frame))
    return error

def setScanDetail(handle, detail):
    c_detail = c_int(detail)
    error = _senselSetScanDetail(handle, c_detail)
    return error

def getScanDetail(handle):
    detail = c_int(0)
    error = _senselGetScanDetail(handle, byref(detail))
    return (error, detail.value)

def getSupportedFrameContent(handle):
    content = c_ubyte(0)
    error = _senselGetSupportedFrameContent(handle, byref(content))
    return (error, content.value)

def setFrameContent(handle, content):
    c_content = c_ubyte(content)
    error = _senselSetFrameContent(handle, c_content)
    return error

def getFrameContent(handle):
    content = c_ubyte(0)
    error = _senselGetFrameContent(handle, byref(content))
    return (error, content.value)

def startScanning(handle):
    error = _senselStartScanning(handle)
    return error

def stopScanning(handle):
    error = _senselStopScanning(handle)
    return error

def readSensor(handle):
    error = _senselReadSensor(handle)
    return error

def getNumAvailableFrames(handle):
    num_frames = c_int(0)
    error = _senselGetNumAvailableFrames(handle, byref(num_frames))
    return (error, num_frames.value)

def getFrame(handle, frame):
    error = _senselGetFrame(handle, byref(frame))
    return error

def setLEDBrightness(handle, led_id, brightness):
    c_led_id = c_ubyte(led_id)
    c_brightness = c_ushort(brightness)
    error = _senselSetLEDBrightness(handle, c_led_id, c_brightness)
    return error;

def setContactsMask(handle, mask):
    c_mask = c_ubyte(mask)
    error = _senselSetContactsMask(handle, c_mask)
    return error

def getContactsMask(handle):
    mask = c_ubyte(0)
    error = _senselGetContactsMask(handle, byref(mask))
    return (error, mask.value)

def readReg(handle, reg, size):
    buf = (c_byte * size)()
    error = _senselReadReg(handle, c_ubyte(reg), c_ubyte(size), buf)
    return (error, buf)

def writeReg(handle, reg, size, data):
    buf = (c_ubyte * size)(*data)
    error = _senselWriteReg(handle, c_ubyte(reg), c_ubyte(size), buf)
    return error

def readRegVS(handle, reg, size):
    buf = (c_byte * size)()
    read_size = c_int(0)
    error = _senselReadRegVS(handle, c_ubyte(reg), c_ubyte(size), buf, byref(read_size))
    return (error, buf, read_size)

def writeRegVS(handle, reg, size, data):
    buf = (c_byte * size)(*data)
    write_size = c_int(0)
    error = _senselWriteRegVS(handle, c_ubyte(reg), c_ubyte(size), buf, byref(write_size))
    return (error, write_size)

def getBatteryStatus(handle):
    status = c_ubyte(0)
    error = _senselGetBatteryStatus(handle, byref(status))
    return (error, status.value)

def getBatteryPercentage(handle):
    pct = c_ubyte(0)
    error = _senselGetBatteryPercentage(handle, byref(pct))
    return (error, pct.value)

def setBaselineEnabled(handle, val):
    error = _senselSetBaselineEnabled(handle, c_ubyte(1 if val else 0))
    return error

def getBaselineEnabled(handle):
    val = c_ubyte(0)
    error = _senselGetBaselineEnabled(handle, byref(val))
    return (error, val.value)

def setBaselineIncreaseRate(handle, rate):
    error = _senselSetBaselineIncreaseRate(handle, c_ushort(rate))
    return error

def getBaselineIncreaseRate(handle):
    rate = c_ushort(0)
    error = _senselGetBaselineIncreaseRate(handle, byref(rate))
    return (error, rate.value)

def setBaselineDecreaseRate(handle, rate):
    error = _senselSetBaselineDecreaseRate(handle, c_ushort(rate))
    return error

def getBaselineDecreaseRate(handle):
    rate = c_ushort(0)
    error = _senselGetBaselineDecreaseRate(handle, byref(rate))
    return (error, rate.value)

def setSerialBlockEnabled(handle, val):
    error = _senselSetSerialBlockEnabled(handle, c_ubyte(1 if val else 0))
    return error

def getSerialBlockEnabled(handle):
    val = c_ubyte(0)
    error = _senselGetSerialBlockEnabled(handle, byref(val))
    return (error, val.value)
