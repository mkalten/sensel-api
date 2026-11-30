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

#include <stdio.h>
#include <unistd.h>
#include "sensel.h"
#include "sensel_device.h"
#include "sensel_register.h"
#include "sensel_serial.h"

extern unsigned char _senselReadFrame(SenselDevice *device);

sensel_protocol_cmd_t    read_cmd     = {(DEFAULT_BOARD_ADDR | (1 << 7)), 0x00, 0x00, 0x00};
sensel_protocol_cmd_t    write_cmd    = { DEFAULT_BOARD_ADDR, 0x00, 0x00, 0x00};
sensel_protocol_cmd_vs_t write_cmd_vs = { DEFAULT_BOARD_ADDR, 0x00, 0x00, 0, 0x00, 0x00};

static SenselStatus _senselReadRegOnce(SENSEL_HANDLE handle, SenselSerialHandle *serial, unsigned char reg,
                                       unsigned char size, unsigned char *buf)
{
  SenselDevice    *device   = (SenselDevice *)handle;
  unsigned char   ack;
  unsigned char   resp_checksum;
  unsigned short  resp_size;
  unsigned char   checksum  = 0;
  int             i;

  read_cmd.reg = reg;
  read_cmd.size = size;

  if(!senselSerialWrite(serial, (unsigned char *)&read_cmd, 3))
    return SENSEL_ERROR;

  if(!senselSerialReadBytes(serial, (unsigned char *)&ack, 1))
    return SENSEL_ERROR;

  if (device)
  {
    while(device->scan_mode == SCAN_MODE_ASYNC && ack == PT_ASYNC_DATA)
    {
      if(!_senselReadFrame(device))
      {
        printf("SENSEL ERROR: Error reading async frame.\n");
      }

      // Get the new ack
      if(!senselSerialReadBytes(serial, (unsigned char *)&ack, 1))
        return SENSEL_ERROR;
    }
  }

  if(ack != PT_READ_ACK)
  {
    return SENSEL_ERROR;
  }

  if (!senselSerialReadBytes(serial, (unsigned char *)&reg, 1))
    return SENSEL_ERROR;

  if(!senselSerialReadBytes(serial, (unsigned char*)&resp_size, 2))
    return SENSEL_ERROR;

  if(resp_size != size)
    return SENSEL_ERROR;

  if(!senselSerialReadBytes(serial, buf, size))
    return SENSEL_ERROR;

  if(!senselSerialReadBytes(serial, &resp_checksum, 1))
    return SENSEL_ERROR;

  for(i = 0; i < size; i++)
    checksum += buf[i];

  //printf("Checksums: (%d == %d)\n", checksum, resp_checksum);

  if (checksum != resp_checksum)
    return SENSEL_ERROR;

  return SENSEL_OK;
}

// The wire protocol has no framing beyond the ack byte, and both the macOS
// CDC-ACM driver and the device firmware occasionally drop the first byte of
// a response, which would otherwise misalign every following transaction.
// On failure, drain the garbled response and retry: the exchange is
// idempotent, so retrying a read is always safe.
SenselStatus _senselReadReg(SENSEL_HANDLE handle, SenselSerialHandle *serial, unsigned char reg,
                            unsigned char size, unsigned char *buf)
{
  int attempt;

  for (attempt = 0; attempt < 3; attempt++)
  {
    if (attempt > 0)
      senselSerialFlushInput(serial);

    if (_senselReadRegOnce(handle, serial, reg, size, buf) == SENSEL_OK)
      return SENSEL_OK;
  }

  return SENSEL_ERROR;
}

static SenselStatus _senselWriteRegOnce(SENSEL_HANDLE handle, SenselSerialHandle *serial, unsigned char reg,
                                        unsigned char size, unsigned char *buf)
{
  SenselDevice  *device   = (SenselDevice *)handle;
  unsigned char ack;
  unsigned char checksum  = 0;
  int           i;

  write_cmd.reg = reg;
  write_cmd.size = size;

  for(i = 0; i < size; i++)
    checksum += buf[i];

  //Send write header
  if(!senselSerialWrite(serial, (unsigned char *)&write_cmd, 3))
    return SENSEL_ERROR;

  //Send data
  if(!senselSerialWrite(serial, buf, size))
    return SENSEL_ERROR;

  //Send checksum
  if(!senselSerialWrite(serial, &checksum, 1))
    return SENSEL_ERROR;

  if(!senselSerialReadBytes(serial, &ack, 1))
    return SENSEL_ERROR;

  if (!senselSerialReadBytes(serial, (unsigned char *)&reg, 1))
    return SENSEL_ERROR;

  if (device)
  {
    while(device->scan_mode == SCAN_MODE_ASYNC && ack == PT_ASYNC_DATA)
    {
      if(!_senselReadFrame(device))
      {
        printf("SENSEL ERROR: Error reading async frame.\n");
      }

      // Get the new ack
      if(!senselSerialReadBytes(serial, (unsigned char *)&ack, 1))
        return SENSEL_ERROR;
    }
  }

  if (ack != PT_WRITE_ACK)
    return SENSEL_ERROR;

  return SENSEL_OK;
}

