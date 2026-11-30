/******************************************************************************************
* MIT License
*
* Copyright (c) 2013-2017 Sensel, Inc.
*
* Permission is hereby granted, free of charge, to any person obtaining a copy
* of this software and associated documentation files (the "Software"), to deal
* in the Software without restriction, including without limitation the rights
* to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
* copies of the Software, and to permit persons to whom the Software is
* furnished to do so, subject to the following conditions:
*
* The above copyright notice and this permission notice shall be included in all
* copies or substantial portions of the Software.
*
* THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
* IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
* FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
* AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
* LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
* OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
* SOFTWARE.
******************************************************************************************/

// sensel_serial_win.c: Windows serial communication
//
// Hardened relative to the original upstream backend:
//   - COM port names are read with the ANSI registry API instead of manual
//     wide-char picking, and normalized so both "COM5" and "\\.\COM5" work.
//   - Devices left streaming by a crashed client are recovered by writing
//     SCAN_ENABLED=0, draining, and retrying the magic probe (same recovery
//     as the POSIX backends).
//   - Handle leaks fixed: the serial handle is closed when serial-number
//     validation fails, and the SetupAPI device list is always destroyed.
//   - The scan no longer leaks stale entries across repeated scans.
//   - Writes loop until all bytes are sent.

#include <windows.h>
#include <stdio.h>
#include <tchar.h>
#include <setupapi.h>
#include <devpkey.h>
#include "sensel_serial.h"
#include "sensel_register.h"
#include "sensel_register_map.h"
#include "sensel_device_vidpid.h"

#define SENSEL_COM_PORT_PREFIX "\\\\.\\"

unsigned char devices_scanned = false;
SenselDeviceList devlist;

// Normalize a user-supplied port name into a device path CreateFile accepts:
// "COM5" -> "\\.\COM5", "\\.\COM5" unchanged, anything else unchanged.
static void normalizePortName(const char *com_port, char *out, int out_size)
{
  if (_strnicmp(com_port, "\\\\.\\", 4) == 0 || strstr(com_port, "\\") != NULL)
    _snprintf(out, out_size, "%s", com_port);
  else
    _snprintf(out, out_size, "%s%s", SENSEL_COM_PORT_PREFIX, com_port);
  out[out_size - 1] = '\0';
}

static unsigned char probeMagic(SenselSerialHandle *data)
{
  char magic[7];

  magic[6] = '\0';

  if(_senselReadReg(NULL, data, 0x00, SENSEL_MAGIC_LEN, (unsigned char*)magic) != SENSEL_OK)
    return false;
  return strcmp(magic, SENSEL_MAGIC) == 0;
}

