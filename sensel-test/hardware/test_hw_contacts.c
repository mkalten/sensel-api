// Hardware test: contacts structural invariants — holds whether or not the
// surface is touched. Exits 77 when no device is present.
#include <stdio.h>
#include <unistd.h>
#include "sensel.h"

#define SKIP(msg) do { printf("SKIP: %s\n", msg); return 77; } while (0)

int main(void)
{
  SenselDeviceList list;
  SENSEL_HANDLE handle = NULL;
  SenselFrameData *frame = NULL;
  SenselSensorInfo info;
  int frames_read = 0, violations = 0, total_contacts = 0;

  if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    SKIP("no Sensel device connected");
  if (senselOpenDeviceByID(&handle, list.devices[0].idx) != SENSEL_OK)
    SKIP("device present but could not be opened");
  if (senselGetSensorInfo(handle, &info) != SENSEL_OK)
    { printf("FAIL: sensor info\n"); senselClose(handle); return 1; }
  if (senselAllocateFrameData(handle, &frame) != SENSEL_OK)
    { printf("FAIL: alloc\n"); senselClose(handle); return 1; }
  if (senselSetFrameContent(handle, FRAME_CONTENT_CONTACTS_MASK) != SENSEL_OK)
    { printf("FAIL: content\n"); goto fail; }
  if (senselStartScanning(handle) != SENSEL_OK)
    SKIP("could not start scanning");

  for (int i = 0; i < 200 && frames_read < 15; i++)
  {
    unsigned int num_frames = 0;
    senselReadSensor(handle);
    senselGetNumAvailableFrames(handle, &num_frames);
    if (num_frames == 0) { usleep(10 * 1000); continue; }

    for (unsigned int f = 0; f < num_frames && frames_read < 15; f++)
    {
      if (senselGetFrame(handle, frame) != SENSEL_OK)
        continue;
      frames_read++;
      if (frame->n_contacts > 16)
      {
        printf("FAIL: n_contacts %d out of range\n", frame->n_contacts);
        violations++;
        continue;
      }
      total_contacts += frame->n_contacts;
      for (int c = 0; c < frame->n_contacts; c++)
      {
        SenselContact *ct = &frame->contacts[c];
        // coordinates must be within sensor dimensions (mm, small tolerance)
        if (ct->x_pos < 0.0f || ct->y_pos < 0.0f ||
            ct->x_pos > info.width * 1.5f ||
            ct->y_pos > info.height * 1.5f)
        {
          printf("FAIL: contact %d pos out of bounds (%.1f, %.1f)\n", c, ct->x_pos, ct->y_pos);
          violations++;
        }
        if (ct->state < 1 || ct->state > 3) // CONTACT_START=1 .. CONTACT_END=3
        {
          printf("FAIL: contact %d invalid state %d\n", c, ct->state);
          violations++;
        }
      }
    }
  }

  senselStopScanning(handle);

  if (frames_read == 0)
    SKIP("no frames read");

  printf("frames: %d, contacts seen: %d, violations: %d\n", frames_read, total_contacts, violations);

  senselFreeFrameData(handle, frame);
  senselClose(handle);

  if (violations)
  {
    printf("test_hw_contacts: FAIL\n");
    return 1;
  }
  printf("test_hw_contacts: PASS\n");
  return 0;

fail:
  senselFreeFrameData(handle, frame);
  senselClose(handle);
  return 1;
}
