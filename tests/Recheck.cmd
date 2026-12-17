@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "APP=%LOCALAPPDATA%\Programs\Kumo"
set "MODELS=%LOCALAPPDATA%\KumoData\models"
set "PY=%APP%\py\python.exe"
set "TOOL=%~dp0repeat_translation.py"
set "CHOOSER=%SystemRoot%\System32\choice.exe"
echo Kumo - offline Japanese to Chinese check
echo Two short dialogues. No video or downloads.
echo.
if not exist "%TOOL%" goto noTool
if not exist "%PY%" goto noApp
if not exist "%APP%\contextual.py" goto noApp
if not exist "%MODELS%\" goto noModels
if not defined TEMP goto noTemp

set "ENGINE=hy"
"%CHOOSER%" /C HS /M "Translation model - H for Hy-MT3, S for Sakura"
if errorlevel 3 goto canceled
if not errorlevel 1 goto canceled
if errorlevel 2 set "ENGINE=sakura"

set "DEVICE=gpu"
"%CHOOSER%" /C GC /M "Device - G for GPU with CPU fallback, C for CPU"
if errorlevel 3 goto canceled
if not errorlevel 1 goto canceled
if errorlevel 2 set "DEVICE=cpu"

set "REVIEW=on"
"%CHOOSER%" /C OSBP /M "Review - O standard, S semantic, B standard + semantic, P standard + prefer retranslation"
if errorlevel 5 goto canceled
if not errorlevel 1 goto canceled
if errorlevel 4 (
    set "REVIEW=prefer"
) else if errorlevel 3 (
    set "REVIEW=both"
) else if errorlevel 2 set "REVIEW=semantic"

set "RUN=%TEMP%\Kumo-Recheck-%RANDOM%-%RANDOM%"
mkdir "%RUN%" 2>nul || goto noTemp
set "REPORT=%RUN%\%ENGINE%-%DEVICE%-%REVIEW%.json"
echo.
echo Checking local files and running %ENGINE% on requested device %DEVICE%. Review mode is %REVIEW%.
echo This can take several minutes. Please leave this window open.
"%PY%" -I -B -X utf8 "%TOOL%" --app "%APP%" --models "%MODELS%" --engine %ENGINE% --device %DEVICE% --review %REVIEW% > "%REPORT%"
set "RC=%ERRORLEVEL%"
if not exist "%REPORT%" goto noReport
for %%F in ("%REPORT%") do if %%~zF EQU 0 goto noReport
echo.
if "%RC%"=="0" (
    echo Finished. Check device_events and gpu_fallback for actual hardware use.
    if not "%REVIEW%"=="on" echo Check semantic_status. Older versions may report unavailable.
) else (
    echo Run failed with exit code %RC%. Check stage and error in the report.
    echo Look for the selected model in "%MODELS%".
)
echo Report saved to "%REPORT%"
"%CHOOSER%" /C YN /M "Open this report in Notepad"
if errorlevel 2 goto done
if errorlevel 1 start "" "%SystemRoot%\System32\notepad.exe" "%REPORT%"
:done
pause
exit /b %RC%

:noTool
echo Missing "%TOOL%". Extract both scripts to the same folder.
goto failed
:noApp
echo Could not find Kumo and its Python runtime in "%APP%".
echo For a custom installation, use the command in the guide.
goto failed
:noModels
echo Missing local model folder "%MODELS%".
goto failed
:noTemp
echo Cannot create a new report folder in "%TEMP%". Check free space and access.
goto failed
:noReport
echo No report was written. Check Kumo, free space and access to "%RUN%".
goto failed
:canceled
echo No selection received. The check did not run.
:failed
pause
exit /b 1
