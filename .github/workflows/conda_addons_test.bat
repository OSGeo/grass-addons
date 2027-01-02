@echo off
rem Usage: conda_addons_test.bat ENVIRONMENT PACKAGES ADDONS_SOURCE DESTINATION

set "PATH=%SystemRoot%\System32;%SystemRoot%;%SystemRoot%\System32\Wbem;%SystemRoot%\System32\WindowsPowerShell\v1.0"
call "%CONDA%\condabin\conda.bat" activate %1
if errorlevel 1 exit /b 1

python -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 exit /b 1

call grass --tmp-project XY --exec python "%~dp0windows_addons_test.py" "%~f2" "%~f3" "%~f4"
exit /b %errorlevel%
