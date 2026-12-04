@echo off
setlocal
rem Prediction on a single image without Metashape (uses Metashape's built-in Python).
rem Examples:
rem   predict_image.bat tile.jpg --tile
rem   predict_image.bat frame.jpg --res-mm 40 --only-water
rem   predict_image.bat ortho_crop.tif --res-mm 6 --out results
set "MSPY="
for %%P in ("%ProgramFiles%\Agisoft\Metashape Pro\python\python.exe" "%ProgramFiles%\Agisoft\Metashape Professional\python\python.exe" "%ProgramFiles%\Agisoft\Metashape\python\python.exe") do (
  if not defined MSPY if exist "%%~P" set "MSPY=%%~P"
)
if not defined MSPY set "MSPY=python"
if "%~1"=="" (
  "%MSPY%" "%~dp0tools\predict_image.py" --help
  pause
  exit /b 1
)
"%MSPY%" "%~dp0tools\predict_image.py" %*
pause
