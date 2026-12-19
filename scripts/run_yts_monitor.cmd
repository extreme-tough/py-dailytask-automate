@echo off
rem Entry point for Task Scheduler. Runs the YTS monitor from the repository root.
cd /d "%~dp0.."
python -m yts_monitor %*
exit /b %ERRORLEVEL%
