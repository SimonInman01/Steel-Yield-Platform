@echo off
REM Open a fabrication model for review. Double-click, or pass an IFC.
REM
REM Answers are saved into rules\register.sqlite as you make them, which is
REM the whole difference between this and the standalone HTML file - that one
REM shows the questions and throws the answers away.

setlocal
set MODEL=%~1
if "%MODEL%"=="" set MODEL=%~dp0..\eltel_out\00007662_SC34_PNL_VI.ifc

if not exist "%MODEL%" (
  echo Could not find the model: %MODEL%
  echo Usage: review.bat "path\to\model.ifc"
  pause
  exit /b 1
)

py "%~dp0tools\review.py" "%MODEL%"
pause
