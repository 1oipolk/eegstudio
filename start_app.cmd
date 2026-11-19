@echo off
rem EEG Studio 2.0 - start the application on the extracted real records (project mode).
rem   start_app.cmd [operator-name]
rem Optional environment overrides:  EEGSTUDIO_RECORDS (folder of extracted records)   EEGSTUDIO_WORK (work folder)   EEGSTUDIO_SIZE (e.g. 1600x900)
setlocal
cd /d "%~dp0"
set "QT_QUICK_CONTROLS_STYLE=Basic"
set "QSG_RHI_BACKEND=d3d11"
set "RECORDS=%~dp0out\ingest\records"
set "WORK=%~dp0out\project_real"
set "SIZE=1280x800"
if defined EEGSTUDIO_RECORDS set "RECORDS=%EEGSTUDIO_RECORDS%"
if defined EEGSTUDIO_WORK set "WORK=%EEGSTUDIO_WORK%"
if defined EEGSTUDIO_SIZE set "SIZE=%EEGSTUDIO_SIZE%"
if not exist ".venv\Scripts\python.exe" (
  echo The Python environment .venv was not found next to this script.
  pause
  exit /b 1
)
if not exist "%RECORDS%" (
  echo The records folder was not found: %RECORDS%
  pause
  exit /b 1
)
echo EEG Studio 2.0
echo   records : %RECORDS%
echo   work    : %WORK%
echo   (page 1: folders and the state of the records; page 2: preprocessing of all of them; page 3: all of them on one timeline)
".venv\Scripts\python.exe" -X utf8 -m eegstudio.cli app "%RECORDS%" --work "%WORK%" --operator "%~1" --size %SIZE%
if errorlevel 1 (
  echo.
  echo The application ended with an error ^(see above^).
  pause
  exit /b 1
)
