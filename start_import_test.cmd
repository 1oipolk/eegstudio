@echo off
rem EEG Studio 2.0 - try the whole flow from an NKT folder: import (scan, check the channel table, confirm, extract), batch processing, open, inspect.
rem   start_import_test.cmd [operator-name]
rem Starts with an EMPTY workspace (out\import_test_work) and the NKT field already pointing at out\nkt_sample (six real recordings copied from 5-6: 2 EEG, 3 sEEG with scalp
rem leads, 1 sEEG only). To start over from scratch, delete the folder out\import_test_work. Your own NKT folder: type its path in the field or press the browse button.
setlocal
cd /d "%~dp0"
set "QT_QUICK_CONTROLS_STYLE=Basic"
set "QSG_RHI_BACKEND=d3d11"
set "SIZE=1280x800"
if defined EEGSTUDIO_SIZE set "SIZE=%EEGSTUDIO_SIZE%"
if not exist ".venv\Scripts\python.exe" (
  echo The Python environment .venv was not found next to this script.
  pause
  exit /b 1
)
echo EEG Studio 2.0 - import test
echo   NKT folder : %~dp0out\nkt_sample
echo   workspace  : %~dp0out\import_test_work
".venv\Scripts\python.exe" -X utf8 -m eegstudio.cli app --work "%~dp0out\import_test_work" --import-folder "%~dp0out\nkt_sample" --operator "%~1" --size %SIZE%
if errorlevel 1 (
  echo.
  echo The application ended with an error ^(see above^).
  pause
  exit /b 1
)
