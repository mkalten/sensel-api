/******************************************************************************************
* sensel-flash-firmware — experimental .sensel firmware update tool for the Sensel Morph
*
* DANGER: this tool writes the device's flash. --probe, --enter-boot,
* and --exit-boot are hardware-verified (header write, 0xc8 reset,
* re-enumeration, verbatim restore); --commit-return, the 0xc4 stream,
* --flash, and --enter-dfu are NOT yet verified on hardware. The
* default mode is --dry-run (file validation only, zero device access).
* Hardware access requires --probe (read-only), --enter-boot/--commit-return
* (recoverable mode transitions), or --flash --yes (full update).
*
* Implements the SenselApp update sequence verified against Assembly-CSharp.dll
* IL (see firmware/analysis/journal.md, 2026-11-28 entries and
* sensel-docs/firmware.md):
*
*   1. app context: write 0xc0 pre-write header (magic 0x67452301, size=file len)
*   2. write 0xc8 {1} -> device resets; invalid magic makes boot fall back to
*      factory/boot firmware; host waits for re-enumeration and reopens
*   3. stream file via 0xc4 FLASH_APP in 2048-byte chunks at page-aligned
*      offsets, each chunk one extended-write transaction:
*        13-byte header: 01 <reg> 00 08 <len_le32> <offset_le32> <chk8>
*        chk8 = low-8 sum of the 8 parameter bytes (len+offset)
*        then <=4 sub-packets {u16 le packet_len, payload, u8 sum(payload)}
*        (firmware accepts at most 4 continuation frames -> <=2048 B/call)
*   4. read back file.Length bytes of 0xc4 (ciphertext view in boot context)
*      and byte-compare against the .sensel file; abort on mismatch
*   5. write 0xc0 committed header (magic 0xcafefeed), write 0xc8 {1}
*   6. device reboots -> boot trial-boots the app (copy1), app seals copy2;
*      host reopens and reads version regs; optional plaintext compare
*      via wrapping window 0xc5 (region 0xc4 is read-protected in app
*      context — proven in application.objdump.asm)
*      against --reference application.bin
*
* A .sensel file is raw AES-256-ECB ciphertext of the application image —
* this tool never needs the key. File validation is only: non-empty and
* length % 16 == 0 (boot rejects other lengths with 0xc1d).
*
* Failure model: aborting before step 5 leaves the pre-write header in
* place -> next reset falls back to factory firmware (recoverable via
* --commit-return, --exit-boot, or a re-run of --flash). The
* trial-boot/seal mechanism protects against a bad image.
*
* --enter-boot/--flash first save the original 0xc0 header (the 36-byte
* span the pre-write header overwrites: magic, app size, copy1/copy2
* seals) to firmware/sensel-header-backup.bin. --exit-boot restores those bytes
* verbatim — the only way back that touches neither the image nor any
* reconstructed field.
*
* Usage:
*   sensel-flash-firmware --file x.sensel [--reference application.bin]
*                         [--port /dev/...] [--dry-run] [--simulate]
*   sensel-flash-firmware --selftest
*   sensel-flash-firmware --probe [--ble] [--port ...]
*   sensel-flash-firmware --enter-boot [--file x.sensel] [--port ...]
*   sensel-flash-firmware --commit-return --file x.sensel [--port ...]
*   sensel-flash-firmware --exit-boot [--port ...]
*   sensel-flash-firmware --enter-dfu [--port ...]
*   sensel-flash-firmware --flash --file x.sensel --yes [--verify-full]
******************************************************************************************/

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <time.h>
#include <sys/stat.h>
#include <errno.h>
#include "sensel.h"
#include "sensel_device.h"
#include "sensel_serial.h"
#include "sensel_register.h"

/* ---- register addresses (sensel_register_map.h) ---- */
#define REG_FW_PROTOCOL   0x06
#define REG_FW_MAJOR      0x07
#define REG_FW_MINOR      0x08
#define REG_FW_BUILD      0x09   /* 2 bytes */
#define REG_FW_RELEASE    0x0B

#define REG_FLASH_HEADER  0xc0
#define REG_FLASH_APP     0xc4
#define REG_FLASH_WRAP    0xc5   /* wrapping window: base flash 0x08070000 */
#define REG_FLASH_APP_RESET 0xc8
#define REG_DFU_RESET     0xed   /* value 1 -> STM32 ROM system-memory bootloader */

/* BLE module census registers (read-only; ~7.5 s USART2 window each) */
#define REG_BLE_VER_MAJ   0xb0
#define REG_BLE_VER_MIN   0xb1
#define REG_BLE_SERIAL    0xb9   /* 4-byte advertising serial */

/* ---- flash-window / protocol constants ---- */
#define CHUNK_SIZE        2048          /* one flash page; <=4 x 512B packets */
#define PACKET_SIZE       512
#define HEADER_LEN        36            /* host-written 0xc0 template */
#define VS_HDR_LEN        13
#define MAGIC_PRE         0x67452301u   /* pre-write header magic (01 23 45 67) */
#define MAGIC_OK          0xcafefeedu   /* committed / boot-valid magic (ed fe fe ca) */
#define HEADER_BACKUP_DIR  "firmware"                          /* created if missing */
#define HEADER_BACKUP_PATH HEADER_BACKUP_DIR "/sensel-header-backup.bin"
#define HEADER_BACKUP_FALLBACK "sensel-header-backup.bin"       /* cwd, if dir fails */
#define APP_WINDOW_SIZE   0x45000u      /* 0xc4 window: 0x0802b000..0x08070000 */
#define APP_FLASH_BASE    0x0802B000u
#define WRAP_WINDOW_BASE  0x08070000u  /* 0xc5 window base (flash addr) */
/* App-image file offset `off` -> flash 0x0802b000+off -> 0xc5 wire offset
 * (u32)(off - 0x45000). dump-flash validated rel [-458752,+65535]; the
 * sub-range rel -128..-1 (file offsets 0x44f80..0x44fff, the window tail)
 * is an unreadable boundary zone, so verification caps at 0x44f80. */
#define WRAP_READABLE_MAX 0x44f80u

#define PT_WVS_ACK        7
#define MAX_RETRIES       3

static const char *g_port_pref = NULL;

/* Full warning banner — reserved for write paths NOT yet exercised on
 * hardware (--commit-return, --flash, --enter-dfu). Flash writes can
 * brick the device (mitigated only by the trial-boot/factory-fallback
 * mechanism). */
static void warn_hardware(const char *what)
{
  fprintf(stderr,
    "\n"
    "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n"
    "!!  WARNING: sensel-flash-firmware writes to device flash.            !!\n"
    "!!  Hardware-verified: --probe, --enter-boot, --exit-boot.            !!\n"
    "!!  NOT yet verified: --commit-return, --flash, --enter-dfu.          !!\n"
    "!!  Flash writes can permanently damage the device.                   !!\n"
    "!!  Abort with Ctrl-C where possible; the trial-boot/factory          !!\n"
    "!!  fallback mechanism is the only mitigation.                        !!\n"
    "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n"
    "\n%s\n\n",
    what);
}

