@echo off
setlocal
set "report=%TEMP%\RocketFlightSimulator-check-%RANDOM%-%RANDOM%.json"
echo Checking 100 standard cases. Please wait...
start "" /wait "%~dp0RocketFlightSimulator.exe" --platform-check --check-output "%report%"
set "rc=%errorlevel%"
if exist "%report%" type "%report%"
echo.
echo Report: "%report%"
if not "%rc%"=="0" echo Check failed. Please include the above report.
pause
exit /b %rc%
