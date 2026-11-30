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

/* sensel-probe — hardware diagnostic helper for firmware-analysis crumbs.
 *
 * Subcommands (all safe: register reads plus documented u8 hook writes;
 * nothing persists, no flash/reset registers are touched):
 *
 *   sensel-probe info                     device census (serial, fw, sig, battery)
 *   sensel-probe sig [--once] [--changes] [--interval MS] [--duration S]
 *                                         poll reg 0xf2 overlay signature
 *   sensel-probe speaker [--duration MS] [--interval MS]
 *                                         write reg 0xf4 SPEAKER_TEST hook
 *   sensel-probe haptics [--duration MS] [--interval MS]
 *                                         write reg 0x66 SPEAKER_TRIGGER hook
 *                                         (PB6 click pulse; 0x68 is only a
 *                                         timestamp latch and makes no sound)
 *   sensel-probe rd <reg> [size]         raw register read, hex dump
 *                                         (e.g. `rd c9 1` for RDP state)
 *
 * Crumb tests this supports:
 *   - overlay-ID medium (hall vs contact straps): run `sig` per overlay,
 *     then run `sig` continuously while moving a magnet around the surface.
 *     Hall bits respond to the magnet; contact straps do not.
 *   - piezo presence on PB6: run `speaker`/`haptics` and listen; the PB6
 *     pulse generator also fires autonomously on ordinary touches.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "sensel.h"
#include "sensel_device.h"

static int opt_int(const char *s, int dflt)
{
	return s ? atoi(s) : dflt;
}

static int opt_find(int argc, char **argv, const char *name)
{
	int i;
	for (i = 1; i + 1 < argc; i++)
		if (strcmp(argv[i], name) == 0)
			return i + 1;
	return -1;
}

static int opt_flag(int argc, char **argv, const char *name)
{
	int i;
	for (i = 1; i < argc; i++)
		if (strcmp(argv[i], name) == 0)
			return 1;
	return 0;
}

static double now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return ts.tv_sec * 1000.0 + ts.tv_nsec / 1e6;
}

static void msleep(int ms)
{
	struct timespec ts;
	ts.tv_sec = ms / 1000;
	ts.tv_nsec = (long)(ms % 1000) * 1000000L;
	nanosleep(&ts, NULL);
}

static SENSEL_HANDLE open_first_device(void)
{
	SenselDeviceList list;
	SENSEL_HANDLE handle = NULL;

	senselGetDeviceList(&list);
	if (list.num_devices == 0)
	{
		fprintf(stderr, "No Sensel device found\n");
		return NULL;
	}
	if (senselOpenDeviceByID(&handle, list.devices[0].idx) != SENSEL_OK)
	{
		fprintf(stderr, "Failed to open device\n");
		return NULL;
	}
	return handle;
}

static int cmd_info(void)
{
	SENSEL_HANDLE handle;
	SenselDeviceList list;
	SenselFirmwareInfo fw_info;
	SenselSensorInfo sensor_info;
	unsigned char sig[2] = {0, 0};
	unsigned char batt = 0;
	int i;

	senselGetDeviceList(&list);
	if (list.num_devices == 0)
	{
		fprintf(stderr, "No Sensel device found\n");
		return 1;
	}
	for (i = 0; i < list.num_devices; i++)
		fprintf(stdout, "device[%d]: idx=%d serial=%s\n", i, list.devices[i].idx,
		        list.devices[i].serial_num);

	handle = open_first_device();
	if (!handle)
		return 1;

	senselGetFirmwareInfo(handle, &fw_info);
	senselGetSensorInfo(handle, &sensor_info);
	senselGetBatteryPercentage(handle, &batt);
	senselReadReg(handle, 0xf2, 2, sig);

	fprintf(stdout, "firmware:   %d.%d.%d\n", fw_info.fw_version_major,
	        fw_info.fw_version_minor, fw_info.fw_version_build);
	fprintf(stdout, "sensor:     %.1f x %.1f mm, %d x %d\n", sensor_info.width,
	        sensor_info.height, sensor_info.num_cols, sensor_info.num_rows);
	fprintf(stdout, "battery:    %d%%\n", batt);
	fprintf(stdout, "signature:  0x%02x%02x (0xf2 HALL_EFFECT_STATUS)\n", sig[1], sig[0]);

	senselClose(handle);
	return 0;
}

static void print_sig_bits(unsigned int v, char *out)
{
	/* v = GPIOA | GPIOB<<8; show B7..B0 . A7..A0 (17 chars + NUL) */
	int i;
	for (i = 15; i >= 8; i--)
		out[15 - i] = (v >> i) & 1 ? '1' : '0';
	out[8] = '.';
	for (i = 7; i >= 0; i--)
		out[16 - i] = (v >> i) & 1 ? '1' : '0';
	out[17] = '\0';
}