/* Short notice for hardware-verified modes (--probe, --enter-boot,
 * --exit-boot): the mode description alone, no alarm banner. */
static void note_mode(const char *what)
{
  fprintf(stderr, "\n%s\n\n", what);
}

/* ------------------------------------------------------------------ */
/* small helpers                                                      */
/* ------------------------------------------------------------------ */

static void die(const char *msg)
{
  fprintf(stderr, "error: %s\n", msg);
  exit(1);
}

static unsigned char *read_file(const char *path, size_t *len_out)
{
  FILE *f = fopen(path, "rb");
  long n;
  unsigned char *buf;
  if (!f) die("cannot open input file");
  fseek(f, 0, SEEK_END);
  n = ftell(f);
  fseek(f, 0, SEEK_SET);
  if (n <= 0) die("input file is empty");
  buf = malloc((size_t)n);
  if (!buf) die("out of memory");
  if (fread(buf, 1, (size_t)n, f) != (size_t)n) die("short read on input file");
  fclose(f);
  *len_out = (size_t)n;
  return buf;
}

static void msleep(unsigned int ms)
{
  struct timespec ts;
  ts.tv_sec  = ms / 1000;
  ts.tv_nsec = (long)(ms % 1000) * 1000000L;
  nanosleep(&ts, NULL);
}

/* ------------------------------------------------------------------ */
/* device open / reconnect                                            */
/* ------------------------------------------------------------------ */

/* Resolve a com_port: prefer --port, else first device in the list.
 * Returns 1 and fills port_out on success. */
static int pick_port(char *port_out, size_t port_len)
{
  SenselDeviceList list;
  if (g_port_pref) {
    snprintf(port_out, port_len, "%s", g_port_pref);
    return 1;
  }
  memset(&list, 0, sizeof(list));
  if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    return 0;
  snprintf(port_out, port_len, "%s", (const char *)list.devices[0].com_port);
  return 1;
}

static SenselSerialHandle *open_device(int quiet)
{
  char port[128];
  SenselSerialHandle *serial = calloc(1, sizeof(SenselSerialHandle));
  if (!serial) die("out of memory");
  if (!pick_port(port, sizeof(port))) {
    if (!quiet) fprintf(stderr, "error: no Sensel Morph found\n");
    free(serial);
    return NULL;
  }
  if (!senselSerialOpenDeviceByComPort(serial, port)) {
    if (!quiet)
      fprintf(stderr, "error: could not open device port %s\n", port);
    free(serial);
    return NULL;
  }
  printf("device port %s opened\n", port);
  return serial;
}

static void close_device(SenselSerialHandle *serial)
{
  if (serial) {
    senselSerialClose(serial);
    free(serial);
  }
}

/* After a 0xc8 reset the device re-enumerates (~2 s observed; IL waits
 * 2 s + reconnect + 3 s). Poll the device list, then reopen. */
static SenselSerialHandle *wait_and_open(int timeout_ms)
{
  int waited = 0;
  SenselSerialHandle *serial = NULL;
  while (waited < timeout_ms) {
    msleep(250);
    waited += 250;
    serial = open_device(1);   /* quiet: expected misses while polling */
    if (serial) {
      printf("device re-enumerated after ~%d ms\n", waited);
      return serial;
    }
  }
  fprintf(stderr, "error: device did not re-enumerate within %d ms\n", timeout_ms);
  return NULL;
}

/* ------------------------------------------------------------------ */
/* register primitives                                                */
/* ------------------------------------------------------------------ */

/* Plain fixed-size register read (01-family read command). */
static int read_reg(SenselSerialHandle *serial, unsigned char reg,
                    unsigned char size, unsigned char *buf)
{
  int attempt;
  for (attempt = 0; attempt < MAX_RETRIES; attempt++) {
    if (attempt > 0)
      senselSerialFlushInput(serial);
    if (_senselReadReg(NULL, serial, reg, size, buf) == SENSEL_OK)
      return 1;
  }
  return 0;
}

/* Plain fixed-size register write: 01 <reg> <size> <data> <chk8>. */
static int write_reg(SenselSerialHandle *serial, unsigned char reg,
                     unsigned char size, const unsigned char *buf)
{
  int attempt;
  for (attempt = 0; attempt < MAX_RETRIES; attempt++) {
    if (attempt > 0)
      senselSerialFlushInput(serial);
    if (_senselWriteReg(NULL, serial, reg, size, (unsigned char *)buf) == SENSEL_OK)
      return 1;
  }
  return 0;
}

/* ------------------------------------------------------------------ */
/* extended-write (VS) framing — IL-verified _WriteRegisterVS          */
/* ------------------------------------------------------------------ */

/* Build the 13-byte transaction header:
 *   01 <reg> 00 08 <len_le32> <offset_le32> <chk8>
 * chk8 = low-8 sum of the 8 parameter bytes (len + offset). */
static void build_vs_header(unsigned char hdr[VS_HDR_LEN],
                            unsigned char reg, unsigned int len,
                            unsigned int offset)
{
  unsigned int i;
  unsigned char chk = 0;
  hdr[0] = 0x01;
  hdr[1] = reg;
  hdr[2] = 0x00;
  hdr[3] = 0x08;
  hdr[4] = (unsigned char)(len & 0xff);
  hdr[5] = (unsigned char)((len >> 8) & 0xff);
  hdr[6] = (unsigned char)((len >> 16) & 0xff);
  hdr[7] = (unsigned char)((len >> 24) & 0xff);
  hdr[8]  = (unsigned char)(offset & 0xff);
  hdr[9]  = (unsigned char)((offset >> 8) & 0xff);
  hdr[10] = (unsigned char)((offset >> 16) & 0xff);
  hdr[11] = (unsigned char)((offset >> 24) & 0xff);
  for (i = 4; i < 12; i++)
    chk = (unsigned char)(chk + hdr[i]);
  hdr[12] = chk;
}

/* One sub-packet: {u16 le packet_len, payload, u8 sum(payload)}.
 * packet_len <= PACKET_SIZE (512). Wire buffer needs 2+len+1 bytes. */
static unsigned int build_vs_packet(unsigned char *wire,
                                    const unsigned char *payload,
                                    unsigned int len)
{
  unsigned int i;
  unsigned char chk = 0;
  wire[0] = (unsigned char)(len & 0xff);
  wire[1] = (unsigned char)((len >> 8) & 0xff);
  memcpy(wire + 2, payload, len);
  for (i = 0; i < len; i++)
    chk = (unsigned char)(chk + payload[i]);
  wire[2 + len] = chk;
  return 3 + len;
}

/* Read one ack byte with the serial timeout; returns the byte or -1. */
static int read_ack(SenselSerialHandle *serial, unsigned char *b)
{
  if (!senselSerialReadBytes(serial, b, 1))
    return -1;
  return *b;
}

