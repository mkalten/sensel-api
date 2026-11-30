// Hardware test: device scan. Exits 77 (skip) when no Sensel device is present.
#include <stdio.h>
#include <string.h>
#include "sensel.h"

int main(void)
{
  SenselDeviceList list;
  int i;

  if (senselGetDeviceList(&list) != SENSEL_OK)
  {
    printf("SKIP: senselGetDeviceList failed (no usable device?)\n");
    return 77;
  }

  if (list.num_devices == 0)
  {
    printf("SKIP: no Sensel device connected\n");
    return 77;
  }

  printf("found %d device(s):\n", list.num_devices);
  for (i = 0; i < list.num_devices; i++)
    printf("  [%d] %s serial %s\n", list.devices[i].idx,
           list.devices[i].com_port, list.devices[i].serial_num);

  // Duplicate listing check: every com_port must be unique.
  for (i = 0; i < list.num_devices; i++)
  {
    int j;
    for (j = i + 1; j < list.num_devices; j++)
    {
      if (strcmp((char*)list.devices[i].com_port, (char*)list.devices[j].com_port) == 0)
      {
        printf("FAIL: duplicate com_port %s\n", list.devices[i].com_port);
        return 1;
      }
    }
  }

  printf("test_hw_scan: passed\n");
  return 0;
}
