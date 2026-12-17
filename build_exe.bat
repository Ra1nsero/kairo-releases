@echo off
cd /d "%~dp0"
set SRC=%~dp0
set WORK=%LOCALAPPDATA%\KairoBuild
set OUT=%USERPROFILE%\Desktop\KairoApp

set PY=py -3.12
set PYW=pyw -3.12
%PY% -V >nul 2>&1
if errorlevel 1 (
    set PY=python
    set PYW=pythonw
)
%PY% -V >nul 2>&1
if errorlevel 1 (
    echo Python was not found. Install Python 3.12 from python.org and tick "Add python.exe to PATH".
    pause
    exit /b 1
)

%PY% -c "import PySide6,mss,numpy,rapidocr_onnxruntime,pyttsx3,pynput,win32api" >nul 2>&1
if errorlevel 1 (
    echo Step 1 of 3: installing Kairo's required packages (can take a few minutes)...
    %PY% -m pip install PySide6 mss numpy rapidocr-onnxruntime pyttsx3 pynput pywin32
    if errorlevel 1 (
        echo.
        echo Installing the packages failed. Scroll up and read the red text, or send me a screenshot.
        pause
        exit /b 1
    )
)
echo.
echo Step 2 of 3: installing the build tool...
%PY% -m pip install pyinstaller
echo.
echo Step 3 of 3: building Kairo.exe - please wait a few minutes...
if exist "%OUT%\Kairo.exe" del /q "%OUT%\Kairo.exe"
if exist "%WORK%" rmdir /s /q "%WORK%"
%PY% -m PyInstaller --noconsole --onefile --name Kairo --workpath "%WORK%" --specpath "%WORK%" --distpath "%OUT%" --icon "%SRC%cooldown_watcher_logo.ico" --add-data "%SRC%cooldown_watcher_logo.ico;." --collect-all rapidocr_onnxruntime --collect-submodules pyttsx3 --hidden-import numpy --hidden-import mss --hidden-import cv2 --hidden-import pynput.mouse._win32 --hidden-import pynput.keyboard._win32 "%SRC%kairo.py"
echo.
if exist "%OUT%\Kairo.exe" (
    echo Done! Your exe is on your Desktop in the KairoApp folder: %OUT%\Kairo.exe
) else (
    echo The build failed. Scroll up and read the red text, or send me a screenshot.
)
pause
