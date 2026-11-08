@echo off
setlocal
title 本地工具 API 启动器
cd /d "%~dp0"

echo ============================================
echo             本地工具 API  启动器
echo ============================================
echo.

set "PY="
where python >nul 2>&1 && set "PY=python"
if not defined PY (
    where py >nul 2>&1 && set "PY=py"
)

if not defined PY goto NOPYTHON

%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3,9) else 1)" >nul 2>&1
if errorlevel 1 goto OLDPYTHON

%PY% -c "import tkinter" >nul 2>&1
if errorlevel 1 goto NOTK

echo 正在启动，请稍候...
echo.
%PY% "app\main.py"
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
    echo.
    echo [提示] 程序异常退出，错误码 %RC%
    echo        详细信息见 data\crash.log
    echo.
    pause
)
exit /b %RC%

:NOPYTHON
echo [错误] 没有找到 Python。
echo.
echo 解决办法：
echo   1. 打开 https://www.python.org/downloads/
echo   2. 下载并安装 Python 3.9 或更高版本
echo   3. 安装时务必勾选 Add Python to PATH
echo   4. 装完重新双击本文件
echo.
pause
exit /b 1

:OLDPYTHON
echo [错误] Python 版本太低，需要 3.9 或更高。
%PY% --version
echo.
pause
exit /b 1

:NOTK
echo [错误] 当前 Python 缺少 tkinter 图形组件。
echo.
echo 如果你用的是 Microsoft Store 版本，请改装官网版本：
echo   https://www.python.org/downloads/
echo.
pause
exit /b 1