/* WriteRegisterVS(reg, buf, offset): one extended-write transaction.
 * len must be <= CHUNK_SIZE (2048 = 4 x 512B continuation frames max).
 * Returns 1 on success. */
static int write_vs_at(SenselSerialHandle *serial, unsigned char reg,
                       unsigned int offset, const unsigned char *buf,
                       unsigned int len)
{
  unsigned char hdr[VS_HDR_LEN];
  unsigned char ack, reg_echo;
  unsigned int done = 0;
  int attempt;

  if (len == 0 || len > CHUNK_SIZE) {
    fprintf(stderr, "error: write_vs_at len %u out of range (1..%d)\n",
            len, CHUNK_SIZE);
    return 0;
  }

  for (attempt = 0; attempt < MAX_RETRIES; attempt++) {
    if (attempt > 0) {
      senselSerialFlushInput(serial);
      done = 0;
    }

    build_vs_header(hdr, reg, len, offset);
    if (!senselSerialWrite(serial, hdr, VS_HDR_LEN))
      continue;

    /* header ack: {0x07, reg} — emitted before param checksum verify */
    if (read_ack(serial, &ack) < 0)
      continue;
    if (read_ack(serial, &reg_echo) < 0)
      continue;
    if (ack != PT_WVS_ACK || reg_echo != reg) {
      fprintf(stderr, "error: 0x%02x write header NAK (ack=0x%02x reg=0x%02x)\n",
              reg, ack, reg_echo);
      continue;
    }

    while (done < len) {
      unsigned int plen = len - done;
      unsigned char wire[2 + PACKET_SIZE + 1];
      unsigned int wlen;
      if (plen > PACKET_SIZE)
        plen = PACKET_SIZE;
      wlen = build_vs_packet(wire, buf + done, plen);
      if (!senselSerialWrite(serial, wire, wlen))
        break;
      if (read_ack(serial, &ack) < 0 || ack != PT_WVS_ACK)
        break;
      done += plen;
    }

    if (done == len)
      return 1;
    fprintf(stderr, "error: 0x%02x write stalled at %u/%u bytes (attempt %d)\n",
            reg, done, len, attempt + 1);
  }
  return 0;
}

/* ------------------------------------------------------------------ */
/* version / context                                                   */
/* ------------------------------------------------------------------ */

typedef struct {
  unsigned char protocol, major, minor, release;
  unsigned short build;
} fw_version_t;

static int read_version(SenselSerialHandle *serial, fw_version_t *v)
{
  unsigned char b1[2];
  memset(v, 0, sizeof(*v));
  if (!read_reg(serial, REG_FW_PROTOCOL, 1, &v->protocol)) return 0;
  if (!read_reg(serial, REG_FW_MAJOR,    1, &v->major))    return 0;
  if (!read_reg(serial, REG_FW_MINOR,    1, &v->minor))    return 0;
  if (!read_reg(serial, REG_FW_BUILD,    2, b1))           return 0;
  v->build = (unsigned short)(b1[0] | (b1[1] << 8));
  if (!read_reg(serial, REG_FW_RELEASE,  1, &v->release))  return 0;
  return 1;
}

static void print_version(const fw_version_t *v)
{
  printf("firmware version: %u.%u.%u (protocol %u, release %u)\n",
         v->major, v->minor, v->build, v->protocol, v->release);
}

/* Defined with the probe helpers below; used by commit_and_reconnect. */
static unsigned int get_le32(const unsigned char *p);
static void decode_header(const unsigned char *h, unsigned int got);

/* Read the 0xc0 header via the autonomous chunk stream (`81 c0 00`).
 * This is the only windowed-read form the boot/factory firmware
 * implements — its read dispatch has no random-access (param-count 8)
 * case, so _senselReadRegVSChunk fails in boot context. The stream
 * works in both images; length = the header's own-len field. */
static unsigned int read_header0c0(SenselSerialHandle *serial,
                                    unsigned char *hdr, unsigned int cap)
{
  static unsigned char big[8192];   /* covers boot 0x800 / app 0x2000 */
  unsigned int got = 0;
  if (cap > sizeof(big)) cap = (unsigned int)sizeof(big);
  if (_senselReadRegVSStream(NULL, serial, REG_FLASH_HEADER, 0,
                             big, cap, &got) != SENSEL_OK)
    return 0;
  if (got > cap) got = cap;
  memcpy(hdr, big, got);
  return got;
}

/* Best-effort read of the app-size field (+0x18) from the 0xc0 header.
 * Returns 1 and sets *size on success. */
static int read_header_app_size(SenselSerialHandle *serial,
                                unsigned int *size)
{
  unsigned char hdr[64];
  unsigned int got = read_header0c0(serial, hdr, sizeof(hdr));
  if (got < 0x1c)
    return 0;
  *size = get_le32(hdr + 0x18);
  return 1;
}

/* Save the first HEADER_LEN bytes of the 0xc0 header before the
 * pre-write header overwrites them, so --exit-boot can restore the
 * exact prior boot state (magic, app size, copy1/copy2 seals) instead of
 * reconstructing a header from a .sensel file. Best-effort: failure
 * only removes the --exit-boot option — --commit-return still works. */
static int backup_header0c0(SenselSerialHandle *serial)
{
  unsigned char hdr[256];
  unsigned int got = read_header0c0(serial, hdr, sizeof(hdr));
  const char *path = HEADER_BACKUP_PATH;
  FILE *f;
  if (got < HEADER_LEN) {
    fprintf(stderr, "warning: 0xc0 header read too short (%u B) — "
            "no backup; --exit-boot will be unavailable\n", got);
    return 0;
  }
  if (mkdir(HEADER_BACKUP_DIR, 0755) != 0 && errno != EEXIST)
    path = HEADER_BACKUP_FALLBACK;   /* dir not creatable — cwd instead */
  f = fopen(path, "wb");
  if (!f) {
    fprintf(stderr, "warning: cannot write %s — --exit-boot unavailable\n",
            path);
    return 0;
  }
  fwrite(hdr, 1, HEADER_LEN, f);
  fclose(f);
  printf("saved 0xc0 header backup -> %s (restore point for --exit-boot)\n",
         path);
  return 1;
}

/* IL version gate: major>0 or (major==0 && minor>6) -> application
 * context needing the reset path; 0.6.x (decoded image: 0.6.22) ->
 * already boot/factory. */
static int in_boot_context(const fw_version_t *v)
{
  if (v->major > 0) return 0;
  if (v->major == 0 && v->minor <= 6) return 1;
  return 0;
}

/* ------------------------------------------------------------------ */
/* 0xc0 header templates                                              */
/* ------------------------------------------------------------------ */

