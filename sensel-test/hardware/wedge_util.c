// Deliberately wedges the device: opens it, starts scanning, exits WITHOUT
// stopping or closing — recreating what a crashed streaming client leaves
// behind. Used by test_hw_wedged_recovery.
#include <stdio.h>
#include "sensel.h"
int main(void)
{
  SenselDeviceList list;
  if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    return 77;
  SENSEL_HANDLE handle;
  if (senselOpenDeviceByID(&handle, list.devices[0].idx) != SENSEL_OK)
    { printf("wedge_util: open failed\n"); return 1; }
  senselSetFrameContent(handle, FRAME_CONTENT_CONTACTS_MASK);
  if (senselStartScanning(handle) != SENSEL_OK)
    { printf("wedge_util: start scanning failed\n"); return 1; }
  // Pump a few frames so the stream is genuinely flowing, then exit with
  // the device still streaming — no stop, no close.
  for (int i = 0; i < 20; i++) senselReadSensor(handle);
  printf("wedge_util: device left streaming\n");
  return 0;
}
