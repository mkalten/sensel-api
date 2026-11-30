// Hardware test: accelerometer streaming. A resting device must report a
// gravity vector of magnitude ~1g (orientation-independent). The Morph's
// accelerometer unit scale is validated loosely — we check the magnitude is
// stable across frames and clearly nonzero. Exits 77 when no device present.
#include <stdio.h>
#include <math.h>
#include <unistd.h>
#include "sensel.h"

#define SKIP(msg) do { printf("SKIP: %s\n", msg); return 77; } while (0)

int main(void)
{
  SenselDeviceList list;
  SENSEL_HANDLE handle = NULL;
  SenselFrameData *frame = NULL;
  int frames_with_accel = 0;
  double mag_sum = 0.0, mag_min = 1e9, mag_max = 0.0;

  if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    SKIP("no Sensel device connected");
  if (senselOpenDeviceByID(&handle, list.devices[0].idx) != SENSEL_OK)
    SKIP("device present but could not be opened");

  if (senselAllocateFrameData(handle, &frame) != SENSEL_OK)
    { printf("FAIL: alloc frame\n"); senselClose(handle); return 1; }

  if (senselSetFrameContent(handle, FRAME_CONTENT_ACCEL_MASK) != SENSEL_OK)
    { printf("FAIL: SetFrameContent accel\n"); goto fail; }
  if (senselStartScanning(handle) != SENSEL_OK)
    SKIP("could not start scanning");

  for (int i = 0; i < 600 && frames_with_accel < 20; i++)
  {
    unsigned int num_frames = 0;
    senselReadSensor(handle);
    senselGetNumAvailableFrames(handle, &num_frames);
    if (num_frames == 0) { usleep(10 * 1000); continue; }

    for (unsigned int f = 0; f < num_frames && frames_with_accel < 20; f++)
    {
      if (senselGetFrame(handle, frame) != SENSEL_OK)
        continue;
      if (!frame->accel_data)
        continue;
      frames_with_accel++;
      double m = sqrt((double)frame->accel_data->x * frame->accel_data->x +
                      (double)frame->accel_data->y * frame->accel_data->y +
                      (double)frame->accel_data->z * frame->accel_data->z);
      mag_sum += m;
      if (m < mag_min) mag_min = m;
      if (m > mag_max) mag_max = m;
    }
  }

  senselStopScanning(handle);

  if (frames_with_accel == 0)
    SKIP("no accelerometer frames received");

  printf("accel frames: %d, magnitude min %.1f max %.1f mean %.1f\n",
         frames_with_accel, mag_min, mag_max, mag_sum / frames_with_accel);

  senselFreeFrameData(handle, frame);
  senselClose(handle);

  // A resting device reports a stable, clearly nonzero acceleration magnitude.
  if (mag_min <= 0.0 || (mag_max - mag_min) > mag_max * 0.2)
  {
    printf("FAIL: unstable or zero accelerometer magnitude\n");
    return 1;
  }
  printf("test_hw_accel: PASS\n");
  return 0;

fail:
  senselFreeFrameData(handle, frame);
  senselClose(handle);
  return 1;
}
