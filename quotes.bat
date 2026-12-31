@echo off
REM Steel Yield Quotes. Double-click to start; your browser opens on it.
REM Quotes are kept in Documents\Steel Yield Quotes, with rates.yaml beside them.
REM Close this window to stop it.

cd /d "%~dp0"
py -m quoting.server %*
if errorlevel 1 pause