static void build_header(unsigned char hdr[HEADER_LEN], unsigned int magic,
                         unsigned int file_len)
{
  unsigned int i;
  for (i = 0; i < HEADER_LEN; i++) hdr[i] = 0xff;
  hdr[0] = (unsigned char)(magic & 0xff);
  hdr[1] = (unsigned char)((magic >> 8) & 0xff);
  hdr[2] = (unsigned char)((magic >> 16) & 0xff);
  hdr[3] = (unsigned char)((magic >> 24) & 0xff);
  hdr[4] = 36; hdr[5] = 0; hdr[6] = 0; hdr[7] = 0;      /* own length */
  hdr[24] = (unsigned char)(file_len & 0xff);
  hdr[25] = (unsigned char)((file_len >> 8) & 0xff);
  hdr[26] = (unsigned char)((file_len >> 16) & 0xff);
  hdr[27] = (unsigned char)((file_len >> 24) & 0xff);
}

/* ------------------------------------------------------------------ */
/* flash sequence stages                                              */
/* ------------------------------------------------------------------ */

/* Write the 36-byte 0xc0 header via one VS transaction at offset 0. */
static int write_header(SenselSerialHandle *serial, unsigned int magic,
                        unsigned int file_len, const char *label)
{
  unsigned char hdr[HEADER_LEN];
  build_header(hdr, magic, file_len);
  printf("writing 0xc0 %s header (magic 0x%08x, size %u)\n",
         label, magic, file_len);
  if (!write_vs_at(serial, REG_FLASH_HEADER, 0, hdr, HEADER_LEN)) {
    fprintf(stderr, "error: 0xc0 %s header write failed\n", label);
    return 0;
  }
  return 1;
}

/* 0xc8 reset: plain write {0x01}, then the device drops off the bus. */
static int reset_device(SenselSerialHandle *serial)
{
  unsigned char one = 1;
  printf("writing 0xc8 reset — device will re-enumerate\n");
  if (!write_reg(serial, REG_FLASH_APP_RESET, 1, &one)) {
    fprintf(stderr, "error: 0xc8 reset write failed\n");
    return 0;
  }
  msleep(300);   /* let the ACK flush before the device drops */
  close_device(serial);
  return 1;
}

/* 0xed DFU_RESET: value 1 arms a post-reply reset that stores
 * 0xdeadbeef at 0x2000fff8 and resets into the STM32F3 ROM
 * system-memory bootloader. The device re-enumerates as an ST DFU
 * peripheral, NOT as a Morph — only a power cycle (or a ROM DFU
 * reflash) returns it to normal operation. Proven in both images
 * (boot-update-state-machine.md). */
static int enter_dfu(SenselSerialHandle *serial)
{
  unsigned char one = 1;
  printf("writing 0xed DFU_RESET — device will reset into the STM32 ROM\n"
         "system-memory bootloader and re-enumerate as an ST DFU device,\n"
         "NOT as a Morph. Power-cycle the device to return to normal\n"
         "operation (the sentinel is consumed by boot before the jump).\n");
  if (!write_reg(serial, REG_DFU_RESET, 1, &one)) {
    fprintf(stderr, "error: 0xed DFU_RESET write failed\n");
    return 0;
  }
  msleep(300);   /* let the ACK flush before the device drops */
  close_device(serial);
  return 1;
}

/* App -> boot/factory transition (IL FirmwareUpdate head):
 * pre-write header, reset, wait for re-enumeration, verify context. */
static SenselSerialHandle *enter_boot_context(SenselSerialHandle *serial,
                                              unsigned int file_len)
{
  fw_version_t v;
  if (!read_version(serial, &v)) {
    fprintf(stderr, "error: cannot read firmware version\n");
    return NULL;
  }
  print_version(&v);
  if (in_boot_context(&v)) {
    printf("already in boot/factory context — no transition needed\n");
    return serial;
  }
  backup_header0c0(serial);   /* restore point for --exit-boot */
  if (!write_header(serial, MAGIC_PRE, file_len, "pre-write"))
    return NULL;
  if (!reset_device(serial))
    return NULL;
  serial = wait_and_open(15000);
  if (!serial)
    return NULL;
  msleep(500);
  if (!read_version(serial, &v)) {
    fprintf(stderr, "error: cannot read version after reset\n");
    return NULL;
  }
  print_version(&v);
  if (!in_boot_context(&v)) {
    fprintf(stderr, "error: device did not enter boot/factory context\n");
    return NULL;
  }
  printf("device is in boot/factory context\n");
  return serial;
}

/* Stream the .sensel file into 0xc4 in 2048-byte chunks. */
static int stream_firmware(SenselSerialHandle *serial,
                           const unsigned char *file, size_t file_len)
{
  size_t off;
  unsigned int chunks = 0;
  for (off = 0; off < file_len; off += CHUNK_SIZE) {
    unsigned int n = (unsigned int)((file_len - off) < CHUNK_SIZE
                                    ? (file_len - off) : CHUNK_SIZE);
    if (!write_vs_at(serial, REG_FLASH_APP, (unsigned int)off,
                     file + off, n)) {
      fprintf(stderr, "error: 0xc4 write failed at offset %zu\n", off);
      return 0;
    }
    /* Pace chunks: the firmware drops a few percent of transactions under
     * back-to-back bursts (notes.md); retries cover it and the readback
     * catches residue, but a few ms per chunk matches observed behavior
     * and keeps the retry counter quiet. */
    msleep(3);
    chunks++;
    if (chunks % 16 == 0 || off + n >= file_len)
      printf("  %zu/%zu bytes (%u chunks)\n", off + n, file_len, chunks);
  }
  printf("stream complete: %zu bytes in %u chunks\n", file_len, chunks);
  return 1;
}

/* Read back file_len bytes of 0xc4 (ciphertext view in boot context)
 * and byte-compare against the .sensel file. Uses the autonomous chunk
 * stream — the only 0xc4 read form boot firmware implements (the
 * random-access VSChunk form is app-context only). The device streams
 * exactly [0x08029018] = the pre-write header's size field = file_len
 * bytes of AES-encrypted view, <=128B per chunk with mandatory 0x01
 * flow bytes (handled inside _senselReadRegVSStream). */
static int verify_readback(SenselSerialHandle *serial,
                           const unsigned char *file, size_t file_len)
{
  unsigned char *back;
  unsigned int got = 0, attempt;
  size_t first_diff = (size_t)-1;

  if (file_len > 0xffffffffu) {
    fprintf(stderr, "error: file too large for stream readback\n");
    return 0;
  }
  back = malloc(file_len);
  if (!back) {
    fprintf(stderr, "error: out of memory for readback buffer\n");
    return 0;
  }

  printf("verifying: reading back %zu bytes of 0xc4 (stream)...\n", file_len);
  for (attempt = 0; attempt < MAX_RETRIES; attempt++) {
    if (attempt > 0)
      senselSerialFlushInput(serial);
    got = 0;
    if (_senselReadRegVSStream(NULL, serial, REG_FLASH_APP,
                               (unsigned int)file_len,
                               back, (unsigned int)file_len,
                               &got) == SENSEL_OK && got == file_len)
      break;
  }
  if (got != file_len) {
    fprintf(stderr, "error: 0xc4 readback failed (%u of %zu bytes)\n",
            got, file_len);
    free(back);
    return 0;
  }
  if (memcmp(back, file, file_len) != 0) {
    size_t i;
    for (i = 0; i < file_len; i++)
      if (back[i] != file[i]) { first_diff = i; break; }
    fprintf(stderr, "error: readback verify FAILED — first mismatch at "
            "offset %zu\n", first_diff);
    free(back);
    return 0;
  }
  free(back);
  printf("readback verify: %zu bytes identical\n", file_len);
  return 1;
}

