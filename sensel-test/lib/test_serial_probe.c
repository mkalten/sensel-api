// Tests for the serial open/probe logic against a fake device implemented
// on the master side of a pty pair. No hardware required.
//
// Scenarios:
//   1. clean probe: fake device answers the magic register read -> open succeeds
//   2. stale input: garbage bytes are queued before the first probe; the first
//      probe must fail, the drain+retry must succeed
//   3. wrong magic: device answers but is not a Sensel -> open fails
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <signal.h>
#ifdef __APPLE__
#include <util.h>
#else
#include <pty.h>
#endif

#include "sensel_serial.h"
#include "sensel_register.h"

// The probe path always passes a NULL device handle, so the async-frame
// drain in sensel_register.c is never exercised here; satisfy the linker
// with a stub instead of pulling in all of sensel.c.
unsigned char _senselReadFrame(SenselDevice *device)
{
  (void)device;
  return 0;
}

#define PT_READ_ACK 1

static int failures = 0;

#define CHECK(desc, cond) do { \
  if (!(cond)) { printf("FAIL: %s\n", desc); failures++; } \
  else         { printf("ok:   %s\n", desc); } \
} while (0)

// Fake device loop running in the child process on the master fd.
// Answers every fixed-size read of register 0 with the given magic bytes.
// If garbage_len > 0, writes that many garbage bytes first (simulating
// leftover output of a wedged/streaming device).
static void fake_device(int master_fd, const char *magic, int garbage_len)
{
  unsigned char cmd[3];
  int i;

  if (garbage_len > 0)
  {
    unsigned char junk[64];
    memset(junk, 0x09, sizeof(junk)); // async-frame-looking noise
    for (i = 0; i < garbage_len; i++)
      if (write(master_fd, junk, 1) != 1) _exit(2);
  }

  for (;;)
  {
    // read the 3-byte read command; exit when the parent closes the pty
    int got = 0;
    while (got < 3)
    {
      int r = (int)read(master_fd, cmd + got, 3 - got);
      if (r <= 0) _exit(0);
      got += r;
    }

    if (cmd[0] == 0x81 && cmd[1] == 0x00 && cmd[2] == 6)
    {
      unsigned char resp[11];
      unsigned char checksum = 0;
      resp[0] = PT_READ_ACK;   // ack
      resp[1] = 0x00;          // reg
      resp[2] = 0x06;          // size lo
      resp[3] = 0x00;          // size hi
      memcpy(resp + 4, magic, 6);
      for (i = 0; i < 6; i++) checksum += (unsigned char)magic[i];
      resp[10] = checksum;
      if (write(master_fd, resp, sizeof(resp)) != (int)sizeof(resp))
        _exit(2);
    }
    // unknown commands are ignored, simulating a device that drops them
  }
}

// Starts a fake device child process; returns child pid and fills master fd
// and slave path. The caller must stop the child with kill().
static pid_t start_fake(int *master_fd_out, char *slave_path, int path_size,
                        const char *magic, int garbage_len)
{
  int master_fd, slave_fd;
  pid_t pid;

  if (openpty(&master_fd, &slave_fd, slave_path, NULL, NULL) != 0)
    return -1;
  (void)path_size;

  pid = fork();
  if (pid == 0)
  {
    close(slave_fd);
    fake_device(master_fd, magic, garbage_len);
    _exit(0);
  }

  close(slave_fd);
  *master_fd_out = master_fd;
  return pid;
}

static void stop_fake(pid_t pid, int master_fd)
{
  if (pid > 0)
  {
    kill(pid, SIGTERM);
    waitpid(pid, NULL, 0);
  }
  close(master_fd);
}

static int run_scenario(const char *desc, const char *magic, int garbage_len,
                        int expect_open)
{
  int master_fd = -1;
  char slave_path[128] = {0};
  SenselSerialHandle serial;
  pid_t pid;
  int result;

  pid = start_fake(&master_fd, slave_path, sizeof(slave_path), magic, garbage_len);
  if (pid <= 0)
  {
    printf("FAIL: %s (could not start fake device)\n", desc);
    return 1;
  }

  memset(&serial, 0, sizeof(serial));
  serial.serial_fd = -1;
  result = senselSerialOpen2(&serial, slave_path);
  if (result)
    senselSerialClose(&serial);

  stop_fake(pid, master_fd);
  CHECK(desc, (result != 0) == (expect_open != 0));
  return 0;
}

int main(void)
{
  run_scenario("clean probe succeeds", "S3NS31", 0, 1);
  run_scenario("stale input drained, retry succeeds", "S3NS31", 32, 1);
  run_scenario("wrong magic rejected", "X3NS31", 0, 0);
  run_scenario("wrong magic with garbage rejected", "N0P3!!", 32, 0);

  if (failures == 0)
    printf("test_serial_probe: all tests passed\n");
  return failures ? 1 : 0;
}
