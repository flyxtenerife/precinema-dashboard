@echo off
rem Double-click once: the dashboard will then start every time you log in to Windows.
powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\Precinema.lnk'); $s.TargetPath='%~dp0start.bat'; $s.WorkingDirectory='%~dp0'; $s.WindowStyle=7; $s.Save()"
echo Done. The dashboard will start automatically when this laptop logs in.
echo (To undo: delete "Precinema" from the Startup folder - press Win+R and type shell:startup)
pause
