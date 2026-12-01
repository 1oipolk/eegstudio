@echo off
rem The application on the development data, with the sEEG branch chosen (the EEG branch's records are in ..\d-example\sEEGdev\records, the sEEG records in <work>\records_seeg).
rem   start_seeg_dev.cmd [operator-name]
setlocal
cd /d "%~dp0"
set "QT_QUICK_CONTROLS_STYLE=Basic"
set "WORK=%~dp0..\d-example\sEEGdev\work"
set "RECORDS=%~dp0..\d-example\sEEGdev\records"
if defined EEGSTUDIO_WORK set "WORK=%EEGSTUDIO_WORK%"
".venv\Scripts\python.exe" -X utf8 -m eegstudio.cli app "%RECORDS%" --work "%WORK%" --operator "%~1" --branch seeg
endlocal
