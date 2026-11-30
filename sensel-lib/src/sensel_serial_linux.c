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

#include "sensel.h"
#include "sensel_device.h"
#include "sensel_serial.h"
#include "sensel_register.h"
#include "sensel_register_map.h"
#include <fcntl.h>
#include <unistd.h>
#include <stdio.h>
#include <termios.h>
#include <dirent.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/select.h>
#include <errno.h>

#define SENSEL_SERIAL_DIR "/dev/"

//TODO: Add a separate for flushing data
#define SENSEL_SERIAL_TIMEOUT_SEC       0
#define SENSEL_SERIAL_TIMEOUT_US        (500 * 1000) //500 ms

//TODO: This list does not get updated on disconnects
unsigned char    devices_scanned = 0;
SenselDeviceList devlist;

unsigned char senselSerialWrite(SenselSerialHandle *data, unsigned char *buf, int buf_len)
{
  int bytes_written = 0;

  while(bytes_written < buf_len)
  {
    int wr = (int)write(data->serial_fd, buf + bytes_written,
                        (size_t)(buf_len - bytes_written));
    if(wr > 0)
    {
      bytes_written += wr;
      continue;
    }
    if(wr < 0 && errno == EINTR)
      continue;
    return 0;
  }

  //THIS CAUSES READ FAILURE IN MAC OSX!!! tcflush(data->serial_fd, TCOFLUSH);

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
    ret = read(data->serial_fd, data->rx_buf, sizeof(data->rx_buf));

    if(ret < 0)
    {
      perror("read returned -1");
      return -1;
    }

    data->rx_len = ret;
    data->rx_pos = 0;
  }
  else //No data available after timeout
  {
    printf("[fd:%d] select() timedout with no data, ret=%d\n", data->serial_fd, ret);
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
  int max_attempts    = 1;
  int failed_attempts = 0;
  int bytes_left      = buf_len;

  do
  {
    int bytes_read = senselSerialReadAvailable(data, buf, bytes_left);

    if(bytes_read <= 0)
    {
      failed_attempts++;
    }
    else
    {
      buf += bytes_read;
      bytes_left -= bytes_read;
    }

    if(failed_attempts >= max_attempts)
    {
      return 0;
    }
  }
  while(bytes_left > 0);

  return 1;
}

// TODO: I have not tested this on Linux!!!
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

static unsigned char probeMagic(SenselSerialHandle *data)
{
  char magic[7];

  magic[6] = '\0';

  if(_senselReadReg(NULL, data, 0x00, SENSEL_MAGIC_LEN, (unsigned char *)magic) != SENSEL_OK)
    return 0;
  return strcmp(magic, SENSEL_MAGIC) == 0;
}

