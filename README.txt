FlyX Precinema dashboard
========================

INSTALL ON THE CINEMA PC (the one connected to the TV)
1. Copy this folder onto the PC (Desktop is fine).
2. Double-click SETUP.bat and click "Yes" when Windows asks.
   It installs Python, VLC and PotPlayer if missing, opens the firewall for the
   tablet, makes the dashboard start with Windows, starts it, and shows the address.
3. On the tablet (same Wi-Fi): open the address in Chrome, then menu > Add to Home screen.

NEEDED
- The USB stick with the films plugged in (any drive letter works).
- The TV connected as the second screen (the laptop screen stays the first).
- PotPlayer: turn off its automatic update check (it can interrupt a film).

SETTINGS (C:\FlyX Precinema\movies.json)
- "tv_screen": "auto" = second screen. Use 1 or 2 to choose.
- "folders": ["auto"] = every USB stick. Or e.g. ["D:\\Films"].

FILE NAMES ON THE USB
  English.mp4                  English audio, no subtitles (quick start)
  German.mp4                   English audio, German subtitles (same for other languages)
  English - spanish sub.mp4    English audio, Spanish subtitles
  Spanish.mp4                  Spanish audio, no subtitles
  Spanish - english sub.mp4    Spanish audio, English subtitles
  Spanish - spanish.mp4        Spanish audio, Spanish subtitles
  PreHistory A.mp4             idle loop "A" (B, C ... the same)
