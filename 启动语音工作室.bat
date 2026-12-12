@echo off
rem ============================================================
rem  三国志12 语音工作室 启动器
rem  注意：本文件必须是 GBK 编码 + CRLF 换行。
rem  cmd.exe 只认 CRLF，且按当前代码页(936)解释字节，
rem  存成 UTF-8 或 LF 都会让脚本被切碎、整段跑不起来。
rem ============================================================
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
cd /d "%~dp0"

if not exist "main.py" (
  echo 找不到 main.py，请确认本文件与 main.py 在同一个文件夹。
  pause
  exit /b 1
)

rem 找出一个带 tkinter 的 Python：先试常见安装位置，再试 PATH 里的。
set "PYEXE="
for %%P in (
  "%LOCALAPPDATA%\Programs\Python\Python314\pythonw.exe"
  "%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"
  "%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
  "%LOCALAPPDATA%\Programs\Python\Python311\pythonw.exe"
  "%LOCALAPPDATA%\Programs\Python\Python310\pythonw.exe"
  "%ProgramFiles%\Python314\pythonw.exe"
  "%ProgramFiles%\Python313\pythonw.exe"
  "%ProgramFiles%\Python312\pythonw.exe"
  "%ProgramFiles%\Python311\pythonw.exe"
  "C:\Python314\pythonw.exe"
  "C:\Python313\pythonw.exe"
  "C:\Python312\pythonw.exe"
) do (
  if not defined PYEXE (
    if exist "%%~P" (
      "%%~P" -c "import tkinter" >nul 2>&1
      if not errorlevel 1 set "PYEXE=%%~P"
    )
  )
)

if not defined PYEXE (
  for %%C in (pythonw.exe python.exe) do (
    if not defined PYEXE (
      where %%C >nul 2>&1
      if not errorlevel 1 (
        for /f "delims=" %%W in ('where %%C') do (
          if not defined PYEXE (
            "%%W" -c "import tkinter" >nul 2>&1
            if not errorlevel 1 set "PYEXE=%%W"
          )
        )
      )
    )
  )
)

if not defined PYEXE (
  echo.
  echo 没有找到带 tkinter 的 Python。
  echo 请安装 Python 3.10 以上版本，安装时勾选 tcl/tk。
  echo.
  pause
  exit /b 1
)

rem 启动前清掉上次的崩溃日志，好判断这次是不是新问题。
rem 程序自己会把异常写进 data\crash.log 并弹窗提示，所以这里不等进程，
rem 免得每次启动都多挂一个黑窗口。
if exist "data\crash.log" del "data\crash.log" >nul 2>&1

start "" "%PYEXE%" "%~dp0main.py"
exit /b 0