static
unsigned char senselSerialOpen2(SenselSerialHandle *data, char* com_port)
{
  DCB           dcb;
  COMMTIMEOUTS  timeouts;
  BOOL          fSuccess;
  char          full_port_name[100];

  normalizePortName(com_port, full_port_name, sizeof(full_port_name));

  data->serial_handle = CreateFileA(full_port_name,
                                    GENERIC_READ | GENERIC_WRITE,
                                    0,                            // must be opened with exclusive-access
                                    NULL,                         // no security attributes
                                    OPEN_EXISTING,                // must use OPEN_EXISTING
                                    FILE_ATTRIBUTE_NORMAL,        // not overlapped I/O
                                    NULL                          // hTemplate must be NULL for comm devices
                                    );

  if (data->serial_handle == INVALID_HANDLE_VALUE)
  {
    return false;
  }

  // Build on the current configuration, and skip setting the size
  // of the input and output buffers with SetupComm.
  fSuccess = GetCommState(data->serial_handle, &dcb);
  if (!fSuccess)
  {
    printf ("GetCommState failed with error %d.\n", GetLastError());
    senselSerialClose(data);
    return false;
  }

  // Fill in DCB: 115,200 bps, 8 data bits, no parity, and 1 stop bit.
  dcb.BaudRate  = CBR_115200;    // set the baud rate
  dcb.ByteSize  = 8;             // data size, xmit, and rcv
  dcb.Parity    = NOPARITY;      // no parity bit
  dcb.StopBits  = ONESTOPBIT;    // one stop bit

  // The following settings are probably not necessary
  dcb.DCBlength       = sizeof(dcb);
  dcb.fBinary         = TRUE;
  dcb.fDtrControl     = DTR_CONTROL_DISABLE;
  dcb.fRtsControl     = RTS_CONTROL_DISABLE;
  dcb.fOutxCtsFlow    = FALSE;
  dcb.fOutxDsrFlow    = FALSE;
  dcb.fDsrSensitivity = FALSE;
  dcb.fAbortOnError   = TRUE;

  fSuccess = SetCommState(data->serial_handle, &dcb);
  if (!fSuccess)
  {
    printf("SetCommState failed with error %d.\n", GetLastError());
    senselSerialClose(data);
    return false;
  }

  GetCommTimeouts(data->serial_handle, &timeouts);

  timeouts.ReadIntervalTimeout        = 50; // If 50ms elapses after the last byte read, the read function times out
  timeouts.ReadTotalTimeoutConstant   = 50; // For each byte that we try to read, allow a maximum of 50ms...
  timeouts.ReadTotalTimeoutMultiplier = 10; // Plus a constant delay of 10ms
  timeouts.WriteTotalTimeoutConstant  = 50; // For each byte that we try to write, allow a maximum of 50ms...
  timeouts.WriteTotalTimeoutMultiplier= 10; // Plus a constant delay of 10ms

  if(!SetCommTimeouts(data->serial_handle, &timeouts))
  {
    printf("SetCommTimeouts failed.");
  }

  // Flush out any characters that might be in the serial receive buffer
  senselSerialFlushInput(data);

  if(probeMagic(data))
    return true;

  // A previous client may have died while scanning, leaving the device
  // streaming frames that drown out any register response. Ask the device
  // to stop scanning (the write itself is understood even while streaming),
  // wait for the frames in flight to arrive, drain them, and retry.
  {
    // Silence-detection recovery (see the macOS backend for the full
    // rationale): rewrite scan-disable periodically while draining, probe
    // only after the wire has been quiet for a quiet window, ~2 s budget.
    unsigned char scan_off = 0;
    int quiet_ms = 0;
    int elapsed_ms = 0;
    int since_write_ms = 1000;

    while(elapsed_ms < 2000)
    {
      if(since_write_ms >= 100)
      {
        _senselWriteReg(NULL, data, SENSEL_REG_SCAN_ENABLED, 1, &scan_off);
        senselSerialFlushInput(data);
        since_write_ms = 0;
      }

      if(senselSerialGetAvailable(data) > 0)
      {
        unsigned char drain[256];
        while(senselSerialReadAvailable(data, drain, sizeof(drain)) > 0)
          ;
        quiet_ms = 0;
      }
      else
        quiet_ms += 10;

      if(quiet_ms >= 150)
        break;

      Sleep(10);
      elapsed_ms += 10;
      since_write_ms += 10;
    }

    senselSerialFlushInput(data);
    if(probeMagic(data))
      return true;
  }

  senselSerialClose(data);
  return false;
}

