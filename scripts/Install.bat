@echo off
cd /d "%~dp0"
"bin\dutchman-export-fusion.exe" install-addin
set "install_status=%errorlevel%"
if not "%install_status%"=="0" echo Installation failed. Close Fusion and try again, or use the terminal steps in README.md.
pause
exit /b %install_status%