static int cmd_sig(int argc, char **argv)
{
	SENSEL_HANDLE handle;
	unsigned char sig[2];
	int once = opt_flag(argc, argv, "--once");
	int changes = opt_flag(argc, argv, "--changes");
	int i_interval = opt_find(argc, argv, "--interval");
	int i_duration = opt_find(argc, argv, "--duration");
	int interval = i_interval >= 0 ? opt_int(argv[i_interval], 50) : 50;
	int duration = i_duration >= 0 ? opt_int(argv[i_duration], 0) : 0;
	double t0, deadline;
	unsigned int n = 0;
	unsigned int prev = 0;
	int have_prev = 0;

	if (interval < 5)
		interval = 5;

	handle = open_first_device();
	if (!handle)
		return 1;

	t0 = now_ms();
	deadline = duration > 0 ? t0 + duration * 1000.0 : 0;

	for (;;)
	{
		double t = now_ms();
		if (senselReadReg(handle, 0xf2, 2, sig) == SENSEL_OK)
		{
			unsigned int v = sig[0] | ((unsigned int)sig[1] << 8);
			char bits[18];
			print_sig_bits(v, bits);
			if (!changes || !have_prev || v != prev)
			{
				fprintf(stdout, "%8.1f ms  0x%04x  %s", t - t0, v, bits);
				if (have_prev && v != prev)
				{
					unsigned int d = v ^ prev;
					int first = 1, i;
					fprintf(stdout, "   (");
					for (i = 0; i < 16; i++)
						if (d & (1u << i))
						{
							/* bit<8 = GPIOA bit i, bit>=8 = GPIOB bit i-8 */
							char name[3];
							name[0] = i < 8 ? 'A' : 'B';
							name[1] = '0' + (i < 8 ? i : i - 8);
							name[2] = '\0';
							fprintf(stdout, "%s%s%s", first ? "" : " ",
							        (v >> i) & 1 ? "+" : "-", name);
							first = 0;
						}
					fprintf(stdout, ")");
				}
				fprintf(stdout, "\n");
			}
			prev = v;
			have_prev = 1;
		}
		else
			fprintf(stdout, "%8.1f ms  read error\n", t - t0);
		fflush(stdout);
		n++;

		if (once)
			break;
		if (duration > 0 && now_ms() >= deadline)
			break;
		msleep(interval);
	}

	fprintf(stderr, "%u samples\n", n);
	senselClose(handle);
	return 0;
}

static int cmd_pulse(int argc, char **argv, unsigned char reg, const char *name)
{
	SENSEL_HANDLE handle;
	unsigned char val = 1, zero = 0;
	int i_duration = opt_find(argc, argv, "--duration");
	int i_interval = opt_find(argc, argv, "--interval");
	int i_value = opt_find(argc, argv, "--value");
	int off = opt_flag(argc, argv, "--off");
	int duration = i_duration >= 0 ? opt_int(argv[i_duration], 3000) : 3000;
	int interval = i_interval >= 0 ? opt_int(argv[i_interval], 200) : 200;
	int value = i_value >= 0 ? opt_int(argv[i_value], 1) : 1;
	double deadline;
	unsigned int n = 0;

	if (interval < 20)
		interval = 20;

	handle = open_first_device();
	if (!handle)
		return 1;

	if (off)
	{
		/* firmware helper 0x0804313c: value 0 takes the disable path.
		 * Only 0xf4 latches — on 0x66 a zero write is itself a click. */
		if (reg == 0xf4)
			senselWriteReg(handle, reg, 1, &zero);
		fprintf(stdout, "reg 0x%02x (%s) off%s\n", reg, name,
		        reg == 0xf4 ? "" : " (no latch — nothing to release)");
		senselClose(handle);
		return 0;
	}

	if (value < 0 || value > 255)
		value = 1;
	val = (unsigned char)value;

	fprintf(stdout, "pulsing reg 0x%02x (%s) value %d every %d ms for %d ms\n",
	        reg, name, value, interval, duration);
	fflush(stdout);

	if (reg == 0x66)
	{
		/* post-store hook gates on value==1 and calls 0x08043074 with a
		 * hardcoded pattern-2 (8x ~200 ms burst); other values are ignored.
		 * One write = one full burst, so don't loop. */
		val = 1;
		if (senselWriteReg(handle, reg, 1, &val) != SENSEL_OK)
		{
			fprintf(stderr, "write 0x%02x failed\n", reg);
			senselClose(handle);
			return 1;
		}
		fprintf(stdout, "wrote 1 to 0x66 — 8x burst playing (~1.6 s)\n");
		senselClose(handle);
		return 0;
	}

	deadline = now_ms() + duration;
	while (now_ms() < deadline)
	{
		if (senselWriteReg(handle, reg, 1, &val) != SENSEL_OK)
			fprintf(stderr, "write 0x%02x failed\n", reg);
		n++;
		msleep(interval);
	}

	/* 0xf4 latches its PWM until a zero write disarms it (helper 0x0804313c) */
	senselWriteReg(handle, reg, 1, &zero);
	fprintf(stdout, "%u writes done, released\n", n);
	senselClose(handle);
	return 0;
}

