// Offline end-to-end test against the register-aware fake device: exercises
// the full public open path (probe, soft reset, ~20-register init,
// decompressor init), register round-trips, and streaming-device handling
// — all without hardware.
//
// Scenarios:
//   1. clean open: senselOpenDeviceByComPort succeeds, device info correct
//   2. register round-trips through the public API
//   3. abandoned stream: a client crashed while scanning; re-open must
//      recover the device via scan-disable + silence detection
//   4. close while streaming: senselClose without stop must terminate and
//      leave the device reopenable
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <time.h>
#include "sensel.h"
#include "sensel_device.h"
#include "testutil/fake_sensel.h"

static int failures = 0;

#define CHECK(desc, cond) do { \
  if (!(cond)) { printf("FAIL: %s\n", desc); failures++; } \
  else         { printf("ok:   %s\n", desc); } \
} while (0)

// Opens the fake device through the public API and validates the info the
// init path harvested. Returns the handle (caller closes) or NULL.
static SENSEL_HANDLE open_and_verify(const char *path)
{
  SENSEL_HANDLE handle = NULL;
  if (senselOpenDeviceByComPort(&handle, (unsigned char *)path) != SENSEL_OK)
    return NULL;

  {
    SenselFirmwareInfo fw;
    memset(&fw, 0, sizeof(fw));
    CHECK("firmware info readable", senselGetFirmwareInfo(handle, &fw) == SENSEL_OK);
    CHECK("fw minor version", fw.fw_version_minor == 19);

    SenselSensorInfo info;
    memset(&info, 0, sizeof(info));
    CHECK("sensor info readable", senselGetSensorInfo(handle, &info) == SENSEL_OK);
    CHECK("cols", info.num_cols == 185);
    CHECK("rows", info.num_rows == 105);
    CHECK("active area width 230 mm", info.width > 229.9f && info.width < 230.1f);
    CHECK("active area height 130 mm", info.height > 129.9f && info.height < 130.1f);

    unsigned char num_leds = 0;
    CHECK("LED count", senselGetNumAvailableLEDs(handle, &num_leds) == SENSEL_OK && num_leds == 24);

    unsigned short maxbright = 0;
    CHECK("max LED brightness", senselGetMaxLEDBrightness(handle, &maxbright) == SENSEL_OK && maxbright == 255);

  }
  return handle;
}

static void scenario_clean_open(void)
{
  int master_fd = -1;
  char slave_path[128] = {0};
  fake_sensel_cfg_t cfg = {0, 0, "SM01172411850", 0};
  pid_t pid = fake_sensel_start(&master_fd, slave_path, &cfg);
  if (pid <= 0) { printf("FAIL: fake device start\n"); failures++; return; }

  SENSEL_HANDLE handle = open_and_verify(slave_path);
  CHECK("clean open succeeds", handle != NULL);

  if (handle)
  {
    // register round-trips through the public API against the fake's store
    unsigned short rate_set = 125, rate_rb = 0;
    CHECK("set frame rate write succeeds",
          senselSetMaxFrameRate(handle, rate_set) == SENSEL_OK);
    CHECK("frame rate round-trip",
          senselGetMaxFrameRate(handle, &rate_rb) == SENSEL_OK && rate_rb == rate_set);

    SenselScanDetail detail_rb = SCAN_DETAIL_UNKNOWN;
    CHECK("set scan detail",
          senselSetScanDetail(handle, SCAN_DETAIL_LOW) == SENSEL_OK);
    CHECK("scan detail round-trip",
          senselGetScanDetail(handle, &detail_rb) == SENSEL_OK && detail_rb == SCAN_DETAIL_LOW);

    unsigned char merge = 0;
    CHECK("blob merge enabled value",
          senselGetContactsEnableBlobMerge(handle, &merge) == SENSEL_OK && merge == 1);

    unsigned char batt = 0;
    CHECK("battery percentage read",
          senselGetBatteryPercentage(handle, &batt) == SENSEL_OK && batt == 100);

    unsigned short brate_set = 8000, brate_rb = 0;
    CHECK("baseline increase rate write",
          senselSetBaselineIncreaseRate(handle, brate_set) == SENSEL_OK);
    CHECK("baseline increase rate round-trip",
          senselGetBaselineIncreaseRate(handle, &brate_rb) == SENSEL_OK && brate_rb == brate_set);

    unsigned char blen = 1;
    CHECK("baseline disable write",
          senselSetBaselineEnabled(handle, 0) == SENSEL_OK);
    CHECK("baseline enable round-trip",
          senselGetBaselineEnabled(handle, &blen) == SENSEL_OK && blen == 0);

    unsigned char sb = 1;
    CHECK("serial block disable write",
          senselSetSerialBlockEnabled(handle, 0) == SENSEL_OK);
    CHECK("serial block round-trip",
          senselGetSerialBlockEnabled(handle, &sb) == SENSEL_OK && sb == 0);

    senselClose(handle);
  }

  fake_sensel_stop(pid, master_fd);
}

