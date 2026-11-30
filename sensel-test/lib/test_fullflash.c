// Offline end-to-end test of the full-flash extraction geometry against the
// fake device's synthetic 512KB memory model: wrapping uint32 offsets through
// window 0xc5, the unreadable gap chunk filled 0xff without being requested,
// byte-exact reassembly of the whole address space.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "testutil/fake_sensel.h"
#include "sensel_device.h"
#include "sensel_serial.h"
#include "sensel_register.h"

#define FF_TOTAL 524288
#define FF_CHUNK 128
#define FF_CHUNKS (FF_TOTAL / FF_CHUNK)
#define FF_GAP_CHUNK 3583

/* expected content, replicating the fake's dual-mode serving exactly */
static unsigned char expected_content(unsigned int file_off)
{
  /* overlay region: file [458752, 458752+17408) is read via positive rels
     [0, 17408) and served by the classic overlay content function */
  if (file_off >= 458752 && file_off < 458752 + 17408)
  {
    unsigned int rel = file_off - 458752;
    if (rel == 0) return 0xca;
    if (rel == 1) return 0xfe;
    if (rel == 2) return 0xfe;
    if (rel == 3) return 0xed;
    if (rel == 4) return 0x00;
    if (rel == 5) return 0x44;
    if (rel < 12) return 0x00;
    if (rel < 16) return (unsigned char[]){0, 4, 7, 8}[rel - 12];
    return (unsigned char)((rel * 37 + 11) & 0xff);
  }
  /* gap zone: never requested, filled 0xff by the extraction */
  if (file_off >= 458624 && file_off < 458752)
    return 0xff;
  /* everything else: the fullflash model */
  if (file_off < 8)
    return (unsigned char[]){0xf8, 0xff, 0x00, 0x20, 0xf5, 0xa7, 0x01, 0x08}[file_off];
  if (file_off >= 0x2b000 && file_off < 0x2b008)
    return (unsigned char[]){0xf8, 0xff, 0x00, 0x20, 0x29, 0xd8, 0x04, 0x08}[file_off - 0x2b000];
  if ((file_off >= 8 && file_off < 0x20000) || (file_off >= 0x2b008 && file_off < 0x5c2a0))
    return (unsigned char)(((file_off * 2654435761u) >> 24) ^ (file_off & 0xff));
  return 0xff;
}

int main(void)
{
  int master_fd;
  char slave_path[128];
  fake_sensel_cfg_t cfg = {0, 0, NULL, 0};
  pid_t pid = fake_sensel_start(&master_fd, slave_path, &cfg);
  int failures = 0;

  if (pid <= 0)
  {
    printf("FAIL: could not start fake device\n");
    return 1;
  }

  SenselSerialHandle serial;
  memset(&serial, 0, sizeof(serial));
  if (!senselSerialOpenDeviceByComPort(&serial, slave_path))
  {
    printf("FAIL: could not open fake device port\n");
    fake_sensel_stop(pid, master_fd);
    return 1;
  }

  /* extraction loop mirroring sensel-dump-flash --region fullflash:
     4096 chunks of 128 bytes; the gap chunk is skipped and filled 0xff */
  unsigned char *image = malloc(FF_TOTAL);
  unsigned int ci;
  int chunks = 0;

  for (ci = 0; ci < FF_CHUNKS; ci++)
  {
    unsigned int file_offset = ci * FF_CHUNK;
    int rel;
    unsigned int wire_offset;

    if (ci == FF_GAP_CHUNK)
    {
      memset(image + file_offset, 0xff, FF_CHUNK);
      continue;
    }
    rel = (int)file_offset - 458752;
    wire_offset = (unsigned int)rel;

    {
      unsigned int chunk_len = 0, flags = 0;
      SenselStatus st = _senselReadRegVSChunk(NULL, &serial, 0xc5, wire_offset, 1,
                                              image + file_offset, FF_CHUNK,
                                              &chunk_len, &flags);
      if (st != SENSEL_OK || chunk_len != FF_CHUNK)
      {
        printf("FAIL: chunk %u read error (status %d, len %u)\n", ci, st, chunk_len);
        failures++;
        break;
      }
    }
    chunks++;
  }

  if (!failures)
  {
    unsigned int i;
    for (i = 0; i < FF_TOTAL; i++)
    {
      if (image[i] != expected_content(i))
      {
        printf("FAIL: mismatch at file byte %u (0x%x): got %02x expected %02x\n",
               i, i, image[i], expected_content(i));
        failures++;
        break;
      }
    }
  }

  if (!failures)
    printf("PASS: full 512KB in %d reads + gap fill, byte-exact across wrapped offsets\n",
           chunks);

  free(image);
  senselSerialClose(&serial);
  fake_sensel_stop(pid, master_fd);
  return failures ? 1 : 0;
}