/* Commit: committed header + reset -> trial-boot -> app seals -> app. */
static SenselSerialHandle *commit_and_reconnect(SenselSerialHandle *serial,
                                                unsigned int file_len)
{
  fw_version_t v;
  unsigned int hdr_size = 0;
  int waited;

  /* The committed header's size field must describe the image actually
   * in flash. Prefer the size already recorded in the 0xc0 header —
   * correct for --commit-return, where --file may differ from what was
   * flashed; fall back to the streamed file length. */
  if (read_header_app_size(serial, &hdr_size) &&
      hdr_size != 0 && hdr_size <= APP_WINDOW_SIZE) {
    if (file_len != 0 && hdr_size != file_len)
      printf("warning: 0xc0 header records app size %u but --file is %u "
             "bytes — using the header's size\n", hdr_size, file_len);
    file_len = hdr_size;
  }
  if (file_len == 0) {
    fprintf(stderr, "error: cannot determine app size for committed header\n");
    return NULL;
  }

  if (!write_header(serial, MAGIC_OK, file_len, "committed"))
    return NULL;
  if (!reset_device(serial))
    return NULL;
  serial = wait_and_open(20000);   /* trial boot + app init takes longer */
  if (!serial)
    return NULL;

  /* App init + copy2 seal can take several seconds — poll the version
   * regs instead of a single fixed-delay read. */
  waited = 0;
  while (waited < 10000) {
    if (read_version(serial, &v))
      break;
    msleep(500);
    waited += 500;
    senselSerialFlushInput(serial);
  }
  if (read_version(serial, &v)) {
    print_version(&v);
    if (in_boot_context(&v))
      fprintf(stderr, "warning: device reports boot/factory context after commit —\n"
                      "         the new image may have failed trial-boot\n");
    else
      printf("device booted application context\n");
  } else {
    fprintf(stderr, "warning: could not read version after commit\n");
  }

  /* Confirm the seal state directly: copy1+copy2 = 0xcafefeed means the
   * app ran and sealed — the strongest post-flash evidence short of the
   * plaintext compare. Stream read works in both boot and app context. */
  {
    unsigned char hdr[64];
    unsigned int got = read_header0c0(serial, hdr, sizeof(hdr));
    if (got > 0)
      decode_header(hdr, got);
    else
      printf("0xc0 header readback failed — re-run --probe to confirm state\n");
  }
  return serial;
}

/* Read `want` (<=128) plaintext bytes of the app image at file offset
 * `off` through wrapping window 0xc5. Region 0xc4 is read-protected in
 * app context — instruction-verified: the per-chunk dispatch
 * (0x8038a14, case 0xc4 at 0x8038aa6) copies flash->bounce but returns
 * 0, so every read form gets ack-then-nothing. Window 0xc5 is served
 * normally; its base is flash 0x08070000, so app offset `off` maps to
 * wire offset (u32)(off - 0x45000) — the same wrapped-offset primitive
 * dump-flash uses for full-flash extraction. Returns bytes read (0 on
 * failure after retries). */
static unsigned int read_app_plain(SenselSerialHandle *serial,
                                   unsigned int off,
                                   unsigned char *buf, unsigned int want)
{
  unsigned int wire = (unsigned int)(off -
                     (WRAP_WINDOW_BASE - APP_FLASH_BASE));
  unsigned int got = 0, flags = 0, attempt;

  for (attempt = 0; attempt < MAX_RETRIES; attempt++) {
    if (attempt > 0)
      senselSerialFlushInput(serial);
    if (_senselReadRegVSChunk(NULL, serial, REG_FLASH_WRAP,
                              wire, 0, buf, want, &got, &flags) == SENSEL_OK
        && got == want)
      return got;
    got = 0;
  }
  return 0;
}

/* Optional post-flash plaintext compare via window 0xc5. Sampled by
 * default; --verify-full reads everything. */
static void post_verify(SenselSerialHandle *serial,
                        const unsigned char *ref, size_t ref_len,
                        int full)
{
  static const unsigned int spots[] = {
    0, 4096, 16384, 65536, 131072
  };
  unsigned int nspots = sizeof(spots) / sizeof(spots[0]);
  unsigned int i;

  if (ref_len > WRAP_READABLE_MAX)
    ref_len = WRAP_READABLE_MAX;   /* 0xc5 gap zone caps readable tail */

  printf("post-flash plaintext check against reference (%s, via 0xc5)...\n",
         full ? "full" : "sampled");

  if (full) {
    size_t off;
    unsigned char buf[128];
    unsigned int bad = 0;
    for (off = 0; off < ref_len; off += 128) {
      unsigned int want = (unsigned int)((ref_len - off) < 128
                                         ? (ref_len - off) : 128);
      unsigned int got = read_app_plain(serial, (unsigned int)off,
                                        buf, want);
      if (got != want || memcmp(buf, ref + off, want) != 0) {
        bad++;
        if (bad <= 8)
          fprintf(stderr, "plaintext mismatch/unreadable at offset %zu\n", off);
      }
    }
    if (bad)
      printf("post-verify: %u chunks differ or unreadable\n", bad);
    else
      printf("post-verify: full %zu-byte plaintext compare PASSED\n", ref_len);
    return;
  }

  for (i = 0; i < nspots; i++) {
    unsigned int off = spots[i];
    unsigned int want = 128;
    unsigned char buf[128];
    unsigned int got;
    if (off >= ref_len) continue;
    if (off + want > ref_len) want = (unsigned int)(ref_len - off);
    got = read_app_plain(serial, off, buf, want);
    if (got != want) {
      printf("post-verify: offset %u unreadable\n", off);
      return;
    }
    if (memcmp(buf, ref + off, want) != 0) {
      printf("post-verify: MISMATCH at offset %u — flashed image differs "
             "from reference\n", off);
      return;
    }
    printf("post-verify: offset %u OK\n", off);
  }
}

/* Decode a 0xc0 header read (>=40 bytes) per the proven layout in
 * firmware.md / boot-update-state-machine.md:
 *   +0x00 magic le32, +0x04 own-len, +0x18 app size,
 *   +0x1c copy1, +0x20/+0x24 copy2 u64.
 * Prints fields plus the interpreted boot decision. */
static unsigned int get_le32(const unsigned char *p)
{
  return (unsigned int)p[0] | ((unsigned int)p[1] << 8) |
         ((unsigned int)p[2] << 16) | ((unsigned int)p[3] << 24);
}

