/******************************************************************************************
* MIT License
*
* Copyright (c) 2013-2017 Sensel, Inc.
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

using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using System.Reflection;
using System.IO;
using System.Text;
using System.Threading.Tasks;

namespace Sensel
{

    [StructLayout(LayoutKind.Sequential)]
    internal class SenselFrameData
    {
        public byte content_bit_mask;
        public Int32 lost_frame_count;
        public byte n_contacts;
        public IntPtr contacts;
        public IntPtr force_array;
        public IntPtr labels_array;
        public IntPtr accel_data;
    }

    public static class SenselLib
    {
        
        // Cross-platform native library loading. The DllImport name
        // "LibSensel" is resolved through the host platform's mechanism:
        // on net8.0+ a NativeLibrary resolver maps it to the per-platform
        // artifact names and search paths; on netstandard2.0 the legacy
        // Windows installer paths are preloaded (the historical behavior).
        internal const string SenselLibraryName = "LibSensel";

        static SenselLib()
        {
#if NET8_0_OR_GREATER
            NativeLibrary.SetDllImportResolver(typeof(SenselLib).Assembly, ResolveSenselLibrary);
#else
            if (Path.DirectorySeparatorChar == '\\')
            {
                string arch = IntPtr.Size == 8 ? "x64" : "x86";
                string baseDir = @"C:\Program Files\Sensel\SenselLib\" + arch;
                try { LoadLibrary(baseDir + @"\LibSenselDecompress.dll"); } catch { }
                LoadLibrary(baseDir + @"\LibSensel.dll");
            }
#endif
        }

#if NET8_0_OR_GREATER
        private static IntPtr ResolveSenselLibrary(string libraryName, Assembly assembly, DllImportSearchPath? searchPath)
        {
            if (libraryName != SenselLibraryName)
                return IntPtr.Zero;

            string env = Environment.GetEnvironmentVariable("SENSEL_LIBRARY")
                      ?? Environment.GetEnvironmentVariable("SENSEL_LIB");
            string[] candidates;
            if (RuntimeInformation.IsOSPlatform(OSPlatform.Windows))
            {
                string arch = IntPtr.Size == 8 ? "x64" : "x86";
                candidates = new[]
                {
                    env,
                    @"C:\Program Files\Sensel\SenselLib\" + arch + @"\LibSensel.dll",
                    "LibSensel.dll",
                };
            }
            else if (RuntimeInformation.IsOSPlatform(OSPlatform.OSX))
            {
                candidates = new[]
                {
                    env,
                    "/usr/local/lib/libSensel.dylib",
                    "/opt/homebrew/lib/libSensel.dylib",
                    "libSensel.dylib",
                };
            }
            else
            {
                candidates = new[]
                {
                    env,
                    "/usr/local/lib/libsensel.so",
                    "/usr/lib/libsensel.so",
                    "libsensel.so",
                };
            }

            foreach (string candidate in candidates)
            {
                if (string.IsNullOrEmpty(candidate))
                    continue;
                if (NativeLibrary.TryLoad(candidate, assembly, searchPath, out IntPtr handle))
                    return handle;
            }
            return IntPtr.Zero;
        }
#else
        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr LoadLibrary(string fileName);
#endif

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetDeviceList(ref SenselDeviceList device_list);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselOpenDeviceByID(ref IntPtr handle, byte idx);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselClose(IntPtr handle);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselSoftReset(IntPtr handle);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetSensorInfo(IntPtr handle, ref SenselSensorInfo info);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselAllocateFrameData(IntPtr handle, ref SenselFrameData data);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselFreeFrameData(IntPtr handle, SenselFrameData data);
        
        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselSetScanDetail(IntPtr handle, SenselScanDetail detail);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetScanDetail(IntPtr handle, ref SenselScanDetail detail);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetSupportedFrameContent(IntPtr handle, ref byte content);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselSetFrameContent(IntPtr handle, byte content);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetFrameContent(IntPtr handle, ref byte content);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselStartScanning(IntPtr handle);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselStopScanning(IntPtr handle);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselReadSensor(IntPtr handle);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetNumAvailableFrames(IntPtr handle, ref Int32 num_avail_frames);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetFrame(IntPtr handle, SenselFrameData data);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselSetDynamicBaselineEnabled(IntPtr handle, byte val);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetDynamicBaselineEnabled(IntPtr handle, ref byte val);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetBatteryStatus(IntPtr handle, ref byte val);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetBatteryPercentage(IntPtr handle, ref byte val);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselSetBaselineEnabled(IntPtr handle, byte val);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetBaselineEnabled(IntPtr handle, ref byte val);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselSetBaselineIncreaseRate(IntPtr handle, UInt16 rate);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetBaselineIncreaseRate(IntPtr handle, ref UInt16 rate);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselSetBaselineDecreaseRate(IntPtr handle, UInt16 rate);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetBaselineDecreaseRate(IntPtr handle, ref UInt16 rate);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselSetSerialBlockEnabled(IntPtr handle, byte val);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetSerialBlockEnabled(IntPtr handle, ref byte val);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetNumAvailableLEDs(IntPtr handle, ref byte num_leds);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetMaxLEDBrightness(IntPtr handle, ref byte max_brightness);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselSetLEDBrightness(IntPtr handle, byte led_id, UInt16 brightness);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetLEDBrightness(IntPtr handle, byte led_id, ref UInt16 brightness);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetPowerButtonPressed(IntPtr handle, ref byte num_leds);

        [DllImport(SenselLibraryName)]
        internal extern static SenselStatus senselGetFirmwareInfo(IntPtr handle, ref SenselFirmwareInfo fw_info);

		[DllImport(SenselLibraryName)]
		internal extern static SenselStatus senselSetContactsEnableBlobMerge(IntPtr handle, byte val);

		[DllImport(SenselLibraryName)]
		internal extern static SenselStatus senselGetContactsEnableBlobMerge(IntPtr handle, ref byte val);

		[DllImport(SenselLibraryName)]
		internal extern static SenselStatus senselSetContactsMask(IntPtr handle, byte mask);

		[DllImport(SenselLibraryName)]
		internal extern static SenselStatus senselGetContactsMask(IntPtr handle, ref byte mask);

	}
}
