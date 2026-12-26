@echo off
setlocal
cd /d "%~dp0"
title 범용 PC 작업 스케줄러

echo ============================================================
echo   범용 PC 작업 스케줄러
echo ============================================================
echo.

set "PY="
python -c "import sys; sys.exit(0)" >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto CHECK_VER

py -3 -c "import sys; sys.exit(0)" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto CHECK_VER

echo [!] 파이썬(Python)이 설치되어 있지 않습니다.
echo.
echo     [해결 방법]
echo     1. 아래 주소를 열어 Python을 설치해 주세요:
echo        https://www.python.org/downloads/windows/
echo     2. 설치 첫 화면 맨 아래 "Add python.exe to PATH" 를 꼭 체크하세요!
echo.
set /p OPEN_PY="지금 브라우저로 파이썬 다운로드 페이지를 열까요? (Y/N): "
if /i "%OPEN_PY%"=="Y" start "" "https://www.python.org/downloads/windows/"
pause
exit /b 1

:CHECK_VER
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)" >nul 2>nul
if not errorlevel 1 goto CHECK_TK
echo [!] 파이썬 3.8 이상이 필요합니다.
%PY% -V
pause
exit /b 1

:CHECK_TK
%PY% -c "import tkinter" >nul 2>nul
if not errorlevel 1 goto RUN
echo [!] 이 파이썬에는 화면(tkinter) 기능이 없습니다.
echo     python.org 에서 받은 파이썬을 다시 설치해 주세요.
pause
exit /b 1

:RUN
echo 범용 PC 작업 스케줄러 창을 엽니다.
echo       - 창을 닫으면 예약도 멈춥니다. PC가 켜져 있는 동안 켜 두세요.
echo       - 이 검은 창은 그대로 두셔도 됩니다.
echo.
%PY% universal_scheduler.py
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" goto END_OK
echo [!] 문제가 생겼습니다. 위쪽 안내 내용을 확인해 주세요. (코드 %RC%)
pause
exit /b %RC%

:END_OK
echo 스케줄러를 닫았습니다.
pause
exit /b 0
