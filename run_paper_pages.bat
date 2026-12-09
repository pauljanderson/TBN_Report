@echo off
rem Paper-trading hub for GitHub Pages: summarizes every paper logger (NOISE basket arms, NOISE bot paper vs live,
rem RV1 vs SPY, RV1 09:45, Break paper, Big Move Radar, Desi LVLS) into docs\paper\ and pushes only that folder.
rem   https://pauljanderson.github.io/TBN_Report/paper/   (about 1-2 minutes after the push)
rem Scheduled as "TBN Paper Report", weekdays 17:45 ET (after the loggers finish). Read-only on every log; no orders.
setlocal EnableExtensions
cd /d "%~dp0"
if not defined PY call "%~dp0resolve_python.bat"
if errorlevel 1 exit /b 1
if not exist logs mkdir logs
"%PY%" -u "%~dp0tools\paper_pages.py" --push >> "logs\paper_pages.log" 2>&1
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo Paper pages failed, exit %RC%. See logs\paper_pages.log
exit /b %RC%
