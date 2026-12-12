@echo off
rem ==========================================================================
rem  TW220 启动目标切换（在 Windows 里以「管理员」身份运行）
rem
rem    tw220-boot.bat enroll    第一次：进 MokManager，把 MOK.der 加入 MOK
rem    tw220-boot.bat linux     以后：直接进 shim → GRUB → Linux
rem    tw220-boot.bat windows   恢复：彻底回 Windows（等于没改过）
rem    tw220-boot.bat           看当前设置
rem
rem  原理：改 "Windows Boot Manager" 这个 NVRAM 启动项指向的 loader 路径。
rem        固件验签只认微软签名的 shim，所以这里指向的都是 shim，不是直接指 grub。
rem        所有改动都可以用 tw220-boot.bat windows 一键还原。
rem ==========================================================================
setlocal
set "BOOTMGR={bootmgr}"

net session >nul 2>&1
if errorlevel 1 (
    echo [x] 需要以管理员身份运行这个脚本
    pause
    exit /b 1
)

if /i "%~1"=="enroll"  set "TARGET=\EFI\tw220-enroll\shimaa64.efi"
if /i "%~1"=="linux"   set "TARGET=\EFI\tw220\shimaa64.efi"
if /i "%~1"=="windows" set "TARGET=\EFI\Microsoft\Boot\bootmgfw.efi"

if /i "%~1"=="" goto show
if not defined TARGET goto usage

if /i "%~1"=="linux" (
    if not exist "%SystemDrive%\..\EFI\tw220\shimaa64.efi" goto :checkok
)
:checkok

bcdedit /set %BOOTMGR% path %TARGET% >nul
if errorlevel 1 goto fail

echo [ok] 启动项已指向 %TARGET%
echo.
bcdedit /enum %BOOTMGR% | findstr /i "path description"
echo.
echo 重启后就会走这条链。要回 Windows：tw220-boot.bat windows
goto end

:show
echo 当前 Windows Boot Manager 设置：
bcdedit /enum %BOOTMGR% | findstr /i "path description"
echo.
echo 用法：tw220-boot.bat [enroll^|linux^|windows]
goto end

:usage
echo 用法：tw220-boot.bat [enroll^|linux^|windows]
echo   enroll   第一次进 MokManager 注册 MOK 证书
echo   linux    进 Linux（shim → GRUB）
echo   windows  恢复默认，回 Windows
goto end

:fail
echo [x] bcdedit 失败。确认 ESP 上已经有 EFI\tw220\shimaa64.efi 这套文件。
goto end

:end
pause
endlocal
