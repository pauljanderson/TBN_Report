@echo off
rem NOISE results from Schwab's own transaction history: cumulative and daily P&L, per-symbol and per-trade tables.
rem   run_noise_results.bat                     newest *Transactions*.csv in your Downloads folder
rem   run_noise_results.bat path\to\export.csv  a specific export
rem Export from Schwab: Accounts > History > Export (CSV). Read-only: no login, no orders.
setlocal EnableExtensions
cd /d "%~dp0"
if not defined PY call "%~dp0resolve_python.bat"
if errorlevel 1 goto :done
"%PY%" "%~dp0tools\noise_trader\schwab_results.py" %*
:done
set "RC=%ERRORLEVEL%"
echo %cmdcmdline% | find /i "%~0" >nul && pause
exit /b %RC%