// Register writes are idempotent value writes, so the same drain-and-retry
// recovery as _senselReadReg applies when the write acknowledgement is lost
// on the wire.
SenselStatus _senselWriteReg(SENSEL_HANDLE handle, SenselSerialHandle *serial, unsigned char reg,
                             unsigned char size, unsigned char *buf)
{
  int attempt;

  for (attempt = 0; attempt < 3; attempt++)
  {
    if (attempt > 0)
      senselSerialFlushInput(serial);

    if (_senselWriteRegOnce(handle, serial, reg, size, buf) == SENSEL_OK)
      return SENSEL_OK;
  }

  return SENSEL_ERROR;
}

static SenselStatus _senselReadRegVSOnce(SENSEL_HANDLE handle, SenselSerialHandle *serial, unsigned char reg,
                                         unsigned int buf_size, unsigned char *buf, unsigned int *read_size)
{
  unsigned short  read_size_buf;
  unsigned char   ack[3];
  unsigned char   checksum = 0;
  unsigned char   resp_checksum;
  int             i;

  read_cmd.reg = reg;
  read_cmd.size = 0;

  if(!senselSerialWrite(serial, (unsigned char *)&(read_cmd), 3))
    return false;

  if (!senselSerialReadBytes(serial, ack, 3))
    return SENSEL_ERROR;

  if(!senselSerialReadBytes(serial, (unsigned char *)&(read_size_buf), 2))
    return SENSEL_ERROR;

  if (buf_size < read_size_buf)
  {
    printf("RegVS: Provided buffer is too small\n");
    return SENSEL_ERROR;
  }

  if(!senselSerialReadBytes(serial, buf, read_size_buf))
    return SENSEL_ERROR;

  if (!senselSerialReadBytes(serial, (unsigned char *)&(resp_checksum), 1))
    return SENSEL_ERROR;

  for(i = 0; i < read_size_buf; i++)
    checksum += buf[i];

  if (checksum != resp_checksum)
    return SENSEL_ERROR;

  if (read_size)
    *read_size = read_size_buf;

  return SENSEL_OK;
}

SenselStatus _senselReadRegVS(SENSEL_HANDLE handle, SenselSerialHandle *serial, unsigned char reg,
                              unsigned int buf_size, unsigned char *buf, unsigned int *read_size)
{
  int attempt;

  for (attempt = 0; attempt < 3; attempt++)
  {
    if (attempt > 0)
      senselSerialFlushInput(serial);

    if (_senselReadRegVSOnce(handle, serial, reg, buf_size, buf, read_size) == SENSEL_OK)
      return SENSEL_OK;
  }

  return SENSEL_ERROR;
}

/* Reads one chunk of a variable-size register at an explicit byte offset, implementing
 * the host-paced continuation protocol the SenselApp uses for large flash regions
 * (decoded from SenselApp's SenselDevice::_ReadRegisterVS, see sensel-docs/protocol.md).
 *
 * The command is an 11-byte frame: 0x81 <reg>, then parameter bytes. The initial
 * request (initial != 0) carries zeroed parameters; continuation requests carry
 * 08 20 00 00 00 followed by the 32-bit little-endian byte offset. The device
 * answers with 3 ack bytes, a 16-bit little-endian length word (bit 15 = host must
 * ack the chunk with a single 0x01 byte before continuing, low 15 bits = payload
 * length), the payload, and one trailing checksum byte (8-bit sum of the payload).
 * A zero-length chunk is the device's end-of-data signal.
 *
 * chunk_len receives the payload length (possibly 0), flags receives non-zero if
 * the device requested the chunk acknowledgement (already sent by this function).
 */

/* Timeout-capable blocking read for the chunked flash stream: the device
   paces its autonomous chunks, so the host must wait for bytes rather than
   failing on a momentarily empty FIFO (senselSerialReadBytes has no wait). */
