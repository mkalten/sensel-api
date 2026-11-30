# Windows installer (untested template)

The original `SenselLibWin0.8.3.exe` was a proprietary binary installer; it has been removed (recoverable from git history).

To produce a Windows installer from this repository:

1. Build both DLLs with the Visual Studio solution in `sensel-lib/` (`LibSensel.sln` — Release configurations, x86 and x64) or with CMake.
2. Install them into the original layout:
   - `C:\Program Files\Sensel\SenselLib\x64\LibSensel.dll` + `LibSenselDecompress.dll`
   - `C:\Program Files\Sensel\SenselLib\x86\` (32-bit builds)
   - `C:\Program Files\Sensel\SenselLib\include\` (the five public headers)
3. Optionally script steps with Inno Setup or WiX mirroring that layout.

Building and validating such an installer requires a Windows machine and is deferred. The MIT license in the repository root applies.