static void decode_header(const unsigned char *h, unsigned int got)
{
  unsigned int magic, own_len, app_size, copy1, copy2a, copy2b = 0;
  const char *state;
  int have_copy2b = got >= 0x28;

  /* The stream read returns own-len bytes (36 for our headers), which
   * covers copy2a (+0x20) but not the vestigial copy2b (+0x24). */
  if (got < 0x24) {
    printf("0xc0 header read too short (%u bytes) to decode\n", got);
    return;
  }
  magic   = get_le32(h + 0x00);
  own_len = get_le32(h + 0x04);
  app_size= get_le32(h + 0x18);
  copy1   = get_le32(h + 0x1c);
  copy2a  = get_le32(h + 0x20);
  if (have_copy2b)
    copy2b  = get_le32(h + 0x24);

  printf("0xc0 header decode:\n");
  printf("  magic      0x%08x%s\n", magic,
         magic == MAGIC_OK ? " (boot-valid)" :
         magic == MAGIC_PRE ? " (pre-write — next reset boots factory)" : "");
  printf("  own-len    %u%s\n", own_len,
         own_len == 36 ? " (matches template)" : " (unexpected!)");
  printf("  app size   %u bytes%s\n", app_size,
         app_size && app_size <= APP_WINDOW_SIZE ? "" :
         " (OUT OF 0xc4 WINDOW!)");
  printf("  copy1      0x%08x%s\n", copy1,
         copy1 == MAGIC_OK ? " (trial-boot recorded)" : " (erased/other)");
  if (have_copy2b)
    printf("  copy2      0x%08x / 0x%08x%s\n", copy2a, copy2b,
           copy2a == MAGIC_OK ? " (app sealed)" : " (unsealed)");
  else
    printf("  copy2      0x%08x / n/a (past own-len)%s\n", copy2a,
           copy2a == MAGIC_OK ? " (app sealed)" : " (unsealed)");

  /* boot decision per boot-update-state-machine.md (copy2b ignored by boot) */
  if (magic != MAGIC_OK)
    state = "FACTORY — magic not boot-valid";
  else if (copy1 == 0xffffffffu)
    state = "TRIAL-BOOT pending — boot will write copy1 and chain-boot once";
  else if (copy1 != MAGIC_OK)
    state = "FACTORY — copy1 neither erased nor valid";
  else if (copy2a != MAGIC_OK)
    state = "FACTORY — trial-booted but app never sealed (anti-brick)";
  else
    state = "CHAIN-BOOT — image confirmed valid";
  printf("  boot decision: %s\n", state);
}

/* Optional BLE module census (probe --ble): 0xb0/0xb1 1-byte versions,
 * 0xb9 4-byte advertising serial. Each read crosses USART2 to the module
 * (~7.5 s window); only meaningful while the app firmware is running. */
static void ble_census(SenselSerialHandle *serial)
{
  unsigned char maj = 0, min = 0, serial_no[4] = {0};
  printf("BLE module census (reads may take several seconds each):\n");
  if (read_reg(serial, REG_BLE_VER_MAJ, 1, &maj))
    printf("  BLE version: %u.%u\n", maj, min);
  else
    printf("  BLE version major read failed\n");
  if (read_reg(serial, REG_BLE_VER_MIN, 1, &min))
    printf("  BLE version: %u.%u\n", maj, min);
  else
    printf("  BLE version minor read failed\n");
  if (read_reg(serial, REG_BLE_SERIAL, 4, serial_no))
    printf("  BLE advertising serial: %02x %02x %02x %02x\n",
           serial_no[0], serial_no[1], serial_no[2], serial_no[3]);
  else
    printf("  BLE serial read failed\n");
}

/* ------------------------------------------------------------------ */
/* modes                                                              */
/* ------------------------------------------------------------------ */

static void usage(const char *argv0)
{
  fprintf(stderr,
    "usage:\n"
    "  %s --file x.sensel [--reference app.bin] [--port /dev/...] [--dry-run] [--simulate]\n"
    "  %s --selftest\n"
    "  %s --probe [--ble] [--port ...]\n"
    "  %s --enter-boot [--file x.sensel] [--port ...]\n"
    "                                        (backs up 0xc0 header first)\n"
    "  %s --commit-return --file x.sensel [--port ...]\n"
    "  %s --exit-boot [--port ...]           restore saved 0xc0 header, no image change\n"
    "  %s --enter-dfu [--port ...]\n"
    "  %s --flash --file x.sensel --yes [--verify-full]\n",
    argv0, argv0, argv0, argv0, argv0, argv0, argv0, argv0);
}

static int selftest(void)
{
  unsigned char hdr[VS_HDR_LEN];
  unsigned char wire[2 + PACKET_SIZE + 1];
  unsigned int i, wlen;
  unsigned char chk;
  static const unsigned char payload[16] = {
    0x01,0x23,0x45,0x67,0x89,0xab,0xcd,0xef,
    0x00,0x11,0x22,0x33,0x44,0x55,0x66,0x77
  };

  build_vs_header(hdr, 0xc4, 2048, 4096);
  printf("header: ");
  for (i = 0; i < VS_HDR_LEN; i++) printf("%02x ", hdr[i]);
  printf("\n");
  /* expected: 01 c4 00 08 00 08 00 00 00 10 00 00 <chk> */
  chk = 0;
  for (i = 4; i < 12; i++) chk = (unsigned char)(chk + hdr[i]);
  if (hdr[12] != chk) { fprintf(stderr, "selftest FAIL: header chk\n"); return 1; }
  if (hdr[0] != 0x01 || hdr[1] != 0xc4 || hdr[3] != 0x08 ||
      hdr[4] != 0x00 || hdr[5] != 0x08 || hdr[7] != 0x00 ||
      hdr[8] != 0x00 || hdr[9] != 0x10) {
    fprintf(stderr, "selftest FAIL: header fields\n"); return 1;
  }

  wlen = build_vs_packet(wire, payload, sizeof(payload));
  chk = 0;
  for (i = 0; i < sizeof(payload); i++) chk = (unsigned char)(chk + payload[i]);
  if (wlen != 3 + sizeof(payload) || wire[0] != 16 || wire[1] != 0 ||
      wire[2 + sizeof(payload)] != chk) {
    fprintf(stderr, "selftest FAIL: packet framing\n"); return 1;
  }
  printf("packet: len=%u chk=0x%02x (payload sum verified)\n", wlen, chk);

  /* header template spot check */
  {
    unsigned char h[HEADER_LEN];
    build_header(h, MAGIC_PRE, 201376);
    if (h[0] != 0x01 || h[1] != 0x23 || h[2] != 0x45 || h[3] != 0x67 ||
        h[4] != 36 || h[24] != 0xa0 || h[25] != 0x12 || h[26] != 0x03 ||
        h[27] != 0x00) {
      fprintf(stderr, "selftest FAIL: header template\n"); return 1;
    }
    printf("header template: 36B, magic 0x67452301, size 201376 -> OK\n");
  }
  printf("selftest PASS\n");
  return 0;
}

