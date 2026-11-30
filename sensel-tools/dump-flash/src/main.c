/******************************************************************************************
* sensel-dump-flash — read-only extraction of the Morph's flash memory regions
*
* Implements the host-paced chunked variable-size read protocol decoded from the
* official SenselApp (see sensel-docs/protocol.md). STRICTLY READ-ONLY: this tool
* contains no write or commit capability of any kind. The worst realistic failure
* is a hung device, fixed by power-cycling.
*
* Usage:
*   sensel-dump-flash --region overlays --out overlays.bin   (default region)
*   sensel-dump-flash --region header    --out fwheader.bin
*   sensel-dump-flash --region firmware  --out firmware.bin
*   sensel-dump-flash --region factory   --out factory.bin
*
* Every extraction is read twice and written only if both passes agree
* byte-for-byte. Progress and a metadata summary go to stdout.
******************************************************************************************/

#include <stdio.h>
#include <unistd.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "sensel.h"
#include "sensel_device.h"
#include "sensel_serial.h"
#include "sensel_register.h"

typedef struct {
  const char  *name;
  unsigned char reg;
  unsigned int  fixed_size;   // exact size if known, 0 = discover via terminator
  unsigned int  default_cap;  // hard cap for discovery regions
} region_def_t;

static const region_def_t REGIONS[] = {
  { "overlays", 0xc5, 17408, 17408 },
  { "header",   0xc0, 52,    52 },
  { "firmware", 0xc4, 0,     1024 * 1024 },
  { "factory",  0xc7, 0,     1024 * 1024 },
  { "fullflash", 0xc5, 524288, 524288 },
  /* targeted windows — outputs match carve-flash artifact sizes */
  { "cali",     0xc1, 4096,  4096 },   /* 0x08020000 cali page (carve: calibration.bin) */
  { "serial",   0xc2, 4096,  4096 },   /* 0x08028000 serial-info page */
  { "meta-a",   0xc3, 2048,  2048 },   /* 0x0802a000 metadata window */
  { "meta-b",   0xc6, 2048,  2048 },   /* 0x0802a800 metadata window */
};

static unsigned long long fnv1a64(const unsigned char *buf, unsigned int len)
{
  unsigned long long h = 1469598103934665603ULL;
  unsigned int i;
  for (i = 0; i < len; i++)
  {
    h ^= buf[i];
    h *= 1099511628211ULL;
  }
  return h;
}

// Extracts one full pass of a region. Returns bytes extracted or 0 on error.
// End of data: zero-length chunk from the device, fixed size reached, or cap.
static unsigned int extract_pass(SenselSerialHandle *serial, unsigned char reg,
                                 unsigned char *buf, unsigned int target, unsigned int cap,
                                 int verbose)
{
  unsigned int offset = 0;
  const unsigned int CHUNK = 128;  /* device caps read responses at 128 bytes */

  while (offset < target && offset < cap)
  {
    unsigned int chunk_len = 0, flags = 0;
    unsigned int want = CHUNK;
    int attempt, ok = 0;

    if (want > cap - offset)
      want = cap - offset;

    /* random-access reads are stateless - a failed chunk can simply be
       re-requested without any stream alignment concerns */
    for (attempt = 0; attempt < 3 && !ok; attempt++)
    {
      if (attempt > 0)
      {
        usleep(100000);
        senselSerialFlushInput(serial);
      }
      if (_senselReadRegVSChunk(NULL, serial, reg, offset, 1,
                                buf + offset, want, &chunk_len, &flags) == SENSEL_OK)
        ok = 1;
    }
    if (!ok)
    {
      fprintf(stderr, "error: chunk read failed at offset %u after retries\n", offset);
      return 0;
    }
    if (chunk_len == 0)
    {
      if (verbose)
        printf("  end of data at offset %u\n", offset);
      break;
    }
    offset += chunk_len;
    if (chunk_len < want)
    {
      /* short response: the region ended mid-request */
      if (verbose)
        printf("  short final chunk (%u bytes) at offset %u\n", chunk_len, offset);
      break;
    }
    if (verbose && (offset % 4096) < CHUNK)
      printf("  %u bytes...\n", offset);
  }
  return offset;
}


/* Plain fixed-size register read (01-family) for context detection.
   Read-only; works in both application and boot/factory firmware. */
