@echo off
rem EEG Studio 2.0 - single-record demo: a 10-minute cut of a real record with INVENTED doctor lines (test data only), handy for trying the labelling.
rem   start_demo.cmd [operator-name]
setlocal
cd /d "%~dp0"
set "QT_QUICK_CONTROLS_STYLE=Basic"
set "QSG_RHI_BACKEND=d3d11"
set "REC=%~dp0out\ingest\cuts\DC0382IU_demo"
set "WORK=%~dp0out\demo_work"
set "SIZE=1280x800"
if defined EEGSTUDIO_SIZE set "SIZE=%EEGSTUDIO_SIZE%"
if not exist ".venv\Scripts\python.exe" (
  echo The Python environment .venv was not found next to this script.
  pause
  exit /b 1
)
if not exist "%REC%" (
  echo Creating the demo record ^(10 minutes of a real record plus invented doctor lines^) ...
  ".venv\Scripts\python.exe" -X utf8 spikes\make_short_record.py "%~dp0out\ingest\records\DC0382IU" 7000 600 "%REC%" demo
  if errorlevel 1 (
    pause
    exit /b 1
  )
)
echo EEG Studio 2.0 - demo record: %REC%
".venv\Scripts\python.exe" -X utf8 -m eegstudio.cli app "%REC%" --work "%WORK%" --operator "%~1" --size %SIZE%
if errorlevel 1 (
  echo.
  echo The application ended with an error ^(see above^).
  pause
  exit /b 1
)