static int cmd_rd(int argc, char **argv)
{
	SENSEL_HANDLE handle;
	unsigned char buf[256];
	unsigned int reg, size = 1, i;

	if (argc < 3)
	{
		fprintf(stderr, "usage: %s rd <reg> [size]\n", argv[0]);
		return 2;
	}
	reg = (unsigned int)strtoul(argv[2], NULL, 16); /* regs are hex */
	if (argc > 3)
		size = (unsigned int)strtoul(argv[3], NULL, 0);
	if (reg > 0xff || size == 0 || size > sizeof(buf))
	{
		fprintf(stderr, "bad reg/size (reg<=0xff, 1<=size<=%u)\n",
		        (unsigned int)sizeof(buf));
		return 2;
	}

	handle = open_first_device();
	if (!handle)
		return 1;

	if (senselReadReg(handle, (unsigned char)reg, (unsigned char)size, buf)
	            != SENSEL_OK)
	{
		fprintf(stderr, "read reg 0x%02x failed\n", reg);
		senselClose(handle);
		return 1;
	}

	fprintf(stdout, "reg 0x%02x (%u bytes):", reg, size);
	for (i = 0; i < size; i++)
		fprintf(stdout, " %02x", buf[i]);
	fprintf(stdout, "\n");
	senselClose(handle);
	return 0;
}

static void usage(const char *argv0)
{
	fprintf(stderr,
	        "Usage: %s <command> [options]\n"
	        "  info                                  device census\n"
	        "  sig [--once] [--changes] [--interval MS] [--duration S]\n"
	        "                                        poll reg 0xf2 overlay signature;\n"
	        "                                        bitstring B7..B0.A7..A0, --changes\n"
	        "                                        prints only transitions +bit names\n"
	        "                                        poll 0xf2 overlay signature\n"
	        "  speaker [--duration MS] [--interval MS] [--value N] [--off]\n"
	        "                                        write 0xf4 SPEAKER_TEST hook\n"
	        "  haptics [--off]\n"
	        "                                        write 0x66 SPEAKER_TRIGGER=1 once\n"
	        "                                        (hook fires fixed 8x200ms burst;\n"
	        "                                        only value 1 is accepted)\n"
	        "  rd <reg> [size]                        raw register read, hex dump\n",
	        argv0);
}

int main(int argc, char **argv)
{
	if (argc < 2)
	{
		usage(argv[0]);
		return 2;
	}
	if (strcmp(argv[1], "info") == 0)
		return cmd_info();
	if (strcmp(argv[1], "sig") == 0)
		return cmd_sig(argc, argv);
	if (strcmp(argv[1], "speaker") == 0)
		return cmd_pulse(argc, argv, 0xf4, "SPEAKER_TEST");
	if (strcmp(argv[1], "haptics") == 0)
		return cmd_pulse(argc, argv, 0x66, "SPEAKER_TRIGGER");
	if (strcmp(argv[1], "rd") == 0)
		return cmd_rd(argc, argv);
	usage(argv[0]);
	return 2;
}
