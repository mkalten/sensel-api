// Register-aware fake Sensel device running on the master side of a pty
// pair, in a forked child process. Implements enough of the wire protocol
// for offline testing of scan/open, register transactions, streaming, and
// wedged-device recovery — no hardware required.
//
// Protocol implemented (see sensel_register.c):
//   fixed read:  cmd [0x81, reg, size]         -> [1, reg, size_lo, size_hi, data..., cksum]
//   fixed write: cmd [0x01, reg, size] data cksum -> [5, reg]
//   VS read:     cmd [0x81, reg, 0]            -> [1, reg, 0, size_lo, size_hi, data..., cksum]
//
// The fake keeps a 256-entry register store. Reads echo the requested size
// (which is how the wire protocol works — the host declares the expected
// size). Writes update the store. Register 0x25 (SCAN_ENABLED) controls
// streaming: while nonzero, the fake emits frame noise at frame-rate
// intervals interleaved with command processing, and every response is
// preceded by a frame chunk — modelling frames already queued on the wire
// ahead of the ack, so register transactions against a streaming fake fail
// until scanning is disabled, as on real hardware. This reproduces the
// wedged streaming device state.
#ifndef FAKE_SENSEL_H
#define FAKE_SENSEL_H

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <sys/select.h>
#include <signal.h>
#ifdef __APPLE__
#include <util.h>
#else
#include <pty.h>
#endif

#define FAKE_REG_COUNT 256

typedef struct {
  int frame_bytes;       // bytes per streaming frame chunk (0 = default 100)
  int frame_interval_ms; // streaming interval (0 = default 8ms ~ 125Hz)
  const char *serial;    // VS serial number, NULL = "SM00000000000\0xx"
  int event_fd;          // if > 0: fake writes 'D' here on each scan-disable
                         // received while streaming (lets tests verify the
                         // recovery path actually ran)
} fake_sensel_cfg_t;

// ---- child-side implementation ----

// Writes, tolerating host disconnect: while no slave fd is open the pty
// master fails with EIO — a real device does not die when its host
// disconnects, so the fake drops those bytes and carries on.
static void _fake_write_all(int fd, const unsigned char *buf, int len)
{
  while (len > 0)
  {
    int w = (int)write(fd, buf, len);
    if (w <= 0)
    {
      if (errno == EIO) return;
      _exit(2);
    }
    buf += w; len -= w;
  }
}

// Reads one byte, tolerating host disconnect. Returns 1 with a byte,
// 0 when no slave is currently open (caller should retry/idle).
static int _fake_read_byte(int fd, unsigned char *b)
{
  int r = (int)read(fd, b, 1);
  if (r == 1) return 1;
  if (r < 0 && errno == EIO)
  {
    usleep(20 * 1000);
    return 0;
  }
  if (r == 0) { usleep(20 * 1000); return 0; }
  _exit(0); // parent closed the pty for good
  return 0;
}

static void _fake_emit_frame(int fd, int frame_bytes)
{
  unsigned char frame[512];
  int chunk = frame_bytes < (int)sizeof(frame) ? frame_bytes : (int)sizeof(frame);
  memset(frame, 0x09, sizeof(frame));
  frame[0] = 0x06; // async-looking leading byte, never a valid ack
  _fake_write_all(fd, frame, chunk);
}

// ---- chunked flash-region model ----
//
// Deterministic 17408-byte overlay-region stand-in for registers >= 0xc0:
// correct header structure (magic, size, version) plus a patterned body, so
// tests can verify byte-exact reassembly. Chunk size is small on purpose to
// exercise multi-chunk streaming. bit15 of the length word is set while
// more chunks follow; the stream is autonomous, matching real hardware.

#define FAKE_FLASH_SIZE  17408
#define FAKE_FLASH_CHUNK 200

static unsigned char _fake_flash_content(unsigned int off)
{
  if (off == 0) return 0xca;
  if (off == 1) return 0xfe;
  if (off == 2) return 0xfe;
  if (off == 3) return 0xed;
  if (off == 4) return 0x00;
  if (off == 5) return 0x44; // le32 17408 region size
  if (off < 12) return 0x00;
  if (off < 16) return (unsigned char[]){0, 4, 7, 8}[off - 12]; // first slot entry
  // patterned body: nonzero mix exercising checksums and reassembly
  return (unsigned char)((off * 37 + 11) & 0xff);
}

/* Synthetic 512KB full-flash memory model, mirroring the validated hardware
   memory map (fw 0.19.216): file offset 0 = flash base 0x08000000, the 0xc5
   window's rel offset 0 = file offset 458752. Deterministic content lets
   tests verify byte-exact extraction across the wrapping-offset arithmetic. */