static int _senselSerialReadBytesWait(SenselSerialHandle *serial, unsigned char *buf,
                                      int buf_len, int timeout_ms)
{
  int got = 0;

  while (got < buf_len && timeout_ms > 0)
  {
    int avail = senselSerialGetAvailable(serial);
    if (avail > 0)
    {
      int want = buf_len - got;
      int r;
      if (want > avail) want = avail;
      r = senselSerialReadAvailable(serial, buf + got, want);
      if (r > 0) got += r;
    }
    else
    {
      usleep(5000);
      timeout_ms -= 5;
    }
  }
  return got == buf_len;
}

SenselStatus _senselReadRegVSChunk(SENSEL_HANDLE handle, SenselSerialHandle *serial,
                                   unsigned char reg, unsigned int offset, int initial,
                                   unsigned char *buf, unsigned int buf_size,
                                   unsigned int *chunk_len, unsigned int *flags)
{
  unsigned char   cmd[11];
  unsigned char   ack[3];
  unsigned char   len_buf[2];
  unsigned char   resp_checksum;
  unsigned char   checksum  = 0;
  unsigned short  len_word;
  unsigned int    len;
  unsigned int    i;
  unsigned int    want = buf_size;

  (void)handle;
  (void)initial;

  /* Hardware-validated random-access read: independent 11-byte requests of
   * up to buf_size bytes at any byte offset - stateless, no stream state,
   * no initial request needed (fw 0.19.216). Cap requests at 512 bytes,
   * matching the write-side wire chunking. */
  if (want > 512)
    want = 512;

  cmd[0]  = (unsigned char)(DEFAULT_BOARD_ADDR | (1 << 7));
  cmd[1]  = reg;
  cmd[2]  = 8;
  cmd[3]  = (unsigned char)(want & 0xff);
  cmd[4]  = (unsigned char)((want >> 8) & 0xff);
  cmd[5]  = (unsigned char)((want >> 16) & 0xff);
  cmd[6]  = (unsigned char)((want >> 24) & 0xff);
  cmd[7]  = (unsigned char)(offset & 0xff);
  cmd[8]  = (unsigned char)((offset >> 8) & 0xff);
  cmd[9]  = (unsigned char)((offset >> 16) & 0xff);
  cmd[10] = (unsigned char)((offset >> 24) & 0xff);

  if (!senselSerialWrite(serial, cmd, sizeof(cmd)))
    return SENSEL_ERROR;

  if (!_senselSerialReadBytesWait(serial, ack, 3, 2000))
    return SENSEL_ERROR;

  if (ack[0] == PT_RVS_NACK || ack[1] != reg)
    return SENSEL_ERROR;

  if (!_senselSerialReadBytesWait(serial, len_buf, 2, 2000))
    return SENSEL_ERROR;

  len_word = (unsigned short)(len_buf[0] | (len_buf[1] << 8));
  len      = len_word & 0x7fff;

  if (len > buf_size)
    return SENSEL_ERROR;

  if (len > 0 && !_senselSerialReadBytesWait(serial, buf, len, 2000))
    return SENSEL_ERROR;

  if (!_senselSerialReadBytesWait(serial, &resp_checksum, 1, 2000))
    return SENSEL_ERROR;

  for (i = 0; i < len; i++)
    checksum = (unsigned char)(checksum + buf[i]);

  if (len > 0 && checksum != resp_checksum)
    return SENSEL_ERROR;

  /* Mandatory flow control (hardware-validated): after each chunk the host
   * must write back a single 0x01 byte - the vendor app does the same in its
   * read loop. Without it the device ignores the next request entirely
   * (deterministic every-other-request silence); with it back-to-back
   * random-access reads complete in milliseconds each. */
  {
    unsigned char flow = 1;
    if (!senselSerialWrite(serial, &flow, 1))
      return SENSEL_ERROR;
  }

  if (flags)
    *flags = (len_word & 0x8000) ? 1 : 0;

  if (chunk_len)
    *chunk_len = len;

  return SENSEL_OK;
}

