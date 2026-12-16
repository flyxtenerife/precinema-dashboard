@echo off
rem Starts the Precinema dashboard quietly in the background.
cd /d "%~dp0"
start "" pythonw server.py