// Enumerate the COM port names of all supported Sensel devices into
// ports (each at most port_len bytes). Returns the number of devices found.
static int findSenselComPorts(char ports[][32], int max_ports)
{
  unsigned        index;
  unsigned        devtypeidx;
  HDEVINFO        hDevInfo;
  SP_DEVINFO_DATA DeviceInfoData;
  TCHAR           HardwareID[1024];
  int             count = 0;

  // List all connected USB devices
  hDevInfo = SetupDiGetClassDevs(NULL, TEXT("USB"), NULL, DIGCF_PRESENT | DIGCF_ALLCLASSES);
  if (hDevInfo == INVALID_HANDLE_VALUE)
    return -1;

  for (index = 0; count < max_ports; index++) {
    DeviceInfoData.cbSize = sizeof(DeviceInfoData);
    if (!SetupDiEnumDeviceInfo(hDevInfo, index, &DeviceInfoData)) {
      break;     // no more devices
    }

    SetupDiGetDeviceRegistryProperty(hDevInfo, &DeviceInfoData, SPDRP_HARDWAREID, NULL, (BYTE*)HardwareID, sizeof(HardwareID), NULL);

    for (devtypeidx = 0; devtypeidx < NUM_SUPPORTED_DEVS; devtypeidx++)
    {
      if (_tcsstr(HardwareID, _T(supported_devices[devtypeidx].vidpidstr)))
      {
        HKEY  hKeyDevice = SetupDiOpenDevRegKey(hDevInfo, &DeviceInfoData, DICS_FLAG_GLOBAL, 0, DIREG_DEV, KEY_READ);
        char  port_name[32];
        DWORD dwSize = sizeof(port_name);
        DWORD dwType = 0;

        if (hKeyDevice == INVALID_HANDLE_VALUE)
          continue;

        // The ANSI registry API performs the wide-char conversion for us.
        // The registry value may lack a terminator, so the buffer is zeroed.
        memset(port_name, 0, sizeof(port_name));
        if (RegQueryValueExA(hKeyDevice, "PortName", NULL, &dwType, (LPBYTE)port_name, &dwSize) == ERROR_SUCCESS &&
            dwSize > 1 && dwSize <= sizeof(port_name))
        {
          port_name[sizeof(port_name) - 1] = '\0';
          _snprintf(ports[count], 32, "%s", port_name);
          ports[count][31] = '\0';
          count++;
        }
        RegCloseKey(hKeyDevice);
      }
    }
  }

  SetupDiDestroyDeviceInfoList(hDevInfo);
  return count;
}

int senselSerialScan(SenselDeviceList *list)
{
  char                ports[SENSEL_MAX_DEVICES][32];
  int                 num_ports;
  int                 i;
  SenselSerialHandle  serial;
  unsigned char       num_devices = 0;

  memset(&devlist, 0, sizeof(devlist));

  num_ports = findSenselComPorts(ports, SENSEL_MAX_DEVICES);
  if (num_ports < 0)
    num_ports = 0;

  for (i = 0; i < num_ports && num_devices < SENSEL_MAX_DEVICES; i++)
  {
    SenselDeviceID *devid = &devlist.devices[num_devices];
    unsigned int   num_chars = 0;

    serial.serial_handle = INVALID_HANDLE_VALUE;
    if (!senselSerialOpen2(&serial, ports[i]))
      continue;

    if (_senselReadRegVS(NULL, &serial, SENSEL_REG_DEVICE_SERIAL_NUMBER, sizeof(devid->serial_num) - 1,
                         devid->serial_num, &num_chars) != SENSEL_OK)
    {
      senselSerialClose(&serial);
      continue;
    }
    senselSerialClose(&serial);

    // TODO: This is an issue in the firmware code where although the firmware reports a 16 byte long serial, only 13
    //       of them are actually valid. As a consequence, scan through the string and replace 0xFF with 0.
    if(num_chars >= sizeof(devid->serial_num))
      num_chars = sizeof(devid->serial_num) - 1;
    for (unsigned int j = 0; j < num_chars; j++)
      devid->serial_num[j] = (devid->serial_num[j] == 0xFF) ? 0 : devid->serial_num[j];

    devid->idx = num_devices;
    devid->serial_num[num_chars] = 0;
    _snprintf((char*)devid->com_port, sizeof(devid->com_port), "%s", ports[i]);
    devid->com_port[sizeof(devid->com_port) - 1] = 0;
    devlist.num_devices = ++num_devices;
  }

  devices_scanned = true;
  memcpy(list, &devlist, sizeof(SenselDeviceList));
  return num_devices;
}

unsigned char senselSerialOpen(SenselSerialHandle *data, char* com_port)
{
  char ports[SENSEL_MAX_DEVICES][32];
  int  num_ports, i;

  if(com_port != NULL)
  {
    return senselSerialOpen2(data, com_port);
  }

  num_ports = findSenselComPorts(ports, SENSEL_MAX_DEVICES);
  if (num_ports < 0)
    return false;

  for (i = 0; i < num_ports; i++)
    if (senselSerialOpen2(data, ports[i]))
      return true;
  return false;
}