static int run_simulate(const char *file)
{
  char cmd[4096];
  char script[4096];
  const char *env = getenv("SENSEL_SIMULATE_FLASH");
  snprintf(script, sizeof(script), "%s",
           env ? env : "sensel-tools/repack-sensel/simulate-flash.py");
  snprintf(cmd, sizeof(cmd), "python3 '%s' '%s'", script, file);
  printf("running simulation: %s\n", cmd);
  return system(cmd) == 0;
}

int main(int argc, char **argv)
{
  const char *file_path = NULL;
  const char *ref_path = NULL;
  int opt_dry_run = 0, opt_simulate = 0, opt_selftest = 0;
  int opt_probe = 0, opt_enter_boot = 0, opt_commit_return = 0;
  int opt_exit_boot = 0, opt_enter_dfu = 0, opt_ble = 0;
  int opt_flash = 0, opt_yes = 0, opt_verify_full = 0;
  unsigned char *file = NULL;
  unsigned char *ref = NULL;
  size_t file_len = 0, ref_len = 0;
  int i, modes = 0;

  for (i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--file") && i + 1 < argc) file_path = argv[++i];
    else if (!strcmp(argv[i], "--reference") && i + 1 < argc) ref_path = argv[++i];
    else if (!strcmp(argv[i], "--port") && i + 1 < argc) g_port_pref = argv[++i];
    else if (!strcmp(argv[i], "--dry-run")) opt_dry_run = 1;
    else if (!strcmp(argv[i], "--simulate")) opt_simulate = 1;
    else if (!strcmp(argv[i], "--selftest")) opt_selftest = 1;
    else if (!strcmp(argv[i], "--probe")) opt_probe = 1;
    else if (!strcmp(argv[i], "--enter-boot")) opt_enter_boot = 1;
    else if (!strcmp(argv[i], "--commit-return")) opt_commit_return = 1;
    else if (!strcmp(argv[i], "--exit-boot")) opt_exit_boot = 1;
    else if (!strcmp(argv[i], "--enter-dfu")) opt_enter_dfu = 1;
    else if (!strcmp(argv[i], "--ble")) opt_ble = 1;
    else if (!strcmp(argv[i], "--flash")) opt_flash = 1;
    else if (!strcmp(argv[i], "--yes")) opt_yes = 1;
    else if (!strcmp(argv[i], "--verify-full")) opt_verify_full = 1;
    else { usage(argv[0]); return 2; }
  }

  modes = opt_dry_run + opt_simulate + opt_selftest + opt_probe +
          opt_enter_boot + opt_commit_return + opt_exit_boot +
          opt_enter_dfu + opt_flash;
  if (modes > 1) { fprintf(stderr, "error: pick exactly one mode\n"); usage(argv[0]); return 2; }
  if (opt_selftest) return selftest();
  if (modes == 0) opt_dry_run = 1;   /* default: dry-run */

  if (opt_flash && !opt_yes) {
    fprintf(stderr, "error: --flash writes device flash. Re-run with --yes to confirm.\n");
    return 2;
  }
  if ((opt_flash || opt_commit_return) && !file_path) {
    fprintf(stderr, "error: this mode requires --file\n");
    return 2;
  }
  if ((opt_dry_run || opt_simulate || opt_enter_boot || opt_flash) && !file_path
      && !opt_probe) {
    /* --enter-boot can run without --file (size field irrelevant for the
     * invalid-magic fallback); --probe needs nothing. */
    if (opt_dry_run || opt_simulate || opt_flash) {
      fprintf(stderr, "error: this mode requires --file\n");
      return 2;
    }
  }

  if (file_path) {
    file = read_file(file_path, &file_len);
    if (file_len % 16) {
      fprintf(stderr, "error: file length %zu is not a multiple of 16 "
              "(boot rejects it with 0xc1d)\n", file_len);
      return 1;
    }
    if (file_len > APP_WINDOW_SIZE) {
      fprintf(stderr, "error: file length %zu exceeds the 0xc4 app window "
              "(%u bytes)\n", file_len, APP_WINDOW_SIZE);
      return 1;
    }
  }
  if (ref_path) {
    ref = read_file(ref_path, &ref_len);
    if (file && ref_len != file_len)
      fprintf(stderr, "warning: --reference length %zu != .sensel length %zu\n",
              ref_len, file_len);
  }

  /* ---------- dry-run ---------- */
  if (opt_dry_run) {
    printf("DRY-RUN: no device access\n");
    printf("file: %s (%zu bytes, %zu AES blocks)\n",
           file_path, file_len, file_len / 16);
    printf("planned sequence:\n");
    printf("  1. open device, read fw version (regs 0x06-0x0b)\n");
    printf("  2. app context -> write 0xc0 pre-header (0x67452301, size=%zu), 0xc8 reset, reconnect\n",
           file_len);
    printf("  3. stream %zu bytes via 0xc4 in %d-byte chunks\n", file_len, CHUNK_SIZE);
    printf("  4. read back %zu bytes of 0xc4, byte-compare\n", file_len);
    printf("  5. write 0xc0 committed header (0xcafefeed), 0xc8 reset, reconnect\n");
    printf("  6. post-check: version regs%s\n",
           ref ? " + plaintext compare vs --reference" : "");
    return 0;
  }

  /* ---------- simulate ---------- */
  if (opt_simulate) {
    if (!run_simulate(file_path)) {
      fprintf(stderr, "error: simulation did not pass\n");
      return 1;
    }
    /* fall through to dry-run plan */
    opt_dry_run = 1;
    /* reuse dry-run output by jumping: simplest is to re-print plan */
    printf("SIMULATION PASSED — proceeding to dry-run plan\n");
    printf("file: %s (%zu bytes)\n", file_path, file_len);
    printf("(run with --flash --yes to perform the update on hardware)\n");
    return 0;
  }

  /* ---------- probe (read-only hardware) ---------- */
  if (opt_probe) {
    SenselSerialHandle *serial;
    note_mode("This mode only reads version regs, the 0xc0 header, "
              "and (with --ble) BLE module version/serial regs.");
    serial = open_device(0);
    fw_version_t v;
    unsigned char hdr[64];
    unsigned int got;
    if (!serial) return 1;
    if (read_version(serial, &v)) {
      print_version(&v);
      printf("context: %s\n", in_boot_context(&v) ? "boot/factory" : "application");
    } else {
      printf("could not read firmware version regs\n");
    }
    /* 0xc0 header read via the autonomous stream — the only windowed
     * read form boot firmware supports (works in app context too). */
    got = read_header0c0(serial, hdr, sizeof(hdr));
    if (got > 0) {
      decode_header(hdr, got);
    } else {
      printf("0xc0 header read failed\n");
    }
    if (opt_ble)
      ble_census(serial);
    close_device(serial);
    return 0;
  }

  /* ---------- enter-boot ---------- */
  if (opt_enter_boot) {
    SenselSerialHandle *serial;
    unsigned int flen = file ? (unsigned int)file_len : 0;
    note_mode("This mode WRITES the 0xc0 header and RESETS the device "
              "into factory/boot firmware. The device will NOT return "
              "to the application until --commit-return or --flash runs.");
    serial = open_device(0);
    if (!serial) return 1;
    serial = enter_boot_context(serial, flen);
    if (!serial) { close_device(serial); return 1; }
    printf("device is in boot/factory mode. Restore with --exit-boot "
           "(verbatim header), --commit-return (--file required), or "
           "run --flash.\n");
    close_device(serial);
    return 0;
  }

  /* ---------- commit-return ---------- */
  if (opt_commit_return) {
    SenselSerialHandle *serial;
    fw_version_t v;
    warn_hardware("This mode WRITES the 0xc0 header and RESETS the device, "
                  "chain-booting whatever application image is in flash.");
    serial = open_device(0);
    if (!serial) return 1;
    if (read_version(serial, &v)) {
      print_version(&v);
      if (!in_boot_context(&v)) {
        fprintf(stderr, "error: device is not in boot/factory context "
                "(%u.%u) — nothing to return from\n", v.major, v.minor);
        close_device(serial);
        return 1;
      }
    }
    serial = commit_and_reconnect(serial, (unsigned int)file_len);
    if (!serial) { close_device(serial); return 1; }
    printf("committed header written; device should chain-boot the app.\n");
    close_device(serial);
    return 0;
  }

  /* ---------- exit-boot ---------- */
  if (opt_exit_boot) {
    SenselSerialHandle *serial;
    fw_version_t v;
    unsigned char saved[HEADER_LEN];
    const char *backup_path;
    FILE *f;
    size_t n;
    int waited;
    note_mode("This mode RESTORES the saved 0xc0 header verbatim and "
              "RESETS the device back to its pre-update boot state. "
              "The application image in flash is NOT touched.");
    serial = open_device(0);
    if (!serial) return 1;
    if (!read_version(serial, &v)) {
      fprintf(stderr, "error: cannot read firmware version\n");
      close_device(serial);
      return 1;
    }
    print_version(&v);
    if (!in_boot_context(&v)) {
      fprintf(stderr, "error: device is not in boot/factory context "
              "(%u.%u) — nothing to exit\n", v.major, v.minor);
      close_device(serial);
      return 1;
    }
    backup_path = HEADER_BACKUP_PATH;
    f = fopen(backup_path, "rb");
    if (!f) {
      backup_path = HEADER_BACKUP_FALLBACK;
      f = fopen(backup_path, "rb");
    }
    if (!f) {
      fprintf(stderr, "error: no header backup at %s or %s — cannot "
              "restore the prior boot state; use --commit-return "
              "--file x.sensel instead\n",
              HEADER_BACKUP_PATH, HEADER_BACKUP_FALLBACK);
      close_device(serial);
      return 1;
    }
    printf("using header backup %s\n", backup_path);
    n = fread(saved, 1, HEADER_LEN, f);
    fclose(f);
    if (n != HEADER_LEN) {
      fprintf(stderr, "error: %s is truncated (%zu of %d bytes)\n",
              backup_path, n, HEADER_LEN);
      close_device(serial);
      return 1;
    }
    /* App context implies a committed header — a backup that doesn't
     * carry MAGIC_OK is stale/corrupt; restoring it could resurrect an
     * old seal state over a different image. Refuse and let
     * --commit-return rebuild a header from --file instead. */
    if (get_le32(saved) != MAGIC_OK) {
      fprintf(stderr, "error: %s does not contain a committed header "
              "(magic 0x%08x, expected 0x%08x) — refusing to restore; "
              "use --commit-return --file x.sensel instead\n",
              backup_path, get_le32(saved), MAGIC_OK);
      close_device(serial);
      return 1;
    }
    printf("backup header contents:\n");
    decode_header(saved, HEADER_LEN);
    printf("restoring saved 0xc0 header -> flash, then resetting\n");
    if (!write_vs_at(serial, REG_FLASH_HEADER, 0, saved, HEADER_LEN)) {
      fprintf(stderr, "error: 0xc0 restore write failed — device remains "
              "in boot/factory context; retry or use --commit-return\n");
      close_device(serial);
      return 1;
    }
    if (!reset_device(serial)) { close_device(serial); return 1; }
    serial = wait_and_open(20000);
    if (!serial) return 1;
    waited = 0;
    while (waited < 10000) {
      if (read_version(serial, &v))
        break;
      msleep(500);
      waited += 500;
      senselSerialFlushInput(serial);
    }
    if (!read_version(serial, &v)) {
      printf("could not read version after reset — re-run --probe\n");
      close_device(serial);
      return 1;
    }
    print_version(&v);
    printf("context: %s\n", in_boot_context(&v) ? "boot/factory" : "application");
    if (in_boot_context(&v)) {
      fprintf(stderr, "error: still in boot/factory context — header "
              "restore did not take; investigate before power-cycling\n");
      close_device(serial);
      return 1;
    }
    printf("device is back in application context — exit-boot complete\n");
    close_device(serial);
    return 0;
  }

  /* ---------- enter-dfu ---------- */
  if (opt_enter_dfu) {
    SenselSerialHandle *serial;
    warn_hardware("This mode WRITES register 0xed and RESETS the device "
                  "into the STM32 ROM system-memory bootloader. The device "
                  "re-enumerates as an ST DFU peripheral, NOT as a Morph — "
                  "power-cycle to return to normal operation.");
    serial = open_device(0);
    if (!serial) return 1;
    if (!enter_dfu(serial)) { close_device(serial); return 1; }
    printf("device should now appear as an STM32 DFU device "
           "(e.g. for dfu-util). Power-cycle to boot the Morph again.\n");
    return 0;
  }

  /* ---------- flash ---------- */
  if (opt_flash) {
    SenselSerialHandle *serial;
    warn_hardware("This mode REWRITES THE APPLICATION FIRMWARE IMAGE in "
                  "flash and resets the device twice. A bad image falls "
                  "back to factory firmware — recoverable, but the update "
                  "is untested on real hardware.");
    serial = open_device(0);
    if (!serial) return 1;

    serial = enter_boot_context(serial, (unsigned int)file_len);
    if (!serial) { close_device(serial); return 1; }

    if (!stream_firmware(serial, file, file_len)) {
      fprintf(stderr, "error: stream aborted — device remains in "
              "boot/factory context; safe to retry or power-cycle\n");
      close_device(serial);
      return 1;
    }

    if (!verify_readback(serial, file, file_len)) {
      fprintf(stderr, "error: verify aborted — NOT committing; device "
              "remains in boot/factory context\n");
      close_device(serial);
      return 1;
    }

    serial = commit_and_reconnect(serial, (unsigned int)file_len);
    if (!serial) { close_device(serial); return 1; }

    if (ref)
      post_verify(serial, ref, ref_len, opt_verify_full);

    printf("FLASH COMPLETE\n");
    close_device(serial);
    return 0;
  }

  usage(argv[0]);
  return 2;
}
