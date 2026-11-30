@echo off
REM Double-click to start the article watcher. Close the window (or press Ctrl+C) to stop it.
title Article watcher
cd /d "%~dp0"
set "PATH=%USERPROFILE%\.local\bin;%PATH%"
uv run python -m article_pipeline.watch %*
echo.
pause
