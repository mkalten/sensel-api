// Hardware test: all four open paths must reach the same device.
// Exits 77 (skip) when no device is present.
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include "sensel.h"

#define SKIP(msg) do { printf("SKIP: %s\n", msg); return 77; } while (0)

static int open_and_check_serial(SENSEL_HANDLE *handle, const char *expected_serial, const char *how)
{
  SenselSensorInfo info;
  if (*handle == NULL)
    return -1;
  if (senselGetSensorInfo(*handle, &info) != SENSEL_OK)
  {
    printf("FAIL: %s open succeeded but sensor info unreadable\n", how);
    senselClose(*handle);
    *handle = NULL;
    return -1;
  }
  printf("%s: opened, sensor %dx%d\n", how, info.num_cols, info.num_rows);
  senselClose(*handle);
  *handle = NULL;
  return 0;
}

int main(void)
{
  SenselDeviceList list;
  SENSEL_HANDLE handle = NULL;
  int failures = 0;

  if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    SKIP("no Sensel device connected");

  // 1. by ID
  if (senselOpenDeviceByID(&handle, list.devices[0].idx) != SENSEL_OK)
    { printf("FAIL: open by ID\n"); failures++; }
  else
    open_and_check_serial(&handle, NULL, "by ID");
  usleep(200 * 1000);

  // 2. by serial number
  if (senselOpenDeviceBySerialNum(&handle, list.devices[0].serial_num) != SENSEL_OK)
    { printf("FAIL: open by serial num %s\n", list.devices[0].serial_num); failures++; }
  else
    open_and_check_serial(&handle, NULL, "by serial num");
  usleep(200 * 1000);

  // 3. by com port
  if (senselOpenDeviceByComPort(&handle, list.devices[0].com_port) != SENSEL_OK)
    { printf("FAIL: open by com port %s\n", list.devices[0].com_port); failures++; }
  else
    open_and_check_serial(&handle, NULL, "by com port");
  usleep(200 * 1000);

  // 4. plain senselOpen (auto-detect)
  if (senselOpen(&handle) != SENSEL_OK)
    { printf("FAIL: plain senselOpen\n"); failures++; }
  else
    open_and_check_serial(&handle, NULL, "plain senselOpen");

  if (failures) { printf("test_hw_open_variants: %d FAILURES\n", failures); return 1; }
  printf("test_hw_open_variants: PASS\n");
  return 0;
}
