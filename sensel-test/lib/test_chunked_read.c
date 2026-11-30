// Offline end-to-end test of the chunked variable-size register read protocol
// against the fake device's flash-region model: initial request, host-paced
// continuation chunks, bit15 ack flow, byte-exact reassembly.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "testutil/fake_sensel.h"
#include "sensel_device.h"
#include "sensel_serial.h"
#include "sensel_register.h"

#define REGION_SIZE 17408

static unsigned char expected_content(unsigned int off)
{
  if (off == 0) return 0xca;
  if (off == 1) return 0xfe;
  if (off == 2) return 0xfe;
  if (off == 3) return 0xed;
  if (off == 4) return 0x00;
  if (off == 5) return 0x44;
  if (off < 12) return 0x00;
  if (off < 16) return (unsigned char[]){0, 4, 7, 8}[off - 12];
  return (unsigned char)((off * 37 + 11) & 0xff);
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

  // extraction loop mirroring what the dump tool will do
  unsigned char *image = malloc(REGION_SIZE);
  unsigned int offset = 0;
  int first = 1;
  int chunks = 0;
  unsigned int acked = 0;

  while (offset < REGION_SIZE)
  {
    unsigned int chunk_len = 0, flags = 0;
    SenselStatus st = _senselReadRegVSChunk(NULL, &serial, 0xc5, offset, first,
                                            image + offset, REGION_SIZE - offset,
                                            &chunk_len, &flags);
    if (st != SENSEL_OK)
    {
      printf("FAIL: chunk read error at offset %u\n", offset);
      failures++;
      break;
    }
    if (chunk_len == 0)
      break; // device end-of-data
    if (flags) acked++;
    offset += chunk_len;
    chunks++;
    first = 0;
  }

  if (!failures)
  {
    if (offset != REGION_SIZE)
    {
      printf("FAIL: extracted %u bytes, expected %u\n", offset, REGION_SIZE);
      failures++;
    }
    else
    {
      unsigned int i;
      for (i = 0; i < REGION_SIZE; i++)
      {
        if (image[i] != expected_content(i))
        {
          printf("FAIL: mismatch at byte %u: got %02x expected %02x\n",
                 i, image[i], expected_content(i));
          failures++;
          break;
        }
      }
    }
  }

  if (!failures)
    printf("PASS: %u bytes in %d chunks (%u acked), byte-exact reassembly\n",
           offset, chunks, acked);

  free(image);
  senselSerialClose(&serial);
  fake_sensel_stop(pid, master_fd);
  return failures ? 1 : 0;
}
