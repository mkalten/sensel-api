// Offline test: API misuse and error paths. None of these may crash; all
// must fail gracefully. No device needed.
#include <stdio.h>
#include <string.h>
#include "sensel.h"

#define CHECK(cond, msg) do { if(!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

int main(void)
{
  int failures = 0;
  SENSEL_HANDLE handle = NULL;
  SenselFrameData *frame = NULL;
  unsigned char u8 = 0;
  unsigned short u16 = 0;

  // Operations on NULL / never-opened handles must not crash.
  senselClose(NULL);
  senselFreeFrameData(NULL, NULL);
  CHECK(senselStartScanning(NULL) != SENSEL_OK, "StartScanning(NULL) should fail");
  CHECK(senselStopScanning(NULL) != SENSEL_OK, "StopScanning(NULL) should fail");
  CHECK(senselReadSensor(NULL) != SENSEL_OK, "ReadSensor(NULL) should fail");
  CHECK(senselGetFrame(NULL, frame) != SENSEL_OK, "GetFrame(NULL) should fail");
  CHECK(senselAllocateFrameData(NULL, &frame) != SENSEL_OK, "AllocateFrameData(NULL) should fail");
  CHECK(senselSetFrameContent(NULL, 1) != SENSEL_OK, "SetFrameContent(NULL) should fail");
  CHECK(senselGetSensorInfo(NULL, NULL) != SENSEL_OK, "GetSensorInfo(NULL) should fail");
  CHECK(senselSetScanDetail(NULL, SCAN_DETAIL_HIGH) != SENSEL_OK, "SetScanDetail(NULL) should fail");
  CHECK(senselGetScanMode(NULL, NULL) != SENSEL_OK, "GetScanMode(NULL) should fail");
  CHECK(senselSetMaxFrameRate(NULL, 100) != SENSEL_OK, "SetMaxFrameRate(NULL) should fail");
  CHECK(senselGetNumAvailableFrames(NULL, NULL) != SENSEL_OK, "GetNumAvailableFrames(NULL) should fail");
  CHECK(senselSetLEDBrightness(NULL, 0, 100) != SENSEL_OK, "SetLEDBrightness(NULL) should fail");
  CHECK(senselGetNumAvailableLEDs(NULL, &u8) != SENSEL_OK, "GetNumAvailableLEDs(NULL) should fail");
  CHECK(senselGetMaxLEDBrightness(NULL, &u16) != SENSEL_OK, "GetMaxLEDBrightness(NULL) should fail");
  CHECK(senselReadReg(NULL, 0, 1, &u8) != SENSEL_OK, "ReadReg(NULL) should fail");
  CHECK(senselWriteReg(NULL, 0, 1, &u8) != SENSEL_OK, "WriteReg(NULL) should fail");
  CHECK(senselSoftReset(NULL) != SENSEL_OK, "SoftReset(NULL) should fail");
  CHECK(senselSetBufferControl(NULL, 1) != SENSEL_OK, "SetBufferControl(NULL) should fail");
  CHECK(senselSetContactsMask(NULL, 0) != SENSEL_OK, "SetContactsMask(NULL) should fail");
  CHECK(senselSetDynamicBaselineEnabled(NULL, 1) != SENSEL_OK, "SetDynamicBaseline(NULL) should fail");
  CHECK(senselSetContactsEnableBlobMerge(NULL, 1) != SENSEL_OK, "SetBlobMerge(NULL) should fail");
  CHECK(senselGetPowerButtonPressed(NULL, &u8) != SENSEL_OK, "GetPowerButton(NULL) should fail");
  CHECK(senselGetBatteryStatus(NULL, &u8) != SENSEL_OK, "GetBatteryStatus(NULL) should fail");
  CHECK(senselGetBatteryPercentage(NULL, &u8) != SENSEL_OK, "GetBatteryPercentage(NULL) should fail");
  CHECK(senselSetBaselineEnabled(NULL, 1) != SENSEL_OK, "SetBaselineEnabled(NULL) should fail");
  CHECK(senselGetBaselineEnabled(NULL, &u8) != SENSEL_OK, "GetBaselineEnabled(NULL) should fail");
  CHECK(senselSetBaselineIncreaseRate(NULL, 5000) != SENSEL_OK, "SetBaselineIncreaseRate(NULL) should fail");
  CHECK(senselGetBaselineIncreaseRate(NULL, &u16) != SENSEL_OK, "GetBaselineIncreaseRate(NULL) should fail");
  CHECK(senselSetBaselineDecreaseRate(NULL, 5000) != SENSEL_OK, "SetBaselineDecreaseRate(NULL) should fail");
  CHECK(senselGetBaselineDecreaseRate(NULL, &u16) != SENSEL_OK, "GetBaselineDecreaseRate(NULL) should fail");
  CHECK(senselSetSerialBlockEnabled(NULL, 1) != SENSEL_OK, "SetSerialBlockEnabled(NULL) should fail");
  CHECK(senselGetSerialBlockEnabled(NULL, &u8) != SENSEL_OK, "GetSerialBlockEnabled(NULL) should fail");

  // Open-by-X without a prior scan must fail, not crash.
  CHECK(senselOpenDeviceByID(&handle, 0) != SENSEL_OK, "OpenDeviceByID before scan should fail");
  CHECK(handle == NULL, "handle should stay NULL on failed open");
  CHECK(senselOpenDeviceBySerialNum(&handle, (unsigned char*)"nonexistent") != SENSEL_OK, "OpenDeviceBySerialNum before scan should fail");
  CHECK(senselOpenDeviceByComPort(&handle, (unsigned char*)"/dev/nonexistent") != SENSEL_OK, "OpenDeviceByComPort nonexistent should fail");

  // Scan repeat stability: two scans must produce consistent results.
  SenselDeviceList list1, list2;
  memset(&list1, 0xAA, sizeof(list1));
  memset(&list2, 0x55, sizeof(list2));
  senselGetDeviceList(&list1);
  senselGetDeviceList(&list2);
  CHECK(list1.num_devices == list2.num_devices, "repeat scan count unstable");
  if (list1.num_devices > 0 && list2.num_devices > 0)
    CHECK(strcmp((char*)list1.devices[0].serial_num, (char*)list2.devices[0].serial_num) == 0,
          "repeat scan serial unstable");

  if (failures) { printf("test_api_misuse: %d FAILURES\n", failures); return 1; }
  printf("test_api_misuse: PASS\n");
  return 0;
}
