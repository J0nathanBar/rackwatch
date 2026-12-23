@echo off
rem Closes every window opened by start_all.bat, found by its "RW - " title.

rem The data manager goes first. Otherwise it would store an offline warning
rem for each emulator that is closed after it.
taskkill /F /T /FI "WINDOWTITLE eq RW - Data manager*" >nul 2>&1
taskkill /F /T /FI "WINDOWTITLE eq RW - *" >nul 2>&1
echo RackWatch is stopped.
exit /b 0
