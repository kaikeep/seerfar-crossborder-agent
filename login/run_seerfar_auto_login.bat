@echo off
REM Login to Seerfar and save token to .secrets\
cd /d %~dp0

REM Python: prefer SEERFAR_PY env var, then conda env, then PATH
if defined SEERFAR_PY (
  set PY=%SEERFAR_PY%
) else if exist "%USERPROFILE%\miniconda3\envs\pycharm_project\python.exe" (
  set PY=%USERPROFILE%\miniconda3\envs\pycharm_project\python.exe
) else (
  set PY=python
)

"%PY%" seerfar_auto_login.py
if errorlevel 1 goto end
"%PY%" get_token.py from-state --state seerfar_state.json
:end
pause
