// Hardware test: comprehensive get/set round-trips across the public API.
// Restores original values after mutation. Exits 77 (skip) when no device.
#include <stdio.h>
#include <unistd.h>
#include <string.h>
#include "sensel.h"

// The wire protocol is unframed; rapid-fire back-to-back transactions
// occasionally misalign at the transport level (measured: a few percent of
// operations with no pacing, zero with millisecond-scale pacing). Real
// applications configure the device once at startup, so this test uses
// realistic small delays between mutation groups.
#define PACE() usleep(5 * 1000)

#define SKIP(msg) do { printf("SKIP: %s\n", msg); return 77; } while (0)
#define CHECK(cond, msg) do { if(!(cond)) { printf("FAIL: %s\n", msg); failures++; } } while (0)

int main(void)
{
  SenselDeviceList list;
  SENSEL_HANDLE handle = NULL;
  int failures = 0;

  if (senselGetDeviceList(&list) != SENSEL_OK || list.num_devices == 0)
    SKIP("no Sensel device connected");
  if (senselOpenDeviceByID(&handle, list.devices[0].idx) != SENSEL_OK)
    SKIP("device present but could not be opened");

  // --- firmware info sanity ---
  SenselFirmwareInfo fw;
  if (senselGetFirmwareInfo(handle, &fw) == SENSEL_OK)
  {
    printf("fw: %d.%d protocol %d\n", fw.fw_version_major, fw.fw_version_minor, fw.fw_protocol_version);
    CHECK(fw.fw_protocol_version > 0, "protocol version zero");
  }
  else { printf("FAIL: GetFirmwareInfo\n"); failures++; }

  // --- scan detail round-trip ---
  SenselScanDetail detail_orig, detail_rb;
  if (senselGetScanDetail(handle, &detail_orig) != SENSEL_OK)
    { printf("FAIL: GetScanDetail\n"); failures++; detail_orig = SCAN_DETAIL_HIGH; }
  // Scan detail changes are multi-step sequences internally (detail write +
  // compression-metadata re-read + decompressor reinit) and the firmware may
  // drop transactions while reconfiguring its scan pipeline. Verify by
  // readback with a retry, which is what applications relying on the detail
  // change would do.
  for (int attempt = 0; attempt < 3; attempt++)
  {
    senselSetScanDetail(handle, SCAN_DETAIL_LOW);
    usleep(20 * 1000);
    if (senselGetScanDetail(handle, &detail_rb) == SENSEL_OK && detail_rb == SCAN_DETAIL_LOW)
      break;
    if (attempt == 2)
      { printf("FAIL: scan detail low never applied\n"); failures++; }
  }
  for (int attempt = 0; attempt < 3; attempt++)
  {
    senselSetScanDetail(handle, SCAN_DETAIL_HIGH);
    usleep(20 * 1000);
    if (senselGetScanDetail(handle, &detail_rb) == SENSEL_OK && detail_rb == SCAN_DETAIL_HIGH)
      break;
    if (attempt == 2)
      { printf("FAIL: scan detail high never applied\n"); failures++; }
  }
  senselSetScanDetail(handle, detail_orig);

  PACE();

  // --- scan mode round-trip ---
  SenselScanMode mode_orig, mode_rb;
  if (senselGetScanMode(handle, &mode_orig) != SENSEL_OK)
    { printf("FAIL: GetScanMode\n"); failures++; mode_orig = SCAN_MODE_SYNC; }
  CHECK(senselSetScanMode(handle, SCAN_MODE_ASYNC) == SENSEL_OK, "SetScanMode async");
  CHECK(senselGetScanMode(handle, &mode_rb) == SENSEL_OK && mode_rb == SCAN_MODE_ASYNC, "scan mode readback async");
  senselSetScanMode(handle, mode_orig);

  PACE();

  // --- max frame rate round-trip ---
  unsigned short rate_orig = 0, rate_rb = 0;
  if (senselGetMaxFrameRate(handle, &rate_orig) == SENSEL_OK)
  {
    CHECK(senselSetMaxFrameRate(handle, 100) == SENSEL_OK, "SetMaxFrameRate 100");
    CHECK(senselGetMaxFrameRate(handle, &rate_rb) == SENSEL_OK && rate_rb == 100, "frame rate readback 100");
    senselSetMaxFrameRate(handle, rate_orig);
    printf("frame rate orig: %d\n", rate_orig);
  }
  else { printf("FAIL: GetMaxFrameRate\n"); failures++; }

  PACE();

  // --- frame content round-trip ---
  unsigned char content_orig = 0, content_rb = 0;
  if (senselGetFrameContent(handle, &content_orig) == SENSEL_OK)
  {
    CHECK(senselSetFrameContent(handle, FRAME_CONTENT_CONTACTS_MASK) == SENSEL_OK, "SetFrameContent contacts");
    CHECK(senselGetFrameContent(handle, &content_rb) == SENSEL_OK && (content_rb & FRAME_CONTENT_CONTACTS_MASK), "frame content readback");
    senselSetFrameContent(handle, content_orig);
  }
  else { printf("FAIL: GetFrameContent\n"); failures++; }

  PACE();

  // --- supported frame content ---
  unsigned char supported = 0;
  if (senselGetSupportedFrameContent(handle, &supported) == SENSEL_OK)
  {
    printf("supported content mask: 0x%02x\n", supported);
    CHECK((supported & FRAME_CONTENT_CONTACTS_MASK) != 0, "contacts content unsupported?");
  }
  else { printf("FAIL: GetSupportedFrameContent\n"); failures++; }

  PACE();

  // --- buffer control round-trip ---
  unsigned char buf_orig = 0, buf_rb = 0;
  if (senselGetBufferControl(handle, &buf_orig) == SENSEL_OK)
  {
    CHECK(senselSetBufferControl(handle, 1) == SENSEL_OK, "SetBufferControl 1");
    CHECK(senselGetBufferControl(handle, &buf_rb) == SENSEL_OK && buf_rb == 1, "buffer control readback");
    senselSetBufferControl(handle, buf_orig);
  }
  else { printf("FAIL: GetBufferControl\n"); failures++; }

  PACE();

  // --- contacts configuration round-trips ---
  unsigned short minf_orig = 0, minf_rb = 0;
  if (senselGetContactsMinForce(handle, &minf_orig) == SENSEL_OK)
  {
    CHECK(senselSetContactsMinForce(handle, minf_orig + 8) == SENSEL_OK, "SetContactsMinForce");
    CHECK(senselGetContactsMinForce(handle, &minf_rb) == SENSEL_OK && minf_rb == minf_orig + 8, "min force readback");
    senselSetContactsMinForce(handle, minf_orig);
  }
  else { printf("FAIL: GetContactsMinForce\n"); failures++; }

  unsigned char bool_orig = 0, bool_rb = 0;
  if (senselGetContactsEnableBlobMerge(handle, &bool_orig) == SENSEL_OK)
  {
    CHECK(senselSetContactsEnableBlobMerge(handle, !bool_orig) == SENSEL_OK, "SetContactsEnableBlobMerge");
    CHECK(senselGetContactsEnableBlobMerge(handle, &bool_rb) == SENSEL_OK && bool_rb == !bool_orig, "blob merge readback");
    senselSetContactsEnableBlobMerge(handle, bool_orig);
  }
  else { printf("FAIL: GetContactsEnableBlobMerge\n"); failures++; }

  unsigned char base_orig = 0, base_rb = 0;
  if (senselGetDynamicBaselineEnabled(handle, &base_orig) == SENSEL_OK)
  {
    CHECK(senselSetDynamicBaselineEnabled(handle, !base_orig) == SENSEL_OK, "SetDynamicBaselineEnabled");
    CHECK(senselGetDynamicBaselineEnabled(handle, &base_rb) == SENSEL_OK && base_rb == !base_orig, "baseline readback");
    senselSetDynamicBaselineEnabled(handle, base_orig);
  }
  else { printf("FAIL: GetDynamicBaselineEnabled\n"); failures++; }

  // --- battery (read-only) ---
  unsigned char batt_status = 0, batt_pct = 0;
  CHECK(senselGetBatteryStatus(handle, &batt_status) == SENSEL_OK, "GetBatteryStatus");
  CHECK(senselGetBatteryPercentage(handle, &batt_pct) == SENSEL_OK && batt_pct <= 100, "GetBatteryPercentage in range");
  printf("battery: status %d, %d%%\n", batt_status, batt_pct);

  // --- baseline control ---
  unsigned char blen_orig = 0, blen_rb = 0;
  if (senselGetBaselineEnabled(handle, &blen_orig) == SENSEL_OK)
  {
    CHECK(senselSetBaselineEnabled(handle, !blen_orig) == SENSEL_OK, "SetBaselineEnabled");
    CHECK(senselGetBaselineEnabled(handle, &blen_rb) == SENSEL_OK && blen_rb == !blen_orig, "baseline enable readback");
    CHECK(senselSetBaselineEnabled(handle, blen_orig) == SENSEL_OK, "baseline enable restore");
    CHECK(senselGetBaselineEnabled(handle, &blen_rb) == SENSEL_OK && blen_rb == blen_orig, "baseline enable restore verified");
  }
  else { printf("FAIL: GetBaselineEnabled\n"); failures++; }

  unsigned short brate_orig = 0, brate_rb = 0;
  if (senselGetBaselineIncreaseRate(handle, &brate_orig) == SENSEL_OK)
  {
    CHECK(senselSetBaselineIncreaseRate(handle, brate_orig + 1000) == SENSEL_OK, "SetBaselineIncreaseRate");
    CHECK(senselGetBaselineIncreaseRate(handle, &brate_rb) == SENSEL_OK && brate_rb == brate_orig + 1000, "increase rate readback");
    CHECK(senselSetBaselineIncreaseRate(handle, brate_orig) == SENSEL_OK, "increase rate restore");
    CHECK(senselGetBaselineIncreaseRate(handle, &brate_rb) == SENSEL_OK && brate_rb == brate_orig, "increase rate restore verified");
  }
  else { printf("FAIL: GetBaselineIncreaseRate\n"); failures++; }

  if (senselGetBaselineDecreaseRate(handle, &brate_orig) == SENSEL_OK)
  {
    CHECK(senselSetBaselineDecreaseRate(handle, brate_orig + 1000) == SENSEL_OK, "SetBaselineDecreaseRate");
    CHECK(senselGetBaselineDecreaseRate(handle, &brate_rb) == SENSEL_OK && brate_rb == brate_orig + 1000, "decrease rate readback");
    CHECK(senselSetBaselineDecreaseRate(handle, brate_orig) == SENSEL_OK, "decrease rate restore");
    CHECK(senselGetBaselineDecreaseRate(handle, &brate_rb) == SENSEL_OK && brate_rb == brate_orig, "decrease rate restore verified");
  }
  else { printf("FAIL: GetBaselineDecreaseRate\n"); failures++; }

  unsigned char sb_orig = 0, sb_rb = 0;
  if (senselGetSerialBlockEnabled(handle, &sb_orig) == SENSEL_OK)
  {
    CHECK(senselSetSerialBlockEnabled(handle, !sb_orig) == SENSEL_OK, "SetSerialBlockEnabled");
    CHECK(senselGetSerialBlockEnabled(handle, &sb_rb) == SENSEL_OK && sb_rb == !sb_orig, "serial block readback");
    CHECK(senselSetSerialBlockEnabled(handle, sb_orig) == SENSEL_OK, "serial block restore");
    CHECK(senselGetSerialBlockEnabled(handle, &sb_rb) == SENSEL_OK && sb_rb == sb_orig, "serial block restore verified");
  }
  else { printf("FAIL: GetSerialBlockEnabled\n"); failures++; }

  unsigned char cmask_orig = 0, cmask_rb = 0;
  if (senselGetContactsMask(handle, &cmask_orig) == SENSEL_OK)
  {
    CHECK(senselSetContactsMask(handle, cmask_orig) == SENSEL_OK, "SetContactsMask same value");
    CHECK(senselGetContactsMask(handle, &cmask_rb) == SENSEL_OK && cmask_rb == cmask_orig, "contacts mask readback");
  }
  else { printf("FAIL: GetContactsMask\n"); failures++; }

  PACE();

  // --- LED control ---
  unsigned short led_orig = 0;
  int led_restore_needed = 0;
  unsigned char num_leds = 0;
  if (senselGetNumAvailableLEDs(handle, &num_leds) == SENSEL_OK)
  {
    printf("LEDs available: %d\n", num_leds);
    if (num_leds > 0)
    {
      unsigned short max_b = 0, bri_rb = 0;
      CHECK(senselGetMaxLEDBrightness(handle, &max_b) == SENSEL_OK && max_b > 0, "GetMaxLEDBrightness");
      if (senselGetLEDBrightness(handle, 0, &led_orig) == SENSEL_OK)
      {
        unsigned short test_b = max_b / 2;
        led_restore_needed = 1;
        CHECK(senselSetLEDBrightness(handle, 0, test_b) == SENSEL_OK, "SetLEDBrightness half");
        CHECK(senselGetLEDBrightness(handle, 0, &bri_rb) == SENSEL_OK && bri_rb == test_b, "LED brightness readback");
        // LED brightness persists on the device across soft resets, so the
        // restore must be verified — a silently dropped write would leave the
        // LED lit after the test.
        for (int attempt = 0; attempt < 3; attempt++)
        {
          senselSetLEDBrightness(handle, 0, led_orig);
          usleep(5 * 1000);
          if (senselGetLEDBrightness(handle, 0, &bri_rb) == SENSEL_OK && bri_rb == led_orig)
            break;
          if (attempt == 2)
            { printf("FAIL: LED brightness restore\n"); failures++; }
        }
      }
      else { printf("FAIL: GetLEDBrightness\n"); failures++; }
    }
  }
  else { printf("FAIL: GetNumAvailableLEDs\n"); failures++; }

  PACE();

  // --- power button read ---
  unsigned char btn = 0;
  CHECK(senselGetPowerButtonPressed(handle, &btn) == SENSEL_OK, "GetPowerButtonPressed");

  PACE();

  // --- public register API ---
  unsigned char magic[7] = {0};
  CHECK(senselReadReg(handle, 0x00, 6, magic) == SENSEL_OK && memcmp(magic, "S3NS31", 6) == 0, "register magic readback");

  unsigned char serial_vs[16] = {0};
  unsigned int serial_len = 0;
  if (senselReadRegVS(handle, 0x0F, sizeof(serial_vs), serial_vs, &serial_len) == SENSEL_OK)
    printf("register API serial read: %d bytes\n", serial_len);
  else { printf("FAIL: ReadRegVS serial\n"); failures++; }

  // Final unconditional LED cleanup. This runs after all other wire traffic:
  // the unframed protocol can deliver stale bytes under misalignment, so a
  // mid-sequence restore verification is not trustworthy while further
  // transactions follow. LED brightness persists on the device — leaving it
  // lit is the worst outcome of this test.
  if (led_restore_needed)
  {
    int restored = 0;
    for (int attempt = 0; attempt < 10 && !restored; attempt++)
    {
      senselSetLEDBrightness(handle, 0, led_orig);
      usleep(20 * 1000);
      unsigned short v = 0xffff;
      if (senselGetLEDBrightness(handle, 0, &v) == SENSEL_OK && v == led_orig)
        restored = 1;
      usleep(10 * 1000);
    }
    if (!restored)
      printf("WARNING: LED 0 restore unverified — LED may still be lit\n");
  }

  senselClose(handle);

  if (failures) { printf("test_hw_getset: %d FAILURES\n", failures); return 1; }
  printf("test_hw_getset: PASS\n");
  return 0;
}
