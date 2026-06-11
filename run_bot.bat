@echo off
cd /d "%~dp0"
echo Framebot - Discord Message Screenshot Tool
echo ==========================================
echo.
echo Commands:
echo   python run.py analyze ^<image^>   - Analyze & crop a screenshot
echo   python run.py bot                - Start Discord bot
echo.
echo Discord bot commands:
echo   !frame [channel] [count]  - Render & crop messages
echo   !crop ^<attachment^>         - Crop an uploaded screenshot
echo   !analyze ^<attachment^>      - Analyze screenshot regions
echo.
if "%1"=="bot" goto bot
if "%1"=="analyze" goto analyze
goto end

:bot
python bot.py
goto end

:analyze
python run.py analyze %2 %3 %4
goto end

:end
pause
