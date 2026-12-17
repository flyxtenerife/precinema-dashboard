# FlyX Precinema - setup for the PC connected to the TV. Run through SETUP.bat.
$ErrorActionPreference = 'Continue'
$src  = Split-Path -Parent $MyInvocation.MyCommand.Path
$dest = 'C:\FlyX Precinema'
function Step($t) { Write-Host ''; Write-Host "== $t" -ForegroundColor Yellow }

Step '1/6  Installing what the dashboard needs (skipped if already there)'
function Need($name, $test, $id) {
  if (& $test) { Write-Host "  $name - already installed" -ForegroundColor Green; return }
  Write-Host "  $name - installing..."
  winget install --id $id -e --silent --accept-package-agreements --accept-source-agreements | Out-Null
  if (& $test) { Write-Host "  $name - installed" -ForegroundColor Green }
  else { Write-Host "  $name - could not install automatically. Please install it by hand." -ForegroundColor Red }
}
function FindPython {
  $c = @(Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\pythonw.exe","$env:LOCALAPPDATA\Python\*\pythonw.exe",
         'C:\Program Files\Python3*\pythonw.exe' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName)
  $w = Get-Command pythonw.exe -ErrorAction SilentlyContinue | Where-Object { $_.Source -notlike '*WindowsApps*' }
  if ($w) { $c = @($w.Source) + $c }
  return ($c | Select-Object -First 1)
}
Need 'Python'    { [bool](FindPython) } 'Python.Python.3.12'
Need 'VLC'       { (Test-Path 'C:\Program Files\VideoLAN\VLC\vlc.exe') -or (Test-Path 'C:\Program Files (x86)\VideoLAN\VLC\vlc.exe') } 'VideoLAN.VLC'
Need 'PotPlayer' { (Test-Path 'C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe') -or (Test-Path 'C:\Program Files (x86)\DAUM\PotPlayer\PotPlayerMini.exe') } 'Daum.PotPlayer'
$pyw = FindPython

Step "2/6  Copying the dashboard to $dest"
New-Item -ItemType Directory -Force $dest | Out-Null
Get-Process pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Path -and ((Get-CimInstance Win32_Process -Filter "ProcessId=$($_.Id)").CommandLine -like '*server.py*') } | Stop-Process -Force
$keep = Test-Path "$dest\movies.json"
Get-ChildItem $src -File | Where-Object { $_.Name -notin @('SETUP.bat','setup.ps1') -and -not ($keep -and $_.Name -eq 'movies.json') } |
  Copy-Item -Destination $dest -Force
if ($keep) { Write-Host '  kept your existing settings (movies.json)' }
Write-Host '  done' -ForegroundColor Green

Step '3/6  Letting the tablet reach this PC (firewall, port 8080, home network only)'
Remove-NetFirewallRule -DisplayName 'FlyX Precinema dashboard' -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName 'FlyX Precinema dashboard' -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow -Profile Private,Domain | Out-Null
$pub = Get-NetConnectionProfile | Where-Object NetworkCategory -eq 'Public'
if ($pub) { Write-Host "  Note: the Wi-Fi '$($pub.Name)' is set to Public. In Windows Wi-Fi settings, set it to Private so the tablet can connect." -ForegroundColor Yellow }
Write-Host '  done' -ForegroundColor Green

Step '4/6  Starting the dashboard automatically when Windows starts'
$startup = [Environment]::GetFolderPath('Startup')
$sh = (New-Object -ComObject WScript.Shell).CreateShortcut("$startup\FlyX Precinema.lnk")
$sh.TargetPath = $pyw; $sh.Arguments = '"' + "$dest\server.py" + '"'; $sh.WorkingDirectory = $dest; $sh.Save()
Write-Host "  done (shortcut in $startup)" -ForegroundColor Green

Step '5/6  Starting the dashboard now'
Start-Process -FilePath $pyw -ArgumentList ('"' + "$dest\server.py" + '"') -WorkingDirectory $dest
Start-Sleep 5
try { Invoke-WebRequest 'http://127.0.0.1:8080/api/version' -UseBasicParsing -TimeoutSec 5 | Out-Null; Write-Host '  running' -ForegroundColor Green }
catch { Write-Host '  it did not answer yet - restart the PC and try again' -ForegroundColor Red }

Step '6/6  Open this on the tablet (same Wi-Fi):'
Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.PrefixOrigin -in 'Dhcp','Manual' -and $_.IPAddress -notlike '169.*' -and $_.InterfaceAlias -notmatch 'VPN|Nord|Tailscale|vEthernet' } |
  ForEach-Object { Write-Host ("      http://{0}:8080      ({1})" -f $_.IPAddress, $_.InterfaceAlias) -ForegroundColor Cyan }
Write-Host ''
Write-Host 'Then in Chrome on the tablet: menu (3 dots) > Add to Home screen.'
Write-Host 'Remember: plug in the USB stick with the films, and connect the TV as the second screen.'
