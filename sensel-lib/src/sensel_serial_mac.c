/******************************************************************************************
* macOS serial backend for LibSensel
*
* Copyright (c) 2013-2017 Sensel, Inc. (original POSIX backend, sensel_serial_linux.c)
* Copyright (c) 2026 senseless contributors (macOS IOKit rewrite, MIT License)
*
* Merged backend: the senseless macOS rewrite (IOKit vendor-ID discovery, cu.*-only
* enumeration, TIOCEXCL exclusive access) combined with the reliability hardening of
* this repository's POSIX backend (receive FIFO for the macOS CDC-ACM byte-loss quirk,
* scan-disable probe recovery for devices left streaming by crashed clients).
*
* The Morph enumerates as a USB CDC-ACM device driven by macOS's built-in
* AppleUSBCDCACM driver — no kernel extension is required. This backend talks to it
* through the /dev/cu.* callout node.
*
* Differences from the upstream POSIX backend:
*   - Devices are discovered through IOKit by USB vendor ID (0x2C2F) instead of by
*     scanning /dev names, so each Morph is listed exactly once (upstream matched
*     both tty.usbmodem* and cu.usbmodem* and therefore listed every device twice)
*     and no other USB-serial devices receive stray probe bytes. Probing every
*     /dev/cu.usbmodem* is opt-in (SENSEL_PROBE_ALL=1); SENSEL_PORT forces a port.
*   - Bytes are always read from the kernel in large chunks into a receive FIFO:
*     requesting single bytes loses data on macOS CDC-ACM.
*   - The port is opened with TIOCEXCL so a second process cannot interleave traffic.
*   - Writes loop until all bytes are sent (the fd is non-blocking, so a large write
*     can be partial).
*   - A device left streaming by a crashed client is recovered by writing
*     SCAN_ENABLED=0, draining, and retrying the magic probe.
******************************************************************************************/

#include "sensel.h"
#include "sensel_device.h"
#include "sensel_serial.h"
#include "sensel_register.h"
#include "sensel_register_map.h"

#include <dirent.h>
#include <stdlib.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/select.h>
#include <termios.h>
#include <unistd.h>

#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/serial/IOSerialKeys.h>

#define SENSEL_USB_VID            0x2C2F
#define SENSEL_SERIAL_DIR         "/dev/"
#define SENSEL_SERIAL_TIMEOUT_SEC 0
#define SENSEL_SERIAL_TIMEOUT_US  (500 * 1000) //500 ms
#define SENSEL_WRITE_TIMEOUT_US   (1000 * 1000)
#define MAX_CANDIDATES            32
#define SERIAL_PATH_LEN           128

// Upstream API: the device list from the last scan is used by the Open*ByX functions.
static unsigned char    devices_scanned = 0;
static SenselDeviceList devlist;

////////////////////////////////////////////////////////////////////////////////
// I/O primitives

unsigned char senselSerialWrite(SenselSerialHandle *data, unsigned char *buf, int buf_len)
{
  int bytes_written = 0;

  while(bytes_written < buf_len)
  {
    int wr = (int)write(data->serial_fd, buf + bytes_written, buf_len - bytes_written);
    if(wr > 0)
    {
      bytes_written += wr;
      continue;
    }
    if(wr < 0 && errno == EINTR)
      continue;
    if(wr < 0 && (errno == EAGAIN || errno == EWOULDBLOCK))
    {
      fd_set write_fds;
      struct timeval timeout = { 0, SENSEL_WRITE_TIMEOUT_US };
      FD_ZERO(&write_fds);
      FD_SET(data->serial_fd, &write_fds);
      if(select(data->serial_fd + 1, NULL, &write_fds, NULL, &timeout) > 0)
        continue;
    }
    return 0;
  }

  return 1;
}

