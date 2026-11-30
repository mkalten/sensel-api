/******************************************************************************************
* MIT License
*
* Copyright (c) 2013-2017 Sensel, Inc.
* Copyright (c) 2026 The Sensel community
*
* Permission is hereby granted, free of charge, to any person obtaining a copy
* of this software and associated documentation files (the "Software"), to deal
* in the Software without restriction, including without limitation the rights
* to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
* copies of the Software, and to permit persons to whom the Software is
* furnished to do so, subject to the following conditions:
*
* The above copyright notice and this permission notice shall be included in all
* copies or substantial portions of the Software.
*
* THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
* IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
* FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
* AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
* LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
* OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
* SOFTWARE.
******************************************************************************************/

/* sensel-disable-serial-block
 *
 * Recreation of Sensel's standalone SenselDisableSerialBlock tool (2021),
 * which shipped only as prebuilt binaries. Disabling serial-block mode
 * (register 0xD4) permits using the serial API and the Morph's USB-MIDI
 * output at the same time.
 *
 * Unlike the original — which wrote blindly and asked the user to wait —
 * this tool verifies every write by readback. The setting persists on the
 * device. After changing it, wait about 3 seconds before opening the
 * device again.
 *
 * Usage:
 *   sensel-disable-serial-block            disable serial-block (default)
 *   sensel-disable-serial-block --enable   re-enable serial-block (factory state)
 *   sensel-disable-serial-block --status   report current state without changing it
 */

#include <stdio.h>
#include <string.h>
#include "sensel.h"
#include "sensel_device.h"

int main(int argc, char **argv)
{
	SENSEL_HANDLE handle = NULL;
	SenselDeviceList list;
	SenselFirmwareInfo fw_info;
	SenselSensorInfo sensor_info;
	unsigned char current = 0, readback = 0;
	int target = 0;         /* default: disable serial-block */
	int status_only = 0;

	if (argc > 1)
	{
		if (strcmp(argv[1], "--enable") == 0)
			target = 1;
		else if (strcmp(argv[1], "--status") == 0)
			status_only = 1;
		else
		{
			fprintf(stderr, "Usage: %s [--enable | --status]\n", argv[0]);
			return 2;
		}
	}

	senselGetDeviceList(&list);
	if (list.num_devices == 0)
	{
		fprintf(stdout, "No device found\n");
		return 1;
	}

	if (senselOpenDeviceByID(&handle, list.devices[0].idx) != SENSEL_OK)
	{
		fprintf(stderr, "Failed to open device\n");
		return 1;
	}

	senselGetFirmwareInfo(handle, &fw_info);
	senselGetSensorInfo(handle, &sensor_info);

	fprintf(stdout, "\nSensel Device: %s\n", list.devices[0].serial_num);
	fprintf(stdout, "Firmware Version: %d.%d.%d\n", fw_info.fw_version_major, fw_info.fw_version_minor, fw_info.fw_version_build);
	fprintf(stdout, "Width: %fmm\n", sensor_info.width);
	fprintf(stdout, "Height: %fmm\n", sensor_info.height);
	fprintf(stdout, "Cols: %d\n", sensor_info.num_cols);
	fprintf(stdout, "Rows: %d\n", sensor_info.num_rows);

	if (senselGetSerialBlockEnabled(handle, &current) != SENSEL_OK)
	{
		fprintf(stderr, "Failed to read serial-block state\n");
		senselClose(handle);
		return 1;
	}
	fprintf(stdout, "Serial Block: %s\n", current ? "enabled" : "disabled");

	if (status_only)
	{
		senselClose(handle);
		return 0;
	}

	if (current == target)
	{
		fprintf(stdout, "Serial block already %s, nothing to do\n", target ? "enabled" : "disabled");
		senselClose(handle);
		return 0;
	}

	fprintf(stdout, "%s serial block...\n", target ? "Enabling" : "Disabling");
	if (senselSetSerialBlockEnabled(handle, target) != SENSEL_OK)
	{
		fprintf(stderr, "Failed to write serial-block register\n");
		senselClose(handle);
		return 1;
	}

	if (senselGetSerialBlockEnabled(handle, &readback) != SENSEL_OK || readback != target)
	{
		fprintf(stderr, "Write verification failed\n");
		senselClose(handle);
		return 1;
	}

	fprintf(stdout, "Serial block %s (verified).\n", target ? "enabled" : "disabled");
	fprintf(stdout, "Wait about 3 seconds before opening the device again.\n");

	senselClose(handle);
	return 0;
}
