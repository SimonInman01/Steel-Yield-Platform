@echo off
REM ACY9 sheet converter. Double-click to start; your browser opens on it.
REM Drawings and outputs are kept in %USERPROFILE%\ACY9_converter.
REM Close this window to stop it.

cd /d "%~dp0"
py -m converter.server %*
if errorlevel 1 pause