static unsigned char _fake_fullflash_content(unsigned int file_off)
{
  if (file_off < 8)
    return (unsigned char[]){0xf8, 0xff, 0x00, 0x20, 0xf5, 0xa7, 0x01, 0x08}[file_off];
  if (file_off >= 0x2b000 && file_off < 0x2b008)
    return (unsigned char[]){0xf8, 0xff, 0x00, 0x20, 0x29, 0xd8, 0x04, 0x08}[file_off - 0x2b000];
  if ((file_off >= 8 && file_off < 0x20000) || (file_off >= 0x2b008 && file_off < 0x5c2a0))
    return (unsigned char)(((file_off * 2654435761u) >> 24) ^ (file_off & 0xff));
  return 0xff;
}

static void _fake_serve_flash_stream(int fd, unsigned char reg)
{
  /* Hardware-validated: after the initial 3-byte request the device streams
     the whole region autonomously - chunks back to back, no host commands,
     no acknowledgement bytes. bit15 of the length word flags more chunks. */
  unsigned int off = 0;
  int first = 1;

  while (off < FAKE_FLASH_SIZE)
  {
    unsigned char head[5];
    unsigned char cksum = 0;
    unsigned int i;
    unsigned int len = FAKE_FLASH_SIZE - off;
    int more;
    int headlen;

    if (len > FAKE_FLASH_CHUNK) len = FAKE_FLASH_CHUNK;
    more = (off + len) < FAKE_FLASH_SIZE;

    /* the 3 ack bytes lead the stream exactly once; later chunks carry
       only the 2-byte length word (hardware-validated) */
    {
      unsigned short len_word = (unsigned short)(len | (more ? 0x8000 : 0));
      head[0] = 1; head[1] = reg; head[2] = 0;
      head[3] = (unsigned char)(len_word & 0xff);
      head[4] = (unsigned char)(len_word >> 8);
    }
    if (first)
    {
      _fake_write_all(fd, head, 5);
      first = 0;
    }
    else
      _fake_write_all(fd, head + 3, 2);

    for (i = 0; i < len; i++)
    {
      unsigned char b = _fake_flash_content(off + i);
      cksum = (unsigned char)(cksum + b);
      _fake_write_all(fd, &b, 1);
    }
    _fake_write_all(fd, &cksum, 1);

    off += len;
  }
}

/* Random-access flash read (hardware-validated continuation form):
   81 <reg> 08 <chunksize_le32> <offset_le32> -> ack(3) + lenword + payload + checksum.
   Device caps responses at 128 bytes; host must write back a 0x01 flow-control
   byte after each chunk - the fake consumes and ignores it. */
static void _fake_serve_flash_random(int fd, unsigned char reg, unsigned int off, unsigned int want)
{
  unsigned char head[5];
  unsigned char cksum = 0;
  unsigned int i, len;

  if (want > 128) want = 128;         // device-side cap observed on hardware

  /* Dual-mode serving, mirroring the hardware-validated memory geometry:
     - rel offsets [0, 17408) serve the overlay region forward (the classic
       behavior the streaming-era tests depend on)
     - all other offsets are interpreted as wrapping int32 window-relative
       reads: file_off = rel + 458752 indexes the 512KB fullflash model.
       Out-of-range file offsets serve 0xff (the real device would wedge -
       not modelled). */
  {
    int rel = (int)off;
    int forward_overlay = (rel >= 0 && rel < FAKE_FLASH_SIZE);

    if (forward_overlay)
    {
      len = FAKE_FLASH_SIZE - off;
      if (len > want) len = want;
    }
    else
      len = want;
  }

  {
    unsigned short len_word = (unsigned short)len;   // bit15 clear in random-access mode
    head[0] = 1; head[1] = reg; head[2] = 0;
    head[3] = (unsigned char)(len_word & 0xff);
    head[4] = (unsigned char)(len_word >> 8);
  }
  _fake_write_all(fd, head, 5);

  for (i = 0; i < len; i++)
  {
    int rel = (int)off;
    unsigned char b;
    if (rel >= 0 && rel < FAKE_FLASH_SIZE)
      b = _fake_flash_content(off + i);
    else
    {
      unsigned int file_off = (unsigned int)(rel + 458752) + i;
      b = file_off < 524288 ? _fake_fullflash_content(file_off) : 0xff;
    }
    cksum = (unsigned char)(cksum + b);
    _fake_write_all(fd, &b, 1);
  }
  _fake_write_all(fd, &cksum, 1);
}

