@echo off
REM ==========================================================
REM Seerfar 每日运营流水线 — Windows Task Scheduler 调度脚本
REM
REM 用法（在 Windows 任务计划程序里）:
REM   1. 操作 → 创建任务
REM   2. 触发器: 每天 09:00
REM   3. 操作: 启动程序
REM   4. 程序/脚本: C:\Users\yunchen12\Desktop\project2\backend\schedule_daily.bat
REM   5. (可选) "起始于" 填: C:\Users\yunchen12\Desktop\project2\backend
REM
REM 日志会追加到 backend/logs/daily_YYYYMMDD.log
REM ==========================================================

REM 自动定位 backend/ — 这个 .bat 本身就在 backend/ 下，所以 %~dp0 就是路径
set BACKEND=%~dp0
if %BACKEND:~-1%==\ set BACKEND=%BACKEND:~0,-1%

REM Python 可执行路径：优先用环境变量 SEERFAR_PY，否则尝试 conda env，最后回落到 python
if defined SEERFAR_PY (
  set CONDA_PY=%SEERFAR_PY%
) else if exist "%USERPROFILE%\miniconda3\envs\pycharm_project\python.exe" (
  set CONDA_PY=%USERPROFILE%\miniconda3\envs\pycharm_project\python.exe
) else (
  set CONDA_PY=python
)

set LOGDIR=%BACKEND%\logs

if not exist "%LOGDIR%" mkdir "%LOGDIR%"

REM 日志文件名按日期 (YYYYMMDD)
set DATESTR=%date:~0,4%%date:~5,2%%date:~8,2%
set LOGFILE=%LOGDIR%\daily_%DATESTR%.log

echo. >> "%LOGFILE%"
echo ================================================ >> "%LOGFILE%"
echo === %date% %time% === >> "%LOGFILE%"
echo ================================================ >> "%LOGFILE%"

cd /d "%BACKEND%"
"%CONDA_PY%" daily_pipeline.py run --triggered-by cron --pick 5 >> "%LOGFILE%" 2>&1

echo. >> "%LOGFILE%"
echo === 完成 %time% === >> "%LOGFILE%"

exit /b %ERRORLEVEL%
