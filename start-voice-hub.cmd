@echo off
rem Starts Voice Hub without keeping a console window open.
rem Add --tray to start hidden in the tray:  start-voice-hub.cmd --tray
cd /d "%~dp0"
start "" "%~dp0.venv\Scripts\pythonw.exe" app.py %*
