// Wedged-streaming-device recovery regression test.
//
// Runs wedge_util (which leaves the device streaming) as a child process,
// then verifies that scanning re-discovers the device and it can be opened
// and used normally. Repeat statistics expose flaky recovery.
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include "sensel.h"

#ifndef WEDGE_UTIL_PATH
#define WEDGE_UTIL_PATH "./wedge_util"
#endif

int main(void)
{
  SenselDeviceList list;
  if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    { printf("SKIP: no Sensel device connected\n"); return 77; }

  int pass = 0, fail = 0;
  for (int cycle = 0; cycle < 3; cycle++)
  {
    int rc = system(WEDGE_UTIL_PATH " > /dev/null 2>&1");
    if (rc != 0) { printf("wedge_util failed rc=%d\n", rc); return 1; }
    usleep(200 * 1000); // stream settles in

    SenselDeviceList l2;
    if (senselGetDeviceList(&l2) != SENSEL_OK || l2.num_devices == 0)
      { printf("cycle %d: scan found no device after wedge\n", cycle); fail++; continue; }

    SENSEL_HANDLE handle;
    if (senselOpenDeviceByID(&handle, l2.devices[0].idx) != SENSEL_OK)
      { printf("cycle %d: open failed after wedge\n", cycle); fail++; continue; }

    SenselScanDetail detail = 0;
    if (senselGetScanDetail(handle, &detail) == SENSEL_OK)
      pass++;
    else
      { printf("cycle %d: register read failed after recovery\n", cycle); fail++; }
    senselClose(handle);
    usleep(100 * 1000);
  }

  printf("wedged recovery: %d/%d cycles passed\n", pass, pass + fail);
  return fail ? 1 : 0;
}
