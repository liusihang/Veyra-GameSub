@echo off
setlocal
call "%~dp0GameSub.cmd" --db "%~dp0demo\demo.sqlite" replay --file "%~dp0demo\replay.wav"
pause