unsigned char senselSerialOpen2(SenselSerialHandle *data, char* file_name)
{
  struct termios options;

  if(!data || !file_name)
    return 0;

  data->serial_fd = open(file_name, O_RDWR | O_NONBLOCK | O_NOCTTY);

  if(data->serial_fd == -1)
  {
    return 0;
  }

  data->rx_len = 0;
  data->rx_pos = 0;

  if(tcgetattr(data->serial_fd, &options) != 0)
    goto error;

  options.c_iflag &= ~(IGNBRK | BRKINT | PARMRK | ISTRIP
      | INLCR | IGNCR | ICRNL | IXON);
  options.c_oflag &= ~OPOST;
  options.c_lflag &= ~(ECHO | ECHONL | ICANON | ISIG | IEXTEN);
  options.c_cflag &= ~(CSIZE | PARENB);
  options.c_cflag |= CS8;

  if(cfsetispeed(&options, B115200) != 0 ||
     cfsetospeed(&options, B115200) != 0 ||
     tcsetattr(data->serial_fd, TCSANOW, &options) != 0)
    goto error;

  senselSerialFlushInput(data);
  if(probeMagic(data))
    return 1;

  // A previous client may have died while scanning, leaving the device
  // streaming frames that drown out any register response. Ask the device
  // to stop scanning (the write itself is understood even while streaming),
  // wait for the frames in flight to arrive, drain them, and retry.
  // Silence-detection recovery (see the macOS backend for the full
  // rationale): rewrite scan-disable periodically while draining, probe only
  // after the wire has been quiet for a quiet window, bounded to ~2 seconds.
  {
    unsigned char scan_off = 0;
    int quiet_us = 0;
    int elapsed_us = 0;
    int since_write_us = 1000 * 1000;

    while(elapsed_us < 2000 * 1000)
    {
      if(since_write_us >= 100 * 1000)
      {
        _senselWriteReg(NULL, data, SENSEL_REG_SCAN_ENABLED, 1, &scan_off);
        senselSerialFlushInput(data);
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
        break;

      usleep(10 * 1000);
      elapsed_us += 10 * 1000;
      since_write_us += 10 * 1000;
    }

    senselSerialFlushInput(data);
    if(probeMagic(data))
      return 1;
  }

error:
  close(data->serial_fd);
  data->serial_fd = -1;
  return 0;
}

unsigned char senselSerialOpen(SenselSerialHandle *data, char* com_port)
{
  DIR           *d;
  struct dirent *dir;
  char          file_name[512];
  unsigned char found_sensor = 0;

  if(com_port != NULL)
  {
    return senselSerialOpen2(data, com_port);
  }

  d = opendir(SENSEL_SERIAL_DIR);
  if(!d)
  {
    printf("Could not open %s directory.", SENSEL_SERIAL_DIR);
    return 0;
  }

  while((dir = readdir(d)) != 0)
  {
    if(strstr(dir->d_name, "morph") ||
       strstr(dir->d_name, "squirt") ||
       strstr(dir->d_name, "ttyACM"))
    {
      if(snprintf(file_name, sizeof(file_name), "%s%s",
                  SENSEL_SERIAL_DIR, dir->d_name) >= (int)sizeof(file_name))
        continue;

      found_sensor = senselSerialOpen2(data, file_name);
      if(found_sensor)
      {
        break;
      }
    }
  }
  closedir(d);

  return found_sensor;
}

unsigned char senselSerialOpenDeviceByID(SenselSerialHandle *data, unsigned char idx)
{
  int i;

  if(!devices_scanned)
  {
    printf("senselSerialOpenDeviceByID. Need to call senselGetDeviceList first\n");
    return 0;
  }

  for (i = 0; i < devlist.num_devices; i++)
  {
    if (devlist.devices[i].idx == idx)
      return senselSerialOpen2(data, (char*)devlist.devices[i].com_port);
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

  for (i = 0; i < devlist.num_devices; i++)
  {
    if (!strcmp((char *)serial_num, (char *)devlist.devices[i].serial_num))
      return senselSerialOpen2(data, (char*)devlist.devices[i].com_port);
  }
  return 0;
}

unsigned char senselSerialOpenDeviceByComPort(SenselSerialHandle *data, char *com_port)
{
  if(!com_port)
    return 0;
  return senselSerialOpen2(data, com_port);
}

int senselSerialScan(SenselDeviceList *list)
{
  SenselStatus        status;
  SenselSerialHandle  serial;
  DIR                 *d;
  struct dirent       *dir;
  char                file_name[512];
  unsigned char       found_sensor    = 0;
  unsigned char       num_devices     = 0;

  d = opendir(SENSEL_SERIAL_DIR);
  if(!d)
  {
    printf("Could not open %s directory.", SENSEL_SERIAL_DIR);
    return -1;
  }

  memset(&devlist, 0, sizeof(SenselDeviceList));
  serial.serial_fd = -1;

  while((dir = readdir(d)) != 0)
  {
    if(strstr(dir->d_name, "morph") ||
       strstr(dir->d_name, "squirt") ||
       strstr(dir->d_name, "ttyACM"))
    {
      printf("Found device: %s\n", dir->d_name);
      if(snprintf(file_name, sizeof(file_name), "%s%s",
                  SENSEL_SERIAL_DIR, dir->d_name) >= (int)sizeof(file_name))
        continue;
      found_sensor = senselSerialOpen2(&serial, file_name);
      if (found_sensor)
      {
        SenselDeviceID *devid = &devlist.devices[num_devices];
        unsigned int num_chars;

        status = _senselReadRegVS(NULL, &serial, SENSEL_REG_DEVICE_SERIAL_NUMBER, sizeof(devid->serial_num),
                                  (unsigned char*)devid->serial_num, &num_chars);
        if (status != SENSEL_OK)
        {
          senselSerialClose(&serial);
          continue;
        }

        // TODO: This is an issue in the firmware code where although the firmware reports a 16 byte long serial, only 13
        //       of them are actually valid. As a consequence, scan through the string and replace 0xFF with 0.
        if(num_chars >= sizeof(devid->serial_num))
          num_chars = sizeof(devid->serial_num) - 1;
        for (unsigned int i = 0; i < num_chars; i++)
          devid->serial_num[i] = (devid->serial_num[i]== 0xFF) ? 0 : devid->serial_num[i];

        devid->idx = num_devices;
        devid->serial_num[num_chars] = 0;
        snprintf((char*)devid->com_port, sizeof(devid->com_port), "%s", file_name);
        devlist.num_devices = ++num_devices;
      }
      senselSerialClose(&serial);
      if (num_devices == SENSEL_MAX_DEVICES)
        break;
    }
  }

  devices_scanned = true;
  memcpy(list, &devlist, sizeof(SenselDeviceList));

  closedir(d);
  return num_devices;
}

void senselSerialClose(SenselSerialHandle *data)
{
  if(data->serial_fd != -1)
  {
    close(data->serial_fd);
    data->serial_fd = -1;
  }
}