static int read_reg_u8(SenselSerialHandle *serial, unsigned char reg,
                       unsigned char *val)
{
  int attempt;
  for (attempt = 0; attempt < 3; attempt++)
  {
    if (attempt > 0)
      senselSerialFlushInput(serial);
    if (_senselReadReg(NULL, serial, reg, 1, val) == SENSEL_OK)
      return 1;
  }
  return 0;
}

/* Firmware context gate (same rule as flash-firmware): boot/factory
   reports 0.6.x (the extracted image decodes to 0.6.22); application
   reports 0.x with x > 6. Returns 1 = boot/factory, 0 = application,
   -1 = version regs unreadable. */
static int detect_context(SenselSerialHandle *serial)
{
  unsigned char major = 0, minor = 0;
  if (!read_reg_u8(serial, 0x07, &major) || !read_reg_u8(serial, 0x08, &minor))
    return -1;
  printf("firmware version %u.%u — %s context\n", major, minor,
         (major == 0 && minor <= 6) ? "boot/factory" : "application");
  return (major == 0 && minor <= 6) ? 1 : 0;
}

/* Boot/factory context extraction via the autonomous chunk stream
   (`81 <reg> 00` + per-chunk 0x01 flow bytes) — the only windowed-read
   form boot implements (its read dispatch has no random-access case).
   Stream length is device-side: each window streams its own-len field
   (0xc0 header -> 36, 0xc4 -> header +0x18 app size = the AES ciphertext
   view, 0xc5 -> overlay own-len, 0xc1/0xc2/0xc3/0xc6 -> region own-len;
   0xc7 -> 0/disabled). expected_len=0 reads until the device goes
   silent; buf_size caps storage, excess chunks are drained. */
static unsigned int extract_pass_stream(SenselSerialHandle *serial, unsigned char reg,
                                        unsigned char *buf, unsigned int cap,
                                        int verbose)
{
  int attempt;
  for (attempt = 0; attempt < 2; attempt++)
  {
    unsigned int got = 0;
    if (attempt > 0)
    {
      senselSerialFlushInput(serial);
      usleep(100000);
    }
    if (_senselReadRegVSStream(NULL, serial, reg, 0, buf, cap, &got) == SENSEL_OK)
    {
      if (verbose)
        printf("  stream complete: %u bytes\n", got);
      return got;
    }
  }
  return 0;
}

/* Full-flash extraction through window 0xc5 with wrapping uint32 offsets
   (hardware-validated on fw 0.19.216). File layout: file offset 0 = flash
   base 0x08000000. Window-relative read offset rel = file_offset - 458752,
   passed to the device as a wrapping uint32.

   Validated memory geometry:
     chunks 0..3582    rel -458752..-129   readable (absolute flash below the window base)
     chunk  3583       rel -128..-1        UNREADABLE boundary zone - filled with 0xff,
                                           never requested (neighbors are all ff)
     chunks 3584..4095 rel 0..+65535       readable (window forward)

   HARD SAFETY: reading outside rel [-458752, +65535] wedges the device
   (recoverable by power cycle, but costly). The clamp check runs before
   every single request. */
#define FF_TOTAL      524288
#define FF_CHUNK      128
#define FF_CHUNKS     (FF_TOTAL / FF_CHUNK)
#define FF_GAP_CHUNK  3583
#define FF_REL_MIN    (-458752)
#define FF_REL_MAX    65535
#define FF_EMPTYZONE_START 393216  /* flash+0x60000: high memory may read 00 or ff when empty (hardware-observed boundary) */

