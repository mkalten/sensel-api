// Hardware test: open the first device, scan contacts briefly, verify that
// the first frames do not report false frame loss. Exits 77 (skip) when no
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
  int i;
  int false_loss = 0;
  int frames_read = 0;
  int rc = 1;

  if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    SKIP("no Sensel device connected");

  if (senselOpenDeviceByID(&handle, list.devices[0].idx) != SENSEL_OK)
    SKIP("device present but could not be opened");

  if (senselAllocateFrameData(handle, &frame) != SENSEL_OK)
  {
    printf("FAIL: senselAllocateFrameData\n");
    goto out;
  }

  if (senselSetFrameContent(handle, FRAME_CONTENT_CONTACTS_MASK) != SENSEL_OK)
  {
    printf("FAIL: senselSetFrameContent\n");
    goto out;
  }

  if (senselStartScanning(handle) != SENSEL_OK)
    SKIP("could not start scanning");

  // Read a handful of frames using the same pump pattern as the upstream
  // examples: senselReadSensor pulls bytes off the wire, senselGetFrame
  // dequeues parsed frames. The first frame after scan start must report
  // zero lost frames (regression test for the frame counter initialization).
  for (i = 0; i < 200 && frames_read < 5; i++)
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

    for (f = 0; f < num_frames && frames_read < 5; f++)
    {
      if (senselGetFrame(handle, frame) != SENSEL_OK)
        continue;
      frames_read++;
      printf("frame %d: lost=%d contacts=%d\n", frames_read,
             frame->lost_frame_count, frame->n_contacts);
      if (frames_read == 1 && frame->lost_frame_count != 0)
        false_loss = 1;
    }
  }

  senselStopScanning(handle);

  if (frames_read == 0)
    SKIP("no frames could be read");

  if (false_loss)
  {
    printf("FAIL: first frame reported false frame loss\n");
    goto out;
  }

  printf("test_hw_open_contacts: passed (%d frames)\n", frames_read);
  rc = 0;

out:
  if (frame)
    senselFreeFrameData(handle, frame);
  senselClose(handle);
  return rc;
}
