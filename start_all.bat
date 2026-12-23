@echo off
rem Starts every RackWatch process in its own titled console window.
rem Close them all with stop_all.bat, which finds them by the "RW - " title.
setlocal
cd /d "%~dp0"

set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"

rem Two copies of a device would publish over each other
tasklist /FI "IMAGENAME eq cmd.exe" /FI "WINDOWTITLE eq RW - *" 2>nul | "%SystemRoot%\System32\find.exe" "cmd.exe" >nul
if not errorlevel 1 (
    echo RackWatch is already running. Run stop_all.bat first.
    pause
    exit /b 1
)

rem The rack list comes from config.py
set "RACKS="
for /f "delims=" %%r in ('%PY% -c "from config import config; print(*config.RACKS)"') do set "RACKS=%%r"
if not defined RACKS (
    echo Could not read config.py with "%PY%". Is Python installed?
    pause
    exit /b 1
)

rem Subscribers first, so that they see every message from the start
call :run "Dashboard" gui.dashboard
call :wait 2
call :run "Data manager" data_manager.data_manager
call :wait 2
for %%r in (%RACKS%) do (
    call :run "DHT %%r" emulators.dht_sensor --rack %%r
    call :run "Power %%r" emulators.power_meter --rack %%r
    call :run "Relay %%r" emulators.cooling_relay --rack %%r
    call :wait 1
)
call :run "Leak" emulators.leak_sensor
call :run "Knob" emulators.setpoint_knob
call :run "ACK button" emulators.ack_button
echo RackWatch is running. Use stop_all.bat to close it.
exit /b 0

:run
rem conhost gives each process a classic window whose title stop_all.bat can find.
rem The window closes with its process, but stays open to show the error after a crash.
start "RW - %~1" /min conhost.exe cmd /c "title RW - %~1&%PY% -m %2 %3 %4 || pause"
exit /b 0

:wait
rem "timeout" fails when input is redirected, so ping is used as a timer
set /a "PINGS=%1+1"
ping -n %PINGS% 127.0.0.1 >nul
exit /b 0
