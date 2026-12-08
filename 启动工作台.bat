@echo off
chcp 65001 >nul
setlocal

set "SCRIPT_DIR=%~dp0"
set "PS_SCRIPT=%SCRIPT_DIR%scripts\launch_workbench.ps1"

if not exist "%PS_SCRIPT%" (
    echo [错误] 未找到启动脚本: "%PS_SCRIPT%"
    pause
    exit /b 1
)

where pwsh.exe >nul 2>nul
if %errorlevel%==0 (
    pwsh.exe -NoProfile -ExecutionPolicy Bypass -File "%PS_SCRIPT%" %*
) else (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%PS_SCRIPT%" %*
)

if errorlevel 1 (
    echo.
    echo [提示] 求职工作台启动失败或已异常退出，请查看上方错误信息。
    pause
    exit /b 1
)

exit /b 0
