// Hardware test: repeated scan/open/stream/close cycles with realistic
// pacing. Regression test for the serial reliability work. Exits 77 when
// no device is present.
#include <stdio.h>
#include <unistd.h>
#include "sensel.h"

#define SKIP(msg) do { printf("SKIP: %s\n", msg); return 77; } while (0)
#define CYCLES 5

int main(void)
{
  SenselDeviceList list;
  int scan_failures = 0, open_failures = 0, stream_failures = 0, ok_cycles = 0;

  if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    SKIP("no Sensel device connected");

  for (int cycle = 0; cycle < CYCLES; cycle++)
  {
    SENSEL_HANDLE handle = NULL;
    SenselFrameData *frame = NULL;
    int frames_read = 0;

    if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    {
      scan_failures++;
      usleep(300 * 1000);
      continue;
    }

    if (senselOpenDeviceByID(&handle, list.devices[0].idx) != SENSEL_OK)
    {
      open_failures++;
      printf("cycle %d: open failed\n", cycle + 1);
      usleep(300 * 1000);
      continue;
    }

    if (senselAllocateFrameData(handle, &frame) == SENSEL_OK &&
        senselSetFrameContent(handle, FRAME_CONTENT_CONTACTS_MASK) == SENSEL_OK &&
        senselStartScanning(handle) == SENSEL_OK)
    {
      for (int i = 0; i < 50 && frames_read < 3; i++)
      {
        unsigned int num_frames = 0;
        senselReadSensor(handle);
        senselGetNumAvailableFrames(handle, &num_frames);
        if (num_frames == 0) { usleep(10 * 1000); continue; }
        for (unsigned int f = 0; f < num_frames && frames_read < 3; f++)
          if (senselGetFrame(handle, frame) == SENSEL_OK)
            frames_read++;
      }
      senselStopScanning(handle);
    }

    if (frames_read == 0)
    {
      stream_failures++;
      printf("cycle %d: no frames\n", cycle + 1);
    }
    else
      ok_cycles++;

    if (frame)
      senselFreeFrameData(handle, frame);
    senselClose(handle);
    usleep(300 * 1000);
  }

  printf("stress: %d/%d cycles ok (scan failures %d, open failures %d, stream failures %d)\n",
         ok_cycles, CYCLES, scan_failures, open_failures, stream_failures);

  if (ok_cycles < CYCLES - 1) // allow at most one flaky cycle
  {
    printf("test_hw_stress: FAIL\n");
    return 1;
  }
  printf("test_hw_stress: PASS\n");
  return 0;
}