// Counts the scan-disable events the fake reported on its event pipe.
static int drain_events(int fd)
{
  char buf[64];
  int n, total = 0;
  fcntl(fd, F_SETFL, O_NONBLOCK);
  while ((n = (int)read(fd, buf, sizeof(buf))) > 0)
    total += n;
  return total;
}

static double now_s(void)
{
  struct timespec ts;
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return ts.tv_sec + ts.tv_nsec / 1e9;
}

// Opens the fake and starts scanning so it streams. Returns the handle or NULL.
static SENSEL_HANDLE open_streaming(const char *path)
{
  SENSEL_HANDLE h = NULL;
  if (senselOpenDeviceByComPort(&h, (unsigned char *)path) != SENSEL_OK)
    return NULL;
  if (senselSetFrameContent(h, FRAME_CONTENT_CONTACTS_MASK) != SENSEL_OK ||
      senselStartScanning(h) != SENSEL_OK)
  {
    senselClose(h);
    return NULL;
  }
  usleep(100 * 1000); // let the stream establish
  return h;
}

// A client crashes while scanning, leaving the device streaming. The next
// open must recover it through the scan-disable + silence-detection path —
// verified via the fake's event pipe, not just by the open succeeding.
static void scenario_abandoned_stream_recovery(void)
{
  int master_fd = -1, ev[2];
  char slave_path[128] = {0};
  if (pipe(ev) != 0) { printf("FAIL: pipe\n"); failures++; return; }
  fake_sensel_cfg_t cfg = {0, 0, NULL, ev[1]};
  pid_t pid = fake_sensel_start(&master_fd, slave_path, &cfg);
  if (pid <= 0) { printf("FAIL: fake device start\n"); failures++; return; }

  SENSEL_HANDLE h1 = open_streaming(slave_path);
  CHECK("streaming setup", h1 != NULL);
  if (h1)
  {
    // Emulate the crash: drop the fd underneath the library without any
    // cleanup traffic. The fake keeps streaming (scan-enable still set).
    SenselDevice *dev = (SenselDevice *)h1;
    close(dev->sensor_serial.serial_fd);
    free(dev->frame_buffer);
    free(dev);
    drain_events(ev[0]);

    SENSEL_HANDLE h2 = NULL;
    SenselStatus st = senselOpenDeviceByComPort(&h2, (unsigned char *)slave_path);
    CHECK("abandoned streaming device recovered on re-open", st == SENSEL_OK && h2 != NULL);
    CHECK("recovery path disabled scanning on the device", drain_events(ev[0]) > 0);
    if (h2)
      senselClose(h2);
  }

  fake_sensel_stop(pid, master_fd);
  close(ev[0]);
  close(ev[1]);
}

// senselClose without senselStopScanning: the close-time soft reset meets a
// continuous frame stream. Must terminate in bounded time (regression for
// the unbounded input flush), and the device must be reopenable afterwards.
static void scenario_close_while_streaming(void)
{
  int master_fd = -1;
  char slave_path[128] = {0};
  fake_sensel_cfg_t cfg = {0, 0, NULL, 0};
  pid_t pid = fake_sensel_start(&master_fd, slave_path, &cfg);
  if (pid <= 0) { printf("FAIL: fake device start\n"); failures++; return; }

  SENSEL_HANDLE h1 = open_streaming(slave_path);
  CHECK("streaming setup", h1 != NULL);
  if (h1)
  {
    double t0 = now_s();
    senselClose(h1);
    double dt = now_s() - t0;
    CHECK("senselClose on a streaming device terminates within 10 s", dt < 10.0);

    SENSEL_HANDLE h2 = NULL;
    CHECK("device reopenable after close-while-streaming",
          senselOpenDeviceByComPort(&h2, (unsigned char *)slave_path) == SENSEL_OK && h2 != NULL);
    if (h2)
      senselClose(h2);
  }

  fake_sensel_stop(pid, master_fd);
}

int main(void)
{
  setvbuf(stdout, NULL, _IONBF, 0);
  printf("-- clean open + register round-trips --\n");
  scenario_clean_open();
  printf("-- abandoned streaming device recovery --\n");
  scenario_abandoned_stream_recovery();
  printf("-- close while streaming --\n");
  scenario_close_while_streaming();

  if (failures == 0)
    printf("test_offline_device: all tests passed\n");
  return failures ? 1 : 0;
}
