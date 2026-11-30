@echo off
rem sEEG branch - start the sEEG window on the development work folder (records extracted by the import page into <work>\records_seeg).
rem   start_seeg_dev.cmd [operator-name]
setlocal
cd /d "%~dp0"
set "QT_QUICK_CONTROLS_STYLE=Basic"
set "WORK=%~dp0..\d-example\sEEGdev\work"
if defined EEGSTUDIO_WORK set "WORK=%EEGSTUDIO_WORK%"
".venv\Scripts\python.exe" -X utf8 -m eegstudio.cli seeg-app --work "%WORK%" --operator "%~1"
endlocal