int senselSerialReadAvailable(SenselSerialHandle *data, unsigned char *buf, int buf_len)
{
  fd_set read_fds;

  // Serve buffered bytes first; only hit the kernel when the FIFO is empty.
  if(data->rx_pos < data->rx_len)
  {
    int avail0 = data->rx_len - data->rx_pos;
    int n0 = avail0 < buf_len ? avail0 : buf_len;
    memcpy(buf, data->rx_buf + data->rx_pos, n0);
    data->rx_pos += n0;
    return n0;
  }

  FD_ZERO(&read_fds);
  FD_SET(data->serial_fd, &read_fds);

  //select() changes timeout value, so we need this on every call to readAvailable
  struct timeval timeout;
  timeout.tv_sec  = SENSEL_SERIAL_TIMEOUT_SEC;
  timeout.tv_usec = SENSEL_SERIAL_TIMEOUT_US;

  //select() uses fd + 1
  int ret = select(data->serial_fd + 1, &read_fds, NULL, NULL, &timeout);

  if(ret == -1) //Select error
  {
    perror("Error on select()");
    return -1;
  }
  else if (ret > 0) //We have bytes to read!
  {
    // Always read as much as the FIFO can hold: requesting single bytes
    // from the kernel loses data on macOS CDC-ACM.
    ret = (int)read(data->serial_fd, data->rx_buf, sizeof(data->rx_buf));

    if(ret < 0)
    {
      if(errno == EAGAIN || errno == EINTR)
        return 0;
      perror("read returned -1");
      return -1;
    }

    data->rx_len = ret;
    data->rx_pos = 0;
  }
  else //No data available after timeout
  {
    return 0;
  }

  int avail = data->rx_len - data->rx_pos;
  int n = avail < buf_len ? avail : buf_len;
  memcpy(buf, data->rx_buf + data->rx_pos, n);
  data->rx_pos += n;
  return n;
}

unsigned char senselSerialReadBytes(SenselSerialHandle *data, unsigned char *buf, int buf_len)
{
  int bytes_left = buf_len;

  while(bytes_left > 0)
  {
    int bytes_read = senselSerialReadAvailable(data, buf, bytes_left);
    if(bytes_read <= 0)
      return 0;
    buf        += bytes_read;
    bytes_left -= bytes_read;
  }
  return 1;
}

