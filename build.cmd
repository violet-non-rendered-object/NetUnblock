@echo off
setlocal
cd /d "%~dp0"
if not defined VERSION set VERSION=1.5.2
set GDPI_VER=0.2.3rc3
set GDPI_ZIP=goodbyedpi-0.2.3rc3-2
set SYS=%WINDIR%\System32
set WV2_VER=1.0.4370.26
set WV2=vendor\webview2-%WV2_VER%
if not defined DIST set DIST=dist
set CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe

:: The bypass engine (bin\nu-engine.exe) is built from source by engine\build.sh on GitHub
:: Actions and passed in with NU_ENGINE_DIR. Without it (quick local builds) the official
:: GoodbyeDPI release binaries are used instead, renamed.

:: 1. Fetch GoodbyeDPI (official release) if not already present
if defined NU_ENGINE_DIR goto :compile
if not exist vendor\%GDPI_ZIP%\x86_64\goodbyedpi.exe (
  echo Downloading GoodbyeDPI %GDPI_VER% ...
  if not exist vendor mkdir vendor
  "%SYS%\curl.exe" -sL -o vendor\gdpi.zip https://github.com/ValdikSS/GoodbyeDPI/releases/download/%GDPI_VER%/%GDPI_ZIP%.zip || goto :err
  "%SYS%\tar.exe" -xf vendor\gdpi.zip -C vendor || goto :err
  del vendor\gdpi.zip
)

:compile
:: 1b. WebView2 SDK (Microsoft, from NuGet): hosts the animated themed window
if not exist %WV2%\lib\net462\Microsoft.Web.WebView2.WinForms.dll (
  echo Downloading WebView2 SDK %WV2_VER% ...
  if not exist vendor mkdir vendor
  "%SYS%\curl.exe" -sL -o vendor\wv2.zip https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/%WV2_VER%/microsoft.web.webview2.%WV2_VER%.nupkg || goto :err
  "%SYS%\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "Expand-Archive -Force vendor\wv2.zip %WV2%" || goto :err
  del vendor\wv2.zip
)

:: 2. Compile
if exist %DIST% rmdir /s /q %DIST%
mkdir %DIST%\NetUnblock\bin
"%CSC%" /nologo /codepage:65001 /target:winexe /optimize+ /platform:x64 /out:%DIST%\NetUnblock\NetUnblock.exe ^
  /win32manifest:src\app.manifest /win32icon:src\icon.ico ^
  /resource:src\donate.txt,donate.txt /resource:src\upi_qr.png,upi_qr.png ^
  /r:System.ServiceProcess.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Core.dll ^
  /r:%WV2%\lib\net462\Microsoft.Web.WebView2.Core.dll /r:%WV2%\lib\net462\Microsoft.Web.WebView2.WinForms.dll ^
  src\NetUnblock.cs || goto :err

:: 2b. Themed window: the page and the WebView2 libraries go in ui\
mkdir %DIST%\NetUnblock\ui
copy /y src\ui\index.html %DIST%\NetUnblock\ui\ >nul || goto :err
copy /y %WV2%\lib\net462\Microsoft.Web.WebView2.Core.dll %DIST%\NetUnblock\ui\ >nul || goto :err
copy /y %WV2%\lib\net462\Microsoft.Web.WebView2.WinForms.dll %DIST%\NetUnblock\ui\ >nul || goto :err
copy /y %WV2%\runtimes\win-x64\native\WebView2Loader.dll %DIST%\NetUnblock\ui\ >nul || goto :err

:: 3. Bundle the engine + licenses
mkdir %DIST%\NetUnblock\licenses
if defined NU_ENGINE_DIR (
  copy /y "%NU_ENGINE_DIR%\bin\*" %DIST%\NetUnblock\bin\ >nul || goto :err
  copy /y "%NU_ENGINE_DIR%\licenses\*" %DIST%\NetUnblock\licenses\ >nul || goto :err
) else (
  copy /y vendor\%GDPI_ZIP%\x86_64\goodbyedpi.exe %DIST%\NetUnblock\bin\nu-engine.exe >nul || goto :err
  "%WINDIR%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -File engine\patch_engine.ps1 -Exe %DIST%\NetUnblock\bin\nu-engine.exe || goto :err
  copy /y vendor\%GDPI_ZIP%\x86_64\WinDivert.dll %DIST%\NetUnblock\bin\ >nul || goto :err
  copy /y vendor\%GDPI_ZIP%\x86_64\WinDivert64.sys %DIST%\NetUnblock\bin\ >nul || goto :err
  copy /y vendor\%GDPI_ZIP%\licenses\* %DIST%\NetUnblock\licenses\ >nul
)
copy /y LICENSE %DIST%\NetUnblock\licenses\LICENSE-NetUnblock.txt >nul
copy /y %WV2%\LICENSE.txt %DIST%\NetUnblock\licenses\LICENSE-WebView2.txt >nul

:: 4. Installer: NetUnblock-Setup.exe with the app files embedded (also the uninstaller)
if exist %DIST%\payload.zip del %DIST%\payload.zip
"%SYS%\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "Add-Type -A System.IO.Compression.FileSystem; [IO.Compression.ZipFile]::CreateFromDirectory('%DIST%\NetUnblock', '%DIST%\payload.zip')" || goto :err
"%CSC%" /nologo /codepage:65001 /target:winexe /optimize+ /platform:x64 /out:%DIST%\NetUnblock-Setup.exe ^
  /win32manifest:installer\setup.manifest /win32icon:src\icon.ico /resource:%DIST%\payload.zip,payload.zip ^
  /r:System.ServiceProcess.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll /r:System.Core.dll ^
  /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll ^
  installer\Setup.cs || goto :err
del %DIST%\payload.zip

:: 5. Zip (skipped on CI, where the zip is made after signing)
if defined NU_NO_ZIP goto :done
"%SYS%\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -Command "Compress-Archive -Force -Path %DIST%\NetUnblock -DestinationPath %DIST%\NetUnblock.zip" || goto :err
:done
echo.
echo Built: %DIST%\NetUnblock and %DIST%\NetUnblock-Setup.exe
exit /b 0

:err
echo BUILD FAILED
exit /b 1
