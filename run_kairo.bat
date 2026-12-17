@echo off
cd /d "%~dp0"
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
    echo First time only: installing Kairo's packages, please wait...
    %PY% -m pip install PySide6 mss numpy rapidocr-onnxruntime pyttsx3 pynput pywin32
    if errorlevel 1 (
        echo Install failed. Send me a screenshot.
        pause
        exit /b 1
    )
)
start "" %PYW% kairo.py
