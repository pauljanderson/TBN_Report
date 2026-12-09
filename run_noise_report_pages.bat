@echo off
rem NOISE results page for GitHub Pages: reads every fill from Schwab's API (read-only, no export needed),
rem writes docs\noise.html and pushes only that page.
rem   https://pauljanderson.github.io/TBN_Report/noise.html   (about 1-2 minutes after the push)
rem Scheduled as "TBN NOISE Report", weekdays 16:20 ET. Needs a valid Schwab login (run_schwab.bat login weekly).
setlocal EnableExtensions
cd /d "%~dp0"
if not defined PY call "%~dp0resolve_python.bat"
if errorlevel 1 exit /b 1
if not exist logs mkdir logs
"%PY%" -u "%~dp0tools\noise_trader\schwab_results.py" --api --pages --push >> "logs\noise_report_pages.log" 2>&1
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo NOISE report failed, exit %RC%. See logs\noise_report_pages.log
exit /b %RC%
