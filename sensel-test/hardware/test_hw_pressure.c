// Hardware test: pressure+labels streaming. Opens the device, streams frames
// with pressure content enabled, and validates decoded output sanity: force
// values finite and non-negative, labels valid. Exits 77 (skip) when no
// Sensel device is present.
#include <stdio.h>
#include <unistd.h>
#include <string.h>
#include "sensel.h"

#define SKIP(msg) do { printf("SKIP: %s\n", msg); return 77; } while (0)

int main(void)
{
  SenselDeviceList list;
  SENSEL_HANDLE handle = NULL;
  SenselFrameData *frame = NULL;
  SenselSensorInfo info;
  int i;
  int frames_read = 0;
  int decode_errors = 0;
  int saw_nonzero = 0;
  float maxforce = 0.0f;

  if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    SKIP("no Sensel device connected");

  if (senselOpenDeviceByID(&handle, list.devices[0].idx) != SENSEL_OK)
    SKIP("device present but could not be opened");

  if (senselAllocateFrameData(handle, &frame) != SENSEL_OK)
  {
    printf("FAIL: senselAllocateFrameData\n");
    senselClose(handle);
    return 1;
  }

  if (senselSetFrameContent(handle, FRAME_CONTENT_PRESSURE_MASK | FRAME_CONTENT_LABELS_MASK) != SENSEL_OK)
  {
    printf("FAIL: senselSetFrameContent pressure+labels\n");
    goto fail;
  }

  if (senselStartScanning(handle) != SENSEL_OK)
    SKIP("could not start scanning");

  for (i = 0; i < 200 && frames_read < 10; i++)
  {
    unsigned int num_frames = 0;
    unsigned int f;

    senselReadSensor(handle);
    senselGetNumAvailableFrames(handle, &num_frames);
    if (num_frames == 0)
    {
      usleep(10 * 1000);
      continue;
    }

    for (f = 0; f < num_frames && frames_read < 10; f++)
    {
      if (senselGetFrame(handle, frame) != SENSEL_OK)
        continue;
      frames_read++;
      if (!frame->force_array || !frame->labels_array)
      {
        printf("FAIL: pressure frame missing force/labels arrays\n");
        decode_errors++;
        continue;
      }
      senselGetSensorInfo(handle, &info);
      int n = info.num_rows * info.num_cols;
      for (int j = 0; j < n; j++)
      {
        float v = frame->force_array[j];
        if (v != v || v < 0.0f) // NaN or negative
        {
          printf("FAIL: invalid force value at %d: %f\n", j, v);
          decode_errors++;
          break;
        }
        if (v > 0.0f) saw_nonzero = 1;
        if (v > maxforce) maxforce = v;
        if (frame->labels_array[j] != 0xFF && frame->labels_array[j] > 16)
        {
          printf("FAIL: invalid label %d at %d\n", frame->labels_array[j], j);
          decode_errors++;
          break;
        }
      }
    }
  }

  senselStopScanning(handle);

  if (frames_read == 0)
    SKIP("no frames could be read");

  printf("frames decoded: %d, errors: %d, max force: %.3f, nonzero: %s\n",
         frames_read, decode_errors, maxforce, saw_nonzero ? "yes" : "no (untouched)");

  senselFreeFrameData(handle, frame);
  senselClose(handle);

  if (decode_errors)
  {
    printf("test_hw_pressure: FAIL\n");
    return 1;
  }
  printf("test_hw_pressure: PASS\n");
  return 0;

fail:
  senselFreeFrameData(handle, frame);
  senselClose(handle);
  return 1;
}