static unsigned int extract_fullflash_pass(SenselSerialHandle *serial, unsigned char *buf,
                                           int verbose, unsigned int *resync_count)
{
  unsigned char scratch[16];
  unsigned int ci;
  unsigned int resyncs = 0;

  for (ci = 0; ci < FF_CHUNKS; ci++)
  {
    unsigned int file_offset = ci * FF_CHUNK;
    int rel;
    unsigned int wire_offset;
    int attempt, ok = 0;

    if (ci == FF_GAP_CHUNK)
    {
      memset(buf + file_offset, 0xff, FF_CHUNK);
      continue;
    }

    rel = (int)file_offset - 458752;
    if (rel < FF_REL_MIN || rel > FF_REL_MAX)
    {
      fprintf(stderr, "error: safety clamp violated at chunk %u (rel %d) - aborting\n", ci, rel);
      return 0;
    }
    wire_offset = (unsigned int)rel;

    for (attempt = 0; attempt < 6 && !ok; attempt++)
    {
      unsigned int chunk_len = 0, flags = 0;
      if (attempt >= 2)
      {
        /* resync: flush, send the flow-control byte, then a known-answer
           read at rel 0 - the overlay region must start ca fe fe ed */
        unsigned char sync_byte = 0x01;
        unsigned int ka_len = 0, ka_flags = 0;
        senselSerialFlushInput(serial);
        senselSerialWrite(serial, &sync_byte, 1);
        usleep(50000);
        if (_senselReadRegVSChunk(NULL, serial, 0xc5, 0, 1, scratch, 16,
                                  &ka_len, &ka_flags) == SENSEL_OK &&
            ka_len >= 4 && scratch[0] == 0xca && scratch[1] == 0xfe &&
            scratch[2] == 0xfe && scratch[3] == 0xed)
        {
          resyncs++;
        }
        else
          continue;  /* resync itself failed - retry */
      }
      else if (attempt > 0)
        usleep(50000);

      if (_senselReadRegVSChunk(NULL, serial, 0xc5, wire_offset, 1,
                                buf + file_offset, FF_CHUNK, &chunk_len, &flags) == SENSEL_OK &&
          chunk_len > 0)
      {
        if (chunk_len < FF_CHUNK)
          memset(buf + file_offset + chunk_len, 0xff, FF_CHUNK - chunk_len);
        ok = 1;
      }
    }
    if (!ok)
    {
      fprintf(stderr, "error: chunk %u (rel %d) failed after retries\n", ci, rel);
      return 0;
    }
    if (verbose && ci % 256 == 0)
      printf("  %u/%u chunks\n", ci, FF_CHUNKS);
  }
  *resync_count = resyncs;
  return FF_TOTAL;
}

static void usage(const char *argv0)
{
  fprintf(stderr,
    "usage: %s --region NAME --out FILE [--max BYTES] [--port DEV] [--verbose]\n"
    "  regions: overlays (17408 bytes, default), header, firmware, factory, fullflash,\n"
    "           cali, serial, meta-a, meta-b (window dumps matching carve artifacts)\n"
    "  strictly read-only; every extraction is verified by a second pass\n", argv0);
}