/* Autonomous windowed-region read: `81 <reg> 00` starts a device-paced
 * chunk stream (`03 <reg> 00`, then repeated `<lenword_le16> <payload>
 * <chk8>`). This is the ONLY read form the boot/factory firmware
 * implements for window registers 0xc0-0xc7 — its read dispatch
 * (boot 0x80141ac) branches solely on param-count==0, so the
 * random-access `81 <reg> 08 <size> <offset>` form used by
 * _senselReadRegVSChunk is app-context only (instruction-verified in
 * boot-factory.objdump.asm; the app routes count 0 AND 8 to its
 * windowed engine).
 *
 * Boot stream specifics (boot 0x80140cc, instruction-verified):
 *  - chunks are at most 128 bytes; the lenword bit15 continuation flag
 *    is never set (dead `cmp #128` branch), so the host must terminate
 *    on the expected region length or stream silence, not on bit15;
 *  - after EVERY chunk — including the last — the device blocks for one
 *    host byte before checking stream end, so a 0x01 flow byte must be
 *    sent after every chunk or the stream stalls and the next command's
 *    first byte is consumed as flow control (protocol desync);
 *  - stream length comes from the dynamic-length function: 0xc4 ->
 *    [0x08029018] gated on [0x08029000] != 0xffffffff (any non-erased
 *    magic passes, including the 0x67452301 pre-write header), 0xc0 ->
 *    [0x08029004] under the same gate.
 *
 * CONTRACT: expected_len is the number of payload bytes the caller
 * expects; the function keeps reading until that many bytes arrive AND
 * the device has gone silent (a short probe follows expected_len, so a
 * longer-than-expected stream is drained rather than left in flight).
 * Pass 0 to read until the device goes silent outright. buf_size may be
 * smaller than the stream — excess chunks are consumed, verified and
 * discarded so the device never stalls mid-stream.
 *
 * SAFETY: the device blocks for one host byte after EVERY chunk
 * (instruction-verified, no host-visible timeout — boot 0x08013e30
 * waits indefinitely for the flow byte). Abandoning a stream mid-flight
 * therefore wedges the device until reset. To prevent that, every
 * mid-stream error path runs stream_drain() first: it keeps answering
 * flow bytes and discarding chunks until the device goes silent or the
 * chunk cap is hit, so the serial link is left clean for the next
 * command. stream_drain is best-effort — if the device itself is wedged
 * its first lenword wait simply times out and it returns immediately.
 *
 * Returns SENSEL_OK with *got_len = bytes stored (may be < stream length
 * if buf_size was smaller). */

/* Best-effort stream abandonment: answer flow bytes and discard chunks
 * until the device stops sending (idle lenword wait) or the cap is hit.
 * Cap 4096 chunks covers the largest region stream (0xc4 = 0x45000 B =
 * 2208 chunks) with margin; a wedged device exits on the first timeout. */
static void stream_drain(SenselSerialHandle *serial)
{
  unsigned char flow = 1;
  unsigned char hdr[2];
  unsigned char tmp[128];
  unsigned char chk;
  unsigned int  len, left = 4096;

  while (left--)
  {
    if (!senselSerialWrite(serial, &flow, 1))
      return;
    if (!_senselSerialReadBytesWait(serial, hdr, 2, 500))
      return;                    /* device went silent — stream over */
    len = (unsigned int)(hdr[0] | (hdr[1] << 8)) & 0x7fff;
    if (len > 128)
      return;                    /* protocol broken beyond repair */
    if (len && !_senselSerialReadBytesWait(serial, tmp, len, 500))
      return;
    if (!_senselSerialReadBytesWait(serial, &chk, 1, 500))
      return;
  }
}