void senselSerialFlushInput(SenselSerialHandle *data)
{
  int           bytes_read = 0;
  unsigned char buf[128];
  int           iterations = 0;

  // Read while there are bytes available, but bounded: a continuously
  // streaming device never goes silent, and without a bound this loop
  // livelocks — wedged-device recovery then never even engages because
  // the probe's flush never returns. 64 iterations x 128 bytes covers
  // any realistic in-flight residue (8 KB) while always terminating.
  do
  {
    bytes_read = senselSerialReadAvailable(data, buf, 128);
  }
  while(bytes_read > 0 && ++iterations < 64);
}

unsigned char senselSerialOpenDeviceByID(SenselSerialHandle *data, unsigned char idx)
{
  int i;

  if (!devices_scanned)
  {
    printf("senselSerialOpenDeviceByID. Need to call senselGetDeviceList first\n");
    return false;
  }

  for (i = 0; i < devlist.num_devices; i++)
  {
    if (devlist.devices[i].idx == idx)
      return senselSerialOpen2(data, (char*)devlist.devices[i].com_port);
  }
  return false;
}

unsigned char senselSerialOpenDeviceBySerialNum(SenselSerialHandle *data, char *serial_num)
{
  int i;

  if (!devices_scanned)
  {
    printf("senselSerialOpenDeviceBySerialNum. Need to call senselGetDeviceList first\n");
    return false;
  }

  for (i = 0; i < devlist.num_devices; i++)
  {
    if (!strcmp((char *)serial_num, (char *)devlist.devices[i].serial_num))
      return senselSerialOpen2(data, (char*)devlist.devices[i].com_port);
  }
  return false;
}

unsigned char senselSerialOpenDeviceByComPort(SenselSerialHandle *data, char *com_port)
{
  if(!com_port)
    return false;
  return senselSerialOpen2(data, com_port);
}

unsigned char senselSerialWrite(SenselSerialHandle *data, unsigned char* buf, int bufLen)
{
  int written = 0;

  while (written < bufLen)
  {
    DWORD dwBytesWritten = 0;
    if(!WriteFile(data->serial_handle, buf + written, bufLen - written, &dwBytesWritten, NULL))
      return false;
    if(dwBytesWritten == 0)
      return false;
    written += (int)dwBytesWritten;
  }
  return true;
}

// Reads as many bytes as available, up to bufLen, returns number of bytes read or -1 on error
int senselSerialReadAvailable(SenselSerialHandle *data, unsigned char* buf, int bufLen)
{
  DWORD dwBytesRead = 0;

  if (!ReadFile(data->serial_handle, buf, bufLen, &dwBytesRead, NULL))
  {
    return -1;
  }

  return (int)dwBytesRead;
}

// Reads a requested number of bytes, returns true on success, false on failure
unsigned char senselSerialReadBytes(SenselSerialHandle *data, unsigned char* buf, int bufLen)
{
  int max_attempts  = 3;
  int attempts      = 0;

  do
  {
    int bytes_read = senselSerialReadAvailable(data, buf, bufLen);
    if(bytes_read == -1) return false;
    buf += bytes_read;
    bufLen -= bytes_read;

    if(bytes_read == 0)
      attempts++;

    if(attempts >= max_attempts)
    {
      return false;
    }
  }
  while(bufLen > 0);

  return true;
}

int senselSerialGetAvailable(SenselSerialHandle *data)
{
  COMSTAT comStatStruct;

  if(!ClearCommError(data->serial_handle, 0, &comStatStruct))
  {
    printf("SENSEL ERROR: Could not get number of available bytes on serial port.\n");
    return 0;
  }

  return comStatStruct.cbInQue;
}

void senselSerialClose(SenselSerialHandle *data)
{
  if(data->serial_handle != INVALID_HANDLE_VALUE)
  {
    CloseHandle(data->serial_handle);
    data->serial_handle = INVALID_HANDLE_VALUE;
  }
}