static void _fake_device_loop(int master_fd, const fake_sensel_cfg_t *cfg)
{
  unsigned char regs[FAKE_REG_COUNT][256];
  unsigned char vs_serial[16];
  unsigned char vs_meta[6] = {0, 0, 47, 27, 4, 4};
  int expect_flow = 0;
  int frame_bytes = cfg->frame_bytes > 0 ? cfg->frame_bytes : 100;
  int interval_ms = cfg->frame_interval_ms > 0 ? cfg->frame_interval_ms : 8;
  int i;

  memset(regs, 0, sizeof(regs));

  // register identities of a real Morph (values the init path or tests read)
  memcpy(regs[0x00], "S3NS31", 6);                          // magic
  // firmware info is read as ONE contiguous block starting at 0x06:
  // protocol, major, minor, build (uint16 LE), release, device id (uint16
  // LE), revision
  memcpy(regs[0x06], (unsigned char[]){1, 0, 19, 60, 0, 0, 1, 0, 1}, 9);
  regs[0x10][0] = 185;                                      // num cols
  regs[0x12][0] = 105;                                      // num rows
  memcpy(regs[0x14], (unsigned char[]){0x70,0x82,0x03,0x00}, 4); // width um = 230000 (230 mm)
  memcpy(regs[0x18], (unsigned char[]){0xd0,0xfb,0x01,0x00}, 4); // height um = 130000 (130 mm)
  regs[0x20][0] = 250;                                      // max frame rate
  regs[0x24][0] = 0x0f;                                     // frame content control
  regs[0x28][0] = 0x0f;                                     // content supported
  regs[0x40][0] = 16;                                       // max contacts
  regs[0x41][0] = 1;                                        // blob merge
  regs[0x47][0] = 160;                                      // contacts min force
  regs[0x4B][0] = 1;                                        // contacts mask
  regs[0x57][0] = 1;                                        // dynamic baseline
  regs[0x81][0] = 1;                                        // LED brightness present
  regs[0x82][0] = 255;                                      // LED max brightness
  regs[0x84][0] = 24;                                       // LED count
  regs[0xA1][0] = 3;                                        // unit shift force
  regs[0x50][0] = 1;                                        // baseline enabled
  memcpy(regs[0x51], (unsigned char[]){0x88,0x13}, 2);      // baseline increase rate 5000
  memcpy(regs[0x53], (unsigned char[]){0x10,0x27}, 2);      // baseline decrease rate 10000
  regs[0x70][0] = 0;                                        // battery status
  regs[0x71][0] = 100;                                      // battery percentage
  regs[0xd4][0] = 1;                                        // serial-block enabled

  memset(vs_serial, 0, sizeof(vs_serial));
  if (cfg->serial)
    strncpy((char *)vs_serial, cfg->serial, 15);
  else
    memcpy(vs_serial, "SM00000000000", 13);

  for (;;)
  {
    fd_set read_fds;
    struct timeval tv;
    FD_ZERO(&read_fds);
    FD_SET(master_fd, &read_fds);
    tv.tv_sec  = 0;
    // streaming: emit a frame chunk every interval; otherwise idle-wait
    tv.tv_usec = regs[0x25][0] ? interval_ms * 1000 : 200 * 1000;

    int sel = select(master_fd + 1, &read_fds, NULL, NULL, &tv);

    if (sel == 0 && regs[0x25][0])
    {
      _fake_emit_frame(master_fd, frame_bytes);
      continue;
    }
    if (sel <= 0)
      continue;

    unsigned char b;
    if (!_fake_read_byte(master_fd, &b))
      continue;

    if (expect_flow)
    {
      expect_flow = 0;
      if (b == 0x01) // random-access flow-control byte following the chunk just served
        continue;
    }

    if (b == 0x81) // read command
    {
      unsigned char hdr[2];
      int got;
      for (got = 0; got < 2; )
      {
        if (!_fake_read_byte(master_fd, hdr + got)) { got = -1; break; }
        got++;
      }
      if (got < 2) continue;
      unsigned char reg = hdr[0], size = hdr[1];

      if (size == 8 && reg >= 0xc0) // random-access flash read (continuation form)
      {
        unsigned char params[8];
        int ok = 1, pi;
        for (pi = 0; pi < 8; pi++)
        {
          if (!_fake_read_byte(master_fd, params + pi)) { ok = 0; break; }
        }
        if (!ok) continue;
        // params: [chunksize le32][offset le32]
        unsigned int want = (unsigned int)params[0] | ((unsigned int)params[1] << 8) |
                            ((unsigned int)params[2] << 16) | ((unsigned int)params[3] << 24);
        unsigned int off  = (unsigned int)params[4] | ((unsigned int)params[5] << 8) |
                            ((unsigned int)params[6] << 16) | ((unsigned int)params[7] << 24);
        _fake_serve_flash_random(master_fd, reg, off, want);
        expect_flow = 1;
      }
      else if (size == 0 && reg >= 0xc0) // initial chunked flash read: stream autonomously
        _fake_serve_flash_stream(master_fd, reg);
      else if (size == 0) // VS read — serial number or compression metadata
      {
        unsigned char *data = NULL;
        unsigned short dlen = 0;
        if (reg == 0x0f)      { data = vs_serial; dlen = sizeof(vs_serial); }
        else if (reg == 0x1c) { data = vs_meta;   dlen = sizeof(vs_meta); }
        else if (reg == 0x80) { data = regs[0x80]; dlen = 24; }
        if (!data) { dlen = 0; data = (unsigned char *)""; }

        unsigned char head[5] = {1, reg, 0, (unsigned char)(dlen & 0xff), (unsigned char)(dlen >> 8)};
        if (regs[0x25][0]) _fake_emit_frame(master_fd, frame_bytes);
        _fake_write_all(master_fd, head, 5);
        unsigned char cksum = 0;
        for (i = 0; i < dlen; i++) cksum += data[i];
        if (dlen) _fake_write_all(master_fd, data, dlen);
        _fake_write_all(master_fd, &cksum, 1);
      }
      else // fixed read: echo requested size from the store (zero-padded)
      {
        unsigned char resp[4 + 255 + 1];
        unsigned char cksum = 0;
        resp[0] = 1;      // PT_READ_ACK
        resp[1] = reg;
        resp[2] = size;
        resp[3] = 0;
        for (i = 0; i < size; i++)
        {
          resp[4 + i] = regs[reg][i];
          cksum += regs[reg][i];
        }
        resp[4 + size] = cksum;
        if (regs[0x25][0]) _fake_emit_frame(master_fd, frame_bytes);
        _fake_write_all(master_fd, resp, 4 + size + 1);
      }
    }
    else if (b == 0x01) // write command: [reg, size] + data + checksum -> ack
    {
      unsigned char hdr[2];
      int got;
      for (got = 0; got < 2; )
      {
        if (!_fake_read_byte(master_fd, hdr + got)) { got = -1; break; }
        got++;
      }
      if (got < 2) continue;
      unsigned char reg = hdr[0], size = hdr[1];
      unsigned char data[256];
      unsigned char cksum_in = 0;
      int ok = 1, i2;
      for (i2 = 0; i2 < size; i2++)
      {
        if (!_fake_read_byte(master_fd, data + i2)) { ok = 0; break; }
      }
      if (ok && !_fake_read_byte(master_fd, &cksum_in)) ok = 0;
      if (!ok) continue;
      int was_streaming = regs[0x25][0];
      if (was_streaming) _fake_emit_frame(master_fd, frame_bytes);
      if (reg == 0x25 && size >= 1 && data[0] == 0 && was_streaming && cfg->event_fd > 0)
        if (write(cfg->event_fd, "D", 1) != 1) { /* best effort */ }
      for (i = 0; i < size; i++)
        regs[reg][i] = data[i];
      unsigned char ack[2] = {5, reg}; // PT_WRITE_ACK
      _fake_write_all(master_fd, ack, 2);
    }
    // unknown leading bytes are dropped, like noise on the wire
  }
}

// ---- parent-side API ----

// Starts the fake device in a child process. Fills slave_path with the pty
// slave path to hand to the library (e.g. via SENSEL_PORT), returns child
// pid (>0) and the master fd via master_fd_out. Returns <= 0 on failure.
static pid_t fake_sensel_start(int *master_fd_out, char *slave_path,
                               const fake_sensel_cfg_t *cfg)
{
  int master_fd, slave_fd;
  pid_t pid;
  fake_sensel_cfg_t defaulted = {0, 0, NULL, 0};

  if (cfg) defaulted = *cfg;

  if (openpty(&master_fd, &slave_fd, slave_path, NULL, NULL) != 0)
    return -1;

  pid = fork();
  if (pid == 0)
  {
    close(slave_fd);
    _fake_device_loop(master_fd, &defaulted);
    _exit(0);
  }

  close(slave_fd);
  *master_fd_out = master_fd;
  return pid;
}

static void fake_sensel_stop(pid_t pid, int master_fd)
{
  if (pid > 0)
  {
    kill(pid, SIGTERM);
    waitpid(pid, NULL, 0);
  }
  close(master_fd);
}

#endif // FAKE_SENSEL_H