SenselStatus _senselReadRegVSStream(SENSEL_HANDLE handle, SenselSerialHandle *serial,
                                    unsigned char reg, unsigned int expected_len,
                                    unsigned char *buf, unsigned int buf_size,
                                    unsigned int *got_len)
{
  unsigned char   cmd[3];
  unsigned char   ack[3];
  unsigned char   len_buf[2];
  unsigned char   chk;
  unsigned char   flow = 1;
  unsigned char   scratch[128];
  unsigned int    pos = 0;      /* stream position */
  unsigned int    stored = 0;   /* bytes copied into buf */
  int             first = 1;
  int             pending = 0;  /* len_buf already holds next chunk hdr */
  (void)handle;

  cmd[0] = (unsigned char)(DEFAULT_BOARD_ADDR | (1 << 7));
  cmd[1] = reg;
  cmd[2] = 0;
  if (!senselSerialWrite(serial, cmd, sizeof(cmd)))
    return SENSEL_ERROR;

  if (!_senselSerialReadBytesWait(serial, ack, 3, 2000))
    return SENSEL_ERROR;
  if (ack[0] != 0x03 || ack[1] != reg)
    return SENSEL_ERROR;

  for (;;)
  {
    unsigned int   len, i;
    unsigned char  sum = 0;
    unsigned char *dst;

    if (!pending)
    {
      if (expected_len && pos >= expected_len)
      {
        /* Expected length reached — probe once for excess stream data.
         * If the device has more chunks, keep consuming them (the loop
         * repeats the probe) so nothing is left in flight to desync the
         * next command or stall the device awaiting flow bytes. */
        if (!_senselSerialReadBytesWait(serial, len_buf, 2, 300))
          break;
        pending = 1;
      }
      else if (!_senselSerialReadBytesWait(serial, len_buf, 2,
                                           first ? 2000 : 750))
      {
        if (first)
          return SENSEL_ERROR;   /* no stream at all — device idle */
        break;                   /* inter-chunk idle = end of stream */
      }
    }
    pending = 0;
    first = 0;

    len = (unsigned int)(len_buf[0] | (len_buf[1] << 8)) & 0x7fff;
    if (len > 128)
    {
      stream_drain(serial);
      return SENSEL_ERROR;     /* protocol violation — protects scratch */
    }

    dst = (len && stored + len <= buf_size) ? buf + stored : scratch;
    if (len && !_senselSerialReadBytesWait(serial, dst, len, 2000))
    {
      stream_drain(serial);
      return SENSEL_ERROR;
    }
    if (!_senselSerialReadBytesWait(serial, &chk, 1, 2000))
    {
      stream_drain(serial);
      return SENSEL_ERROR;
    }
    for (i = 0; i < len; i++)
      sum = (unsigned char)(sum + dst[i]);
    if (len && sum != chk)
    {
      stream_drain(serial);
      return SENSEL_ERROR;
    }

    if (len == 0)
    {
      /* End-of-data — the device still waits for its per-chunk flow
       * byte, so answer it before leaving to keep the stream in sync. */
      senselSerialWrite(serial, &flow, 1);
      break;
    }

    if (dst != scratch)
      stored += len;
    pos += len;

    /* Mandatory flow byte: boot blocks for one host byte after every
     * chunk (including the last) before it will send more or return to
     * the command loop. */
    if (!senselSerialWrite(serial, &flow, 1))
    {
      stream_drain(serial);
      return SENSEL_ERROR;
    }
  }

  if (got_len)
    *got_len = stored;
  return SENSEL_OK;
}

SenselStatus _senselWriteRegVS(SENSEL_HANDLE handle, SenselSerialHandle *serial, unsigned char reg,
                               unsigned int size, unsigned char *buf, unsigned int *write_size)
{
  unsigned char   ack;
  unsigned char   checksum    = 0;
  unsigned short  packet_size = 0;
  unsigned int    vs_index    = 0;
  int             i;

  write_cmd_vs.reg          = reg;
  write_cmd_vs.size         = 0;
  write_cmd_vs.header_size  = DEFAULT_VS_HEADER_SIZE;
  write_cmd_vs.vs_size      = size;

  unsigned char *cmd_vs_bytes = (unsigned char *)&write_cmd_vs;
  write_cmd_vs.checksum = cmd_vs_bytes[4]+cmd_vs_bytes[5]+cmd_vs_bytes[6]+cmd_vs_bytes[7];

  //Send write header
  if(!senselSerialWrite(serial, cmd_vs_bytes, 9))
    return SENSEL_ERROR;

  if(!senselSerialReadBytes(serial, &ack, 1))
    return SENSEL_ERROR;

  if (!senselSerialReadBytes(serial, &reg, 1))
    return SENSEL_ERROR;

  while(vs_index < size)
  {
    if(size-vs_index >= MAX_VS_PACKET_SIZE)
      packet_size = MAX_VS_PACKET_SIZE;
    else
      packet_size = size-vs_index;

    checksum = 0;
    for(i = 0; i < packet_size; i++)
      checksum += buf[vs_index+i];

    //Send packet size
    if(!senselSerialWrite(serial, (unsigned char *)&packet_size, 2))
      return SENSEL_ERROR;

    //Send data
    if(!senselSerialWrite(serial, &buf[vs_index], packet_size))
      return SENSEL_ERROR;

    //Send checksum
    if(!senselSerialWrite(serial, &checksum, 1))
      return SENSEL_ERROR;

    //Read packet ack
    if(!senselSerialReadBytes(serial, &ack, 1))
      return SENSEL_ERROR;

    if (ack != PT_WVS_ACK)
      return SENSEL_ERROR;

    vs_index = vs_index + packet_size;

    if (write_size)
      *write_size = vs_index;
  }

  return SENSEL_OK;
}