int main(int argc, char **argv)
{
  const region_def_t *region = &REGIONS[0];
  const char *out_path = NULL;
  const char *port_path = NULL;
  unsigned int cap_override = 0;
  int verbose = 0;
  int i;

  for (i = 1; i < argc; i++)
  {
    if (!strcmp(argv[i], "--region") && i + 1 < argc)
    {
      unsigned int r;
      region = NULL;
      for (r = 0; r < sizeof(REGIONS) / sizeof(REGIONS[0]); r++)
        if (!strcmp(argv[i + 1], REGIONS[r].name))
          region = &REGIONS[r];
      if (!region)
      {
        fprintf(stderr, "error: unknown region '%s'\n", argv[i + 1]);
        return 2;
      }
      i++;
    }
    else if (!strcmp(argv[i], "--out") && i + 1 < argc)
      out_path = argv[++i];
    else if (!strcmp(argv[i], "--max") && i + 1 < argc)
      cap_override = (unsigned int)strtoul(argv[++i], NULL, 0);
    else if (!strcmp(argv[i], "--port") && i + 1 < argc)
      port_path = argv[++i];
    else if (!strcmp(argv[i], "--verbose"))
      verbose = 1;
    else
    {
      usage(argv[0]);
      return 2;
    }
  }

  if (!out_path)
  {
    usage(argv[0]);
    return 2;
  }
  if (!region)
    region = &REGIONS[0];

  unsigned int target = region->fixed_size ? region->fixed_size
                        : (cap_override ? cap_override : region->default_cap);
  unsigned int cap    = cap_override ? cap_override
                        : (region->fixed_size ? region->fixed_size : region->default_cap);
  if (target > cap) target = cap;

  /* Open the serial port directly rather than through senselOpenDeviceByID:
     the library open path writes a soft reset to the device, and a read-only
     extraction tool should not write anything at all. When --port is given
     the device-list scan is skipped entirely - the scan's open/probe/close
     cycle perturbs the port state and breaks the autonomous chunk stream. */
  const char *port = port_path;
  SenselDeviceList list;

  if (!port)
  {
    if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    {
      fprintf(stderr, "error: no Sensel Morph found\n");
      return 1;
    }
    port = (const char *)list.devices[0].com_port;
  }

  static SenselSerialHandle serial_storage;
  memset(&serial_storage, 0, sizeof(serial_storage));
  if (!senselSerialOpenDeviceByComPort(&serial_storage, (char *)port))
  {
    fprintf(stderr, "error: could not open device port %s\n", port);
    return 1;
  }
  SenselSerialHandle *serial = &serial_storage;
  printf("device port %s opened read-only; region '%s' (register 0x%02x), target %u bytes\n",
         port, region->name, region->reg, target);

  /* The random-access read form (used by every non-fullflash region and by
     fullflash itself) exists only in the application image. In boot/factory
     context the autonomous stream form is the only windowed read — route
     per-region extraction through it there. fullflash needs the wrapped
     0xc5 offsets, which boot cannot express. */
  int boot_ctx = detect_context(serial);
  if (boot_ctx == 1 && !strcmp(region->name, "fullflash"))
  {
    fprintf(stderr, "error: fullflash requires application context — the wrapped-offset\n"
                    "       0xc5 reads have no boot-firmware equivalent. Dump per-region\n"
                    "       instead (header/firmware/overlays all work via the stream).\n");
    senselSerialClose(serial);
    return 1;
  }
  if (boot_ctx == 1)
    printf("note: boot context — '%s' streams its device-side own-len; 0xc4 yields the\n"
           "      AES-encrypted view (compare against the source .sensel), 0xc0 yields\n"
           "      the 36-byte header own-len, 0xc7 is disabled (length 0)\n",
           region->name);

  if (!strcmp(region->name, "fullflash"))
  {
    unsigned char *buf1 = malloc(FF_TOTAL);
    unsigned char *buf2 = malloc(FF_TOTAL);
    unsigned int resync1 = 0, resync2 = 0, emptyzones = 0, len_a, len_b;
    unsigned int ci;
    int hardfail = 0;

    if (!buf1 || !buf2)
    {
      fprintf(stderr, "error: out of memory\n");
      senselSerialClose(serial);
      return 1;
    }

    printf("pass 1 (full 512KB flash, wrapped offsets)...\n");
    len_a = extract_fullflash_pass(serial, buf1, verbose, &resync1);
    if (len_a != FF_TOTAL)
    {
      fprintf(stderr, "error: pass 1 failed\n");
      senselSerialClose(serial);
      free(buf1); free(buf2);
      return 1;
    }
    printf("pass 1 complete (%u resyncs)\n", resync1);

    usleep(300000);
    senselSerialFlushInput(serial);

    printf("pass 2 (verification)...\n");
    len_b = extract_fullflash_pass(serial, buf2, verbose, &resync2);
    senselSerialClose(serial);
    if (len_b != FF_TOTAL)
    {
      fprintf(stderr, "error: pass 2 failed\n");
      free(buf1); free(buf2);
      return 1;
    }
    printf("pass 2 complete (%u resyncs)\n", resync2);

    /* verification: strict below FF_EMPTYZONE_START; above it, chunks may
       legitimately read as all-00 in one pass and all-ff in the other
       (both mean empty) - tolerate exactly that form and normalize to ff */
    for (ci = 0; ci < FF_CHUNKS; ci++)
    {
      unsigned char *c1 = buf1 + ci * FF_CHUNK;
      unsigned char *c2 = buf2 + ci * FF_CHUNK;
      unsigned int j;
      if (memcmp(c1, c2, FF_CHUNK) == 0)
        continue;
      if (ci * FF_CHUNK >= FF_EMPTYZONE_START)
      {
        int empty1 = 1, empty2 = 1;
        for (j = 0; j < FF_CHUNK; j++)
        {
          if (c1[j] != 0x00 && c1[j] != 0xff) empty1 = 0;
          if (c2[j] != 0x00 && c2[j] != 0xff) empty2 = 0;
        }
        if (empty1 && empty2)
        {
          memset(c1, 0xff, FF_CHUNK);
          emptyzones++;
          continue;
        }
      }
      fprintf(stderr, "error: verification mismatch at chunk %u (file 0x%x)\n",
              ci, ci * FF_CHUNK);
      hardfail = 1;
    }
    if (hardfail)
    {
      fprintf(stderr, "error: passes disagree - no output written\n");
      free(buf1); free(buf2);
      return 1;
    }

    /* write temp file then rename into place */
    {
      char tmp_path[4096];
      snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", out_path);
      FILE *f = fopen(tmp_path, "wb");
      if (!f)
      {
        fprintf(stderr, "error: cannot write %s\n", tmp_path);
        free(buf1); free(buf2);
        return 1;
      }
      fwrite(buf1, 1, FF_TOTAL, f);
      fclose(f);
      if (rename(tmp_path, out_path) != 0)
      {
        fprintf(stderr, "error: cannot rename output\n");
        free(buf1); free(buf2);
        return 1;
      }
    }

    {
      unsigned long long h = fnv1a64(buf1, FF_TOTAL);
      char meta_path[4096];
      snprintf(meta_path, sizeof(meta_path), "%s.meta", out_path);
      FILE *m = fopen(meta_path, "w");
      if (m)
      {
        time_t now = time(NULL);
        fprintf(m, "date: %s", ctime(&now));
        fprintf(m, "bytes: %u\n", FF_TOTAL);
        fprintf(m, "fnv1a64: %016llx\n", h);
        fprintf(m, "resyncs: %u\n", resync1 + resync2);
        fprintf(m, "emptyzone_normalizations: %u\n", emptyzones);
        fprintf(m, "note: file offset 0 = flash base 0x08000000; file [458624,458752) filled 0xff (unreadable boundary zone)\n");
        fclose(m);
      }
      printf("wrote %s: %u bytes, fnv1a64 %016llx, two passes verified, %u empty-zone normalizations\n",
             out_path, FF_TOTAL, h, emptyzones);
    }

    free(buf1);
    free(buf2);
    return 0;
  }

  unsigned char *pass1 = malloc(cap);
  unsigned char *pass2 = malloc(cap);
  if (!pass1 || !pass2)
  {
    fprintf(stderr, "error: out of memory\n");
    senselSerialClose(serial);
    return 1;
  }

  printf("pass 1...\n");
  unsigned int len1 = boot_ctx == 1
      ? extract_pass_stream(serial, region->reg, pass1, cap, verbose)
      : extract_pass(serial, region->reg, pass1, target, cap, verbose);
  printf("pass 1: %u bytes\n", len1);

  if (len1 == 0)
  {
    fprintf(stderr, "error: extraction failed — device may need a power cycle\n");
    if (boot_ctx != 1 && (region->reg == 0xc4 || region->reg == 0xc7))
      fprintf(stderr, "hint: region 0x%02x is read-protected in application context —\n"
                      "      enter boot context (sensel-flash-firmware --enter-boot) for\n"
                      "      the firmware ciphertext view\n", region->reg);
    senselSerialClose(serial);
    free(pass1); free(pass2);
    return 1;
  }

  printf("pass 2 (verification)...\n");
  unsigned int len2 = boot_ctx == 1
      ? extract_pass_stream(serial, region->reg, pass2, cap, verbose)
      : extract_pass(serial, region->reg, pass2, len1, cap, verbose);
  printf("pass 2: %u bytes\n", len2);

  senselSerialClose(serial);

  if (len2 != len1 || memcmp(pass1, pass2, len1) != 0)
  {
    fprintf(stderr, "error: verification failed — passes disagree (%u vs %u bytes); "
                    "no output written\n", len1, len2);
    free(pass1); free(pass2);
    return 1;
  }

  // write temp file then rename into place
  char tmp_path[4096];
  snprintf(tmp_path, sizeof(tmp_path), "%s.tmp", out_path);
  FILE *f = fopen(tmp_path, "wb");
  if (!f)
  {
    fprintf(stderr, "error: cannot write %s\n", tmp_path);
    free(pass1); free(pass2);
    return 1;
  }
  fwrite(pass1, 1, len1, f);
  fclose(f);
  if (rename(tmp_path, out_path) != 0)
  {
    fprintf(stderr, "error: cannot rename %s to %s\n", tmp_path, out_path);
    free(pass1); free(pass2);
    return 1;
  }

  printf("wrote %s: %u bytes, fnv1a64 %016llx, two passes bit-identical\n",
         out_path, len1, fnv1a64(pass1, len1));

  free(pass1);
  free(pass2);
  return 0;
}