int senselSerialGetAvailable(SenselSerialHandle *data)
{
  int bytes_avail = 0;

  // Bytes already pulled into the receive FIFO are invisible to FIONREAD.
  int buffered = data->rx_len - data->rx_pos;
  if(ioctl(data->serial_fd, FIONREAD, &bytes_avail) < 0)
    return buffered;
  return bytes_avail + buffered;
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

void senselSerialClose(SenselSerialHandle *data)
{
  if(data->serial_fd != -1)
  {
    ioctl(data->serial_fd, TIOCNXCL);
    close(data->serial_fd);
    data->serial_fd = -1;
  }
}

////////////////////////////////////////////////////////////////////////////////
// Open + probe

static unsigned char probeMagic(SenselSerialHandle *data)
{
  char magic[7];

  magic[6] = '\0';

  if(_senselReadReg(NULL, data, 0x00, SENSEL_MAGIC_LEN, (unsigned char *)magic) != SENSEL_OK)
    return 0;
  return strcmp(magic, SENSEL_MAGIC) == 0;
}

static unsigned char serialOpenPath(SenselSerialHandle *data, const char *path)
{
  struct termios options;

  if(!data || !path)
    return 0;

  data->serial_fd = open(path, O_RDWR | O_NONBLOCK | O_NOCTTY);
  if(data->serial_fd == -1)
    return 0;

  data->rx_len = 0;
  data->rx_pos = 0;

  // Exclusive access: a second process must not interleave traffic on the port.
  if(ioctl(data->serial_fd, TIOCEXCL) == -1)
  {
    close(data->serial_fd);
    data->serial_fd = -1;
    return 0;
  }

  if(tcgetattr(data->serial_fd, &options) != 0)
    goto error;

  options.c_iflag &= ~(IGNBRK | BRKINT | PARMRK | ISTRIP
      | INLCR | IGNCR | ICRNL | IXON);
  options.c_oflag &= ~OPOST;
  options.c_lflag &= ~(ECHO | ECHONL | ICANON | ISIG | IEXTEN);
  options.c_cflag &= ~(CSIZE | PARENB);
  options.c_cflag |= CS8;
  options.c_cflag |= (CLOCAL | CREAD);
  options.c_cflag &= ~(CRTSCTS | CSTOPB);
  options.c_cc[VMIN]  = 0;
  options.c_cc[VTIME] = 0;

  if(cfsetispeed(&options, B115200) != 0 ||
     cfsetospeed(&options, B115200) != 0 ||
     tcsetattr(data->serial_fd, TCSANOW, &options) != 0)
    goto error;

  senselSerialFlushInput(data);
  if(probeMagic(data))
    return 1;

  // A previous client may have died while scanning, leaving the device
  // streaming frames that drown out any register response. Register writes
  // do reach the device even while streaming, but their ack cannot be parsed
  // out of the frame flood — so the write result is ignored here. In-flight
  // and USB-buffered frames also keep arriving long after the device stops,
  // which is what a single fixed 50 ms drain cannot cover. Instead, rewrite
  // scan-disable periodically while draining continuously, and wait until
  // the wire has gone genuinely quiet (no bytes for a quiet window) before
  // probing. Bounded to roughly 2 seconds total; scanning is rare and IOKit
  // discovery only ever probes genuine Sensel devices, so the cost is
  // acceptable.
  {
    unsigned char scan_off = 0;
    int quiet_us = 0;
    int elapsed_us = 0;
    int since_write_us = 1000 * 1000; // force an immediate first write

    while(elapsed_us < 2000 * 1000)
    {
      if(since_write_us >= 100 * 1000)
      {
        _senselWriteReg(NULL, data, SENSEL_REG_SCAN_ENABLED, 1, &scan_off);
        senselSerialFlushInput(data); // drop ack garbage the write transaction consumed into the FIFO
        since_write_us = 0;
      }

      if(senselSerialGetAvailable(data) > 0)
      {
        unsigned char drain[256];
        while(senselSerialReadAvailable(data, drain, sizeof(drain)) > 0)
          ;
        quiet_us = 0;
      }
      else
        quiet_us += 10 * 1000;

      if(quiet_us >= 150 * 1000)
        break; // wire genuinely quiet: stream stopped and stragglers drained

      usleep(10 * 1000);
      elapsed_us += 10 * 1000;
      since_write_us += 10 * 1000;
    }

    senselSerialFlushInput(data);
    if(probeMagic(data))
      return 1;
  }

error:
  ioctl(data->serial_fd, TIOCNXCL);
  close(data->serial_fd);
  data->serial_fd = -1;
  return 0;
}

////////////////////////////////////////////////////////////////////////////////
// Discovery

static int cfNumberToInt(CFTypeRef ref, int *out)
{
  if(!ref || CFGetTypeID(ref) != CFNumberGetTypeID())
    return 0;
  return CFNumberGetValue((CFNumberRef)ref, kCFNumberIntType, out);
}

// Fill `paths` with /dev/cu.* nodes whose USB ancestor has Sensel's vendor ID.
// Returns the number found, or -1 if the IOKit registry could not be queried.
static int findCandidatesIOKit(char paths[][SERIAL_PATH_LEN], int max)
{
  CFMutableDictionaryRef match;
  io_iterator_t          iter;
  io_object_t            service;
  int                    count = 0;

  match = IOServiceMatching(kIOSerialBSDServiceValue);
  if(!match)
    return -1;
  CFDictionarySetValue(match, CFSTR(kIOSerialBSDTypeKey), CFSTR(kIOSerialBSDAllTypes));

  if(IOServiceGetMatchingServices(MACH_PORT_NULL, match, &iter) != KERN_SUCCESS)
    return -1;

  while((service = IOIteratorNext(iter)) && count < max)
  {
    CFTypeRef vid_ref = IORegistryEntrySearchCFProperty(service, kIOServicePlane, CFSTR("idVendor"),
                                                        kCFAllocatorDefault,
                                                        kIORegistryIterateRecursively | kIORegistryIterateParents);
    int vid = 0;

    if(cfNumberToInt(vid_ref, &vid) && vid == SENSEL_USB_VID)
    {
      CFTypeRef path_ref = IORegistryEntryCreateCFProperty(service, CFSTR(kIOCalloutDeviceKey),
                                                           kCFAllocatorDefault, 0);
      if(path_ref && CFGetTypeID(path_ref) == CFStringGetTypeID() &&
         CFStringGetCString((CFStringRef)path_ref, paths[count], sizeof(paths[count]), kCFStringEncodingUTF8))
      {
        count++;
      }
      if(path_ref)
        CFRelease(path_ref);
    }
    if(vid_ref)
      CFRelease(vid_ref);
    IOObjectRelease(service);
  }
  IOObjectRelease(iter);
  return count;
}

// Fallback: every /dev/cu.usbmodem* node (probed later with the magic register).
static int findCandidatesDev(char paths[][SERIAL_PATH_LEN], int max)
{
  DIR           *d = opendir(SENSEL_SERIAL_DIR);
  struct dirent *ent;
  int           count = 0;

  if(!d)
    return 0;
  while((ent = readdir(d)) != NULL && count < max)
  {
    if(strncmp(ent->d_name, "cu.usbmodem", 11) == 0)
    {
      snprintf(paths[count], sizeof(paths[count]), "%s%s", SENSEL_SERIAL_DIR, ent->d_name);
      count++;
    }
  }
  closedir(d);
  return count;
}

// Candidate ports, in order of preference:
//   1. $SENSEL_PORT, if set (e.g. /dev/cu.usbmodem1234561) — used as-is.
//   2. Serial nodes whose USB device has Sensel's vendor ID (IOKit).
//   3. Only if IOKit cannot be queried, or $SENSEL_PROBE_ALL=1: every /dev/cu.usbmodem*.
//      This sends a Sensel register read to each port, so it is not done by default —
//      other USB-serial devices (Arduinos, printers, ...) should not receive stray bytes.
static int findCandidates(char paths[][SERIAL_PATH_LEN], int max)
{
  const char *port      = getenv("SENSEL_PORT");
  const char *probe_all = getenv("SENSEL_PROBE_ALL");
  int n;

  if(port && *port && max > 0)
  {
    snprintf(paths[0], SERIAL_PATH_LEN, "%s", port);
    return 1;
  }
  n = findCandidatesIOKit(paths, max);
  if(n < 0 || (probe_all && strcmp(probe_all, "1") == 0))
    n = findCandidatesDev(paths, max);
  return n;
}

////////////////////////////////////////////////////////////////////////////////
// Upstream entry points

unsigned char senselSerialOpen2(SenselSerialHandle *data, char* file_name)
{
  return serialOpenPath(data, file_name);
}

unsigned char senselSerialOpen(SenselSerialHandle *data, char* com_port)
{
  char paths[MAX_CANDIDATES][SERIAL_PATH_LEN];
  int  n, i;

  if(com_port != NULL)
    return serialOpenPath(data, com_port);

  n = findCandidates(paths, MAX_CANDIDATES);
  for(i = 0; i < n; i++)
    if(serialOpenPath(data, paths[i]))
      return 1;
  return 0;
}

unsigned char senselSerialOpenDeviceByID(SenselSerialHandle *data, unsigned char idx)
{
  int i;

  if(!devices_scanned)
  {
    printf("senselSerialOpenDeviceByID. Need to call senselGetDeviceList first\n");
    return 0;
  }

  for(i = 0; i < devlist.num_devices; i++)
  {
    if(devlist.devices[i].idx == idx)
      return serialOpenPath(data, (char*)devlist.devices[i].com_port);
  }
  return 0;
}

unsigned char senselSerialOpenDeviceBySerialNum(SenselSerialHandle *data, char *serial_num)
{
  int i;

  if(!devices_scanned)
  {
    printf("senselSerialOpenDeviceBySerialNum. Need to call senselGetDeviceList first\n");
    return 0;
  }

  for(i = 0; i < devlist.num_devices; i++)
  {
    if(!strcmp((char *)serial_num, (char *)devlist.devices[i].serial_num))
      return serialOpenPath(data, (char*)devlist.devices[i].com_port);
  }
  return 0;
}

unsigned char senselSerialOpenDeviceByComPort(SenselSerialHandle *data, char *com_port)
{
  if(!com_port)
    return 0;
  return serialOpenPath(data, com_port);
}

int senselSerialScan(SenselDeviceList *list)
{
  char               paths[MAX_CANDIDATES][SERIAL_PATH_LEN];
  SenselSerialHandle serial;
  unsigned char      num_devices = 0;
  int                n, i, j;

  memset(&devlist, 0, sizeof(devlist));
  serial.serial_fd = -1;

  n = findCandidates(paths, MAX_CANDIDATES);

  for(i = 0; i < n && num_devices < SENSEL_MAX_DEVICES; i++)
  {
    SenselDeviceID *devid = &devlist.devices[num_devices];
    unsigned int   num_chars = 0;

    if(!serialOpenPath(&serial, paths[i]))
      continue;

    if(_senselReadRegVS(NULL, &serial, SENSEL_REG_DEVICE_SERIAL_NUMBER, sizeof(devid->serial_num) - 1,
                        (unsigned char*)devid->serial_num, &num_chars) != SENSEL_OK)
    {
      senselSerialClose(&serial);
      continue;
    }

    // Firmware reports a 16-byte serial of which only 13 bytes are valid; padding is 0xFF.
    for(j = 0; j < (int)num_chars; j++)
      if(devid->serial_num[j] == 0xFF)
        devid->serial_num[j] = 0;
    devid->serial_num[num_chars] = 0;
    devid->idx = num_devices;
    snprintf((char*)devid->com_port, sizeof(devid->com_port), "%s", paths[i]);
    devlist.num_devices = ++num_devices;

    senselSerialClose(&serial);
  }

  devices_scanned = true;
  memcpy(list, &devlist, sizeof(SenselDeviceList));
  return num_devices;
}
