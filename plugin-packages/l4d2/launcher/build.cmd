@echo off
setlocal
pushd "%~dp0" || exit /b 1
for /d %%I in ("%SystemRoot%\Microsoft.NET\assembly\GAC_MSIL\System.Management.Automation\v4.0_*") do set "PSLIB=%%I\System.Management.Automation.dll"
"%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /reference:"%PSLIB%" /codepage:65001 /target:winexe /platform:x64 /optimize+ /out:..\BP-L4D2-Studio.exe Studio.cs
set "status=%errorlevel%"
popd
exit /b %status%
