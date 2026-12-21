@echo off
setlocal
title Campus+ - The Last Mile Legends
pushd "%~dp0" || exit /b 1
if not exist "server.py" goto extract
if not exist "CampusPlus.html" goto extract
if not exist "sample.json" goto extract
if not exist "food.py" goto extract
if not exist "swiggy.py" goto extract
if not exist "config.py" goto extract
if not exist "sessions.py" goto extract
echo Campus+ is starting. Keep this window open while using the demo.
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
if not errorlevel 1 goto runpy
python -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
if not errorlevel 1 goto runpython
echo.
echo Python 3.10 or newer is needed to connect to Swiggy.
echo Install from https://www.python.org/downloads/windows/ and run START_HERE.bat again.
echo Opening the offline HTML simulation for now.
start "" "%~dp0CampusPlus.html"
goto help
:runpy
py -3 -B "server.py"
if errorlevel 1 goto help
goto end
:runpython
python -B "server.py"
if errorlevel 1 goto help
goto end
:extract
echo Please extract the whole ZIP first. Keep all files in the same folder.
:help
pause
:end
popd
endlocal
