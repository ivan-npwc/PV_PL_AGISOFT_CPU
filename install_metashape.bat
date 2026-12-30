@echo off
setlocal
cd /d "%~dp0"
rem Installs numpy, onnxruntime, opencv into Metashape's built-in Python
rem and registers the seal plugins Build, 2D, 3D and Scale (loader in the Metashape autostart scripts folder).
rem If Metashape is in Program Files: right click - Run as administrator.
set "MSPY="
for %%P in ("%ProgramFiles%\Agisoft\Metashape Pro\python\python.exe" "%ProgramFiles%\Agisoft\Metashape Professional\python\python.exe" "%ProgramFiles%\Agisoft\Metashape\python\python.exe") do (
  if not defined MSPY if exist "%%~P" set "MSPY=%%~P"
)
if not defined MSPY (
  echo Metashape Pro python.exe not found in Program Files\Agisoft.
  echo Edit this file: set MSPY to the full path of Metashape's python.exe
  pause
  exit /b 1
)
echo Metashape Python: %MSPY%
"%MSPY%" -c "import sys; print('Python', sys.version)"
"%MSPY%" -m pip install numpy onnxruntime opencv-python-headless
if errorlevel 1 (
  echo.
  echo pip failed. Run this file as administrator: right click - Run as administrator.
  pause
  exit /b 1
)
"%MSPY%" "%~dp0metashape_plugin\install_plugin.py"
if errorlevel 1 (
  pause
  exit /b 1
)
"%MSPY%" "%~dp0tools\selfcheck.py"
echo.
echo Done. Restart Metashape: menu "Seals" will appear with four tools: Build, 2D, 3D and Scale.
pause
