"""FlyX Precinema dashboard - runs on the PC connected to the TV.
Start:  python server.py   (or double-click start.bat)
Then open http://<pc-ip>:8080 on the tablet.

How it plays:
  * VLC loops a PreHistory video in the background (the idle screen).
  * A film opens in PotPlayer, fullscreen on top. VLC keeps looping behind it.
  * When the film ends (or Stop is pressed) PotPlayer closes and the VLC loop resumes.

File names on the USB decide what goes where:
  "English.mp4"                -> English audio, no subtitles   (quick start)
  "German.mp4"                 -> English audio, German subtitles
  "Dutch sub.mp4"              -> English audio, Dutch subtitles
  "English - spanish sub.mp4"  -> English audio, Spanish subtitles
  "Spanish - english sub.mp4"  -> Spanish audio, English subtitles
  "PreHistory A.mp4"           -> idle loop "A"
"""
import base64, ctypes, ctypes.wintypes as wt, glob, json, os, re, subprocess, sys, tempfile, threading, time
import urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8080
SHOT = os.path.join(tempfile.gettempdir(), "precinema_shot.jpg")
VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".m4v", ".ts", ".webm", ".mpg", ".mpeg"}
AUDIO_LANGS = ["English", "Spanish"]          # languages that exist as a soundtrack (the middle button)
POT_GUESSES = [r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe",
               r"C:\Program Files (x86)\DAUM\PotPlayer\PotPlayerMini.exe",
               r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini.exe"]
VLC_GUESSES = [r"C:\Program Files\VideoLAN\VLC\vlc.exe", r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe"]
VLC_HTTP = ("127.0.0.1", 8091, "precinema")    # VLC's remote-control port, only reachable from this PC

user32 = ctypes.windll.user32
try:   # use real screen pixels: with Windows display scaling the TV picture was measured wrongly
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    pass
user32.GetForegroundWindow.restype = wt.HWND
user32.FindWindowW.restype = wt.HWND
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]

# ---------------------------------------------------------------- config
def config():
    with open(os.path.join(HERE, "movies.json"), encoding="utf-8") as f:
        return json.load(f)

def find_exe(value, guesses, name):
    if value and value != "auto":
        return value
    for g in guesses:
        if os.path.exists(g):
            return g
    raise RuntimeError(f"{name} not found - set its path in movies.json")

def potplayer_exe(cfg): return find_exe(cfg.get("player"), POT_GUESSES, "PotPlayer")
def vlc_exe(cfg):       return find_exe(cfg.get("vlc"), VLC_GUESSES, "VLC")

# ---------------------------------------------------------------- which screen is the TV
def monitors():
    """[(left, top, right, bottom, is_primary), ...] for every screen."""
    out = []
    class MI(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]
    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)
    def cb(hmon, hdc, rect, _):
        mi = MI(); mi.cbSize = ctypes.sizeof(MI)
        user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
        r = mi.rcMonitor
        out.append((r.left, r.top, r.right, r.bottom, bool(mi.dwFlags & 1)))
        return True
    user32.EnumDisplayMonitors(None, None, cb, 0)
    return out

def tv_rect():
    """movies.json "tv_screen": "auto" = the screen that isn't the laptop's own (or the only one);
    or a number: 1 = main screen, 2 = second screen..."""
    mons = sorted(monitors(), key=lambda m: not m[4])          # primary first
    choice = config().get("tv_screen", "auto")
    if choice == "auto":
        m = mons[1] if len(mons) > 1 else mons[0]
    else:
        m = mons[min(int(choice), len(mons)) - 1]
    return m[:4]

def on_tv(h):
    r = wt.RECT(); user32.GetWindowRect(h, ctypes.byref(r))
    L, T, R, B = tv_rect()
    cx, cy = (r.left + r.right) // 2, (r.top + r.bottom) // 2
    return L <= cx < R and T <= cy < B

def move_to_tv(h, fill=False):
    L, T, R, B = tv_rect()
    if fill:
        user32.SetWindowPos(h, 0, L, T, R - L, B - T, 0x0004 | 0x0040)
    else:
        user32.SetWindowPos(h, 0, L + 100, T + 100, 0, 0, 0x0001 | 0x0004 | 0x0040)

# ---------------------------------------------------------------- catalog from file names
def classify(name):
    """Return ("film", audio, subs) or ("idle", label, None) for a file name without extension."""
    n = re.sub(r"\s+", " ", name).strip()
    m = re.match(r"(?i)prehistory\s*(.+)$", n)
    if m:
        return ("idle", m.group(1).strip().upper(), None)
    m = re.match(r"(?i)(.+?)\s*-\s*(.+?)(\s+subs?)?$", n)          # "English - spanish sub"
    if m:
        return ("film", m.group(1).title(), m.group(2).title())
    m = re.match(r"(?i)(.+?)\s+subs?$", n)                           # "Dutch sub"
    if m:
        return ("film", "English", m.group(1).title())
    if n.title() in AUDIO_LANGS:                                      # "English", "Spanish"
        return ("film", n.title(), None)
    return ("film", "English", n.title())                            # "German" = English audio + German subs

_catalog_cache = {"at": 0, "data": None}

def video_folders(cfg):
    """movies.json "folders": ["auto"] = every USB stick / removable drive that is plugged in."""
    out = []
    for f in cfg.get("folders", ["auto"]):
        if f == "auto":
            for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
                root = letter + ":\\"
                if ctypes.windll.kernel32.GetDriveTypeW(root) == 2:      # 2 = removable (USB stick)
                    out.append(root)
        else:
            out.append(f)
    return out

def catalog(cfg, fresh=False):
    if not fresh and time.time() - _catalog_cache["at"] < 5:
        return _catalog_cache["data"]
    files = []
    for folder in video_folders(cfg):
        if os.path.isdir(folder):
            for p in sorted(glob.glob(os.path.join(folder, "**", "*"), recursive=True)):
                if os.path.splitext(p)[1].lower() in VIDEO_EXT:
                    files.append(p)
    items, audios, idle, subs = [], {}, {}, set()
    for p in files:
        kind, a, s = classify(os.path.splitext(os.path.basename(p))[0])
        item = {"id": len(items), "file": p, "kind": kind}
        if kind == "idle":
            item["label"] = a
            item["title"] = "PreHistory " + a
            idle[a] = item["id"]
        else:
            item.update(audio=a, subs=s,
                        title=f"{a} audio" + (f" · {s} subtitles" if s else " · no subtitles"))
            entry = audios.setdefault(a, {"none": None, "subs": {}})
            if s:
                entry["subs"][s] = item["id"]
                subs.add(s)
            else:
                entry["none"] = item["id"]
        items.append(item)
    # "Subtitles/<Language>.srt" next to the films: that flag plays the clean film with that file,
    # for every audio language that has a film without burned-in subtitles
    clean = {a: items[e["none"]]["file"] for a, e in audios.items() if e["none"] is not None}
    for folder in video_folders(cfg):
        for srt in sorted(glob.glob(os.path.join(folder, "Subtitles", "*.srt"))):
            s = os.path.splitext(os.path.basename(srt))[0].strip().title()
            for audio, film in clean.items():
                item = {"id": len(items), "file": film, "srt": srt, "kind": "film", "audio": audio, "subs": s,
                        "title": f"{audio} audio · {s} subtitles"}
                audios[audio]["subs"][s] = item["id"]
                subs.add(s)
                items.append(item)
    order = [a for a in AUDIO_LANGS if a in audios] + sorted(a for a in audios if a not in AUDIO_LANGS)
    first = [s for s in ("English", "Spanish") if s in subs]
    data = {"items": items,
            "audios": [{"name": a, **audios[a]} for a in order],
            "subLanguages": first + sorted(subs - set(first)),
            "idle": [{"label": k, "id": idle[k]} for k in sorted(idle)],
            "usb": bool(files)}
    _catalog_cache.update(at=time.time(), data=data)
    return data

# ---------------------------------------------------------------- VLC (idle loop)
state = {"film": None, "idle": None, "vlc": None, "film_started": 0}
lock = threading.Lock()

def vlc_cmd(query):
    host, port, pw = VLC_HTTP
    req = urllib.request.Request(f"http://{host}:{port}/requests/status.json?{query}")
    req.add_header("Authorization", "Basic " + base64.b64encode(f":{pw}".encode()).decode())
    return json.loads(urllib.request.urlopen(req, timeout=3).read())

def kill_leftover_loops():
    """Close loop players left over from an earlier run. Only ours (they carry our password), never yours."""
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='vlc.exe'\" | Where-Object CommandLine -match "
          f"'http-password={VLC_HTTP[2]}' | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force }}")
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=0x08000000, timeout=20)
    except Exception:
        pass

def start_idle(cfg, item):
    stop_idle()
    host, port, pw = VLC_HTTP
    L, T, R, B = tv_rect()
    state["vlc"] = subprocess.Popen([
        vlc_exe(cfg), item["file"], "--loop", "--input-repeat=65535",
        "--intf=dummy", "--dummy-quiet",                  # no menus, no cone: just the picture
        "--no-video-deco", "--no-embedded-video", f"--video-x={L + 1}", f"--video-y={T + 1}",
        "--no-video-title-show", "--no-one-instance", "--no-qt-privacy-ask",
        "--extraintf=http", f"--http-host={host}", f"--http-port={port}", f"--http-password={pw}"])
    state["idle"] = item
    state["idle_started"] = time.time()
    if not state["film"]:
        threading.Thread(target=bring_vlc_front, args=(state["vlc"].pid,), daemon=True).start()

def vlc_windows(pid):
    out = []
    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        p = wt.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(h):
            out.append(h)
        return True
    user32.EnumWindows(cb, 0)
    return out

def vlc_fullscreen_on_tv(pid):
    """True when a VLC window covers the whole TV screen."""
    L, T, R, B = tv_rect()
    for h in vlc_windows(pid):
        r = wt.RECT(); user32.GetWindowRect(h, ctypes.byref(r))
        if r.left <= L and r.top <= T and r.right >= R and r.bottom >= B:
            return True
    return False

def fill_tv_with_loop(pid):
    """Stretch the loop's borderless window over the whole TV."""
    for h in vlc_windows(pid):
        user32.ShowWindow(h, 9)
        move_to_tv(h, fill=True)

def bring_vlc_front(pid):
    """Put the idle loop over the whole TV and in front (unless a film is on)."""
    for _ in range(30):                                   # wait for the picture window
        time.sleep(0.5)
        if vlc_windows(pid):
            break
    fill_tv_with_loop(pid)
    time.sleep(1.5)
    try:                                                  # VLC's own fullscreen survives every repeat of the loop
        if not vlc_cmd("").get("fullscreen"):
            vlc_cmd("command=fullscreen")
    except Exception as e:
        print("loop fullscreen:", e)
    time.sleep(0.8)
    if not vlc_fullscreen_on_tv(pid):
        fill_tv_with_loop(pid)
    if not state["film"]:
        tap(0x12)
        for h in vlc_windows(pid):   # briefly "always on top", then normal again: Windows can't refuse this
            user32.SetWindowPos(h, -1, 0, 0, 0, 0, 0x0003 | 0x0040)
            user32.SetWindowPos(h, -2, 0, 0, 0, 0, 0x0003 | 0x0040)
            user32.SetForegroundWindow(h)
    else:
        threading.Timer(0.5, focus_player).start()

def stop_idle():
    p = state.get("vlc")
    if p and p.poll() is None:
        p.kill()
    state["vlc"] = None
    state["idle"] = None

def idle_pause(pause):
    if state.get("vlc") and state["vlc"].poll() is None:
        try:
            vlc_cmd("command=" + ("pl_forcepause" if pause else "pl_forceresume"))
        except Exception:
            pass

# ---------------------------------------------------------------- PotPlayer (films)
POT_TOTAL, POT_CUR, POT_SEEK, POT_STATUS = 0x5002, 0x5004, 0x5005, 0x5006

def pot_window():
    for cls in ("PotPlayer64", "PotPlayer"):
        h = user32.FindWindowW(cls, None)
        if h:
            return h
    return None

def pot(cmd, val=0):
    h = pot_window()
    return user32.SendMessageW(h, 0x400, cmd, val) if h else None

def window_title(h):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(h, buf, 512)
    return buf.value

def tap(vk):
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, 2, 0)

def focus_player():
    h = pot_window()
    if not h:
        return None
    if user32.GetForegroundWindow() != h:
        tap(0x12)
        user32.ShowWindow(h, 9)
        user32.SetForegroundWindow(h)
        time.sleep(0.15)
    return h

def send_to_player(vk):
    if not focus_player():
        return False
    tap(vk)
    return True

def is_fullscreen(h):
    r = wt.RECT()
    user32.GetWindowRect(h, ctypes.byref(r))
    return r.right - r.left >= user32.GetSystemMetrics(0) and r.bottom - r.top >= user32.GetSystemMetrics(1)

def kill_film(cfg):
    subprocess.run(["taskkill", "/IM", os.path.basename(potplayer_exe(cfg)), "/F"], capture_output=True)
    state["film"] = None

POT_SET_STATUS = 0x5007     # lParam 1 = pause, 2 = play

user32.GetWindowLongW.restype = ctypes.c_long
def set_invisible(h, hide):
    """Fade a window to fully transparent (hide=True) or back to normal."""
    GWL_EXSTYLE, WS_EX_LAYERED = -20, 0x80000
    ex = user32.GetWindowLongW(h, GWL_EXSTYLE)
    if hide:
        user32.SetWindowLongW(h, GWL_EXSTYLE, ex | WS_EX_LAYERED)
        user32.SetLayeredWindowAttributes(h, 0, 0, 2)
    else:
        user32.SetLayeredWindowAttributes(h, 0, 255, 2)
        user32.SetWindowLongW(h, GWL_EXSTYLE, ex & ~WS_EX_LAYERED)

def process_windows(pid):
    out = []
    if not pid:
        return out
    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h, _):
        p = wt.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid:
            out.append(h)
        return True
    user32.EnumWindows(cb, 0)
    return out

def primary_rect():
    m = next(m for m in monitors() if m[4])
    return m[:4]

def start_film(cfg, item):
    kill_film(cfg)
    args = [potplayer_exe(cfg), item["file"]] + ([f"/sub={item['srt']}"] if item.get("srt") else [])
    state["pot_pid"] = subprocess.Popen(args).pid
    state["film"] = item
    state["film_started"] = time.time()
    state["warming"] = True
    threading.Thread(target=warm_start, daemon=True).start()

def warm_start():
    """PotPlayer starts invisible on the laptop screen. Once the first frames are decoded it is paused,
    rewound and made fullscreen (still invisible), then the finished picture is dropped onto the TV
    in one move and played - the TV never shows it starting up."""
    try:
        L, T, R, B = primary_rect()
        t0 = time.time()
        h = None
        while time.time() - t0 < 30:                     # 1. invisible, on the laptop screen, while it loads
            for w in process_windows(state.get("pot_pid")) + ([pot_window()] if pot_window() else []):
                set_invisible(w, True)                   #    re-applied every tick: PotPlayer fades its splash itself
                if user32.IsWindowVisible(w) and on_tv(w):
                    user32.SetWindowPos(w, 0, L + 80, T + 80, 0, 0, 0x0001 | 0x0004 | 0x0010)
            h = pot_window()
            if h and (pot(POT_CUR) or 0) > 0 and (pot(POT_TOTAL) or 0) > 0:
                break
            time.sleep(0.02)
        if not h:
            return
        pot(POT_SET_STATUS, 1)                           # 2. first frames are there: pause, rewind
        pot(POT_SEEK, 0)
        set_invisible(h, True)
        if on_tv(h):
            if is_fullscreen(h):
                send_to_player(0x0D); time.sleep(0.3)
            user32.SetWindowPos(h, 0, L + 80, T + 80, 0, 0, 0x0001 | 0x0004 | 0x0010)
            time.sleep(0.15)
        if not is_fullscreen(h):                         # 3. fullscreen on the laptop screen (invisible)
            send_to_player(0x0D)
        for _ in range(30):
            if is_fullscreen(h):
                break
            time.sleep(0.05)
        time.sleep(0.2)
        move_to_tv(h, fill=True)                         # 4. drop the finished picture onto the TV
        time.sleep(0.25)
        if not (on_tv(h) and is_fullscreen(h)):          #    (fallback: the old way)
            send_to_player(0x0D); time.sleep(0.3)
            move_to_tv(h); time.sleep(0.2)
            send_to_player(0x0D); time.sleep(0.35)
        set_invisible(h, False)
        pot(POT_SET_STATUS, 2)                           # 5. play
    except Exception as e:
        print("warm start:", e)
        h = pot_window()
        if h:
            set_invisible(h, False)
    finally:
        state["warming"] = False
        state["film_started"] = time.time()

def end_film():
    """Film finished or stopped: close PotPlayer, the VLC loop behind it carries on."""
    kill_film(config())
    if state.get("vlc"):
        threading.Thread(target=bring_vlc_front, args=(state["vlc"].pid,), daemon=True).start()

def watcher():
    """Closes PotPlayer when the film reaches its end (so the idle loop shows again)."""
    n = 0
    while True:
        time.sleep(1)
        n += 1
        if n % 10 == 0:
            try:
                thumb_from_tv()
            except Exception as e:
                print("tv thumb:", e)
        try:   # keep the loop covering the TV, whatever Windows or VLC did to its window
            p = state.get("vlc")
            if (p and p.poll() is None and not state["film"] and time.time() - state.get("idle_started", 0) > 6
                    and not vlc_fullscreen_on_tv(p.pid)):
                fill_tv_with_loop(p.pid)
        except Exception as e:
            print("loop placement:", e)
        try:
            with lock:
                if not state["film"] or state.get("warming") or time.time() - state["film_started"] < 5:
                    continue
                h = pot_window()
                total, cur = pot(POT_TOTAL) or 0, pot(POT_CUR) or 0
                fname = os.path.basename(state["film"]["file"])
                title = window_title(h) if h else ""
                jumped = title not in ("", "PotPlayer") and fname not in title   # moved on to the next file
                ended = (not h or (total > 0 and cur >= total - 1500) or jumped)
                if ended:
                    end_film()
        except Exception as e:
            print("watcher:", e)

ACTIONS = {
    "pause":   lambda: send_to_player(0x20),
    "back":    lambda: pot_seek(-10000),
    "forward": lambda: pot_seek(+10000),
    "volup":   lambda: (tap(0xAF), tap(0xAF), True)[2],
    "voldown": lambda: (tap(0xAE), tap(0xAE), True)[2],
    "mute":    lambda: (tap(0xAD), True)[1],
}

def pot_seek(delta):
    if not pot_window():
        return False
    pot(POT_SEEK, max(0, (pot(POT_CUR) or 0) + delta))
    return True

def status():
    film = state["film"]
    out = {"film": None, "idle": state["idle"]["label"] if state["idle"] else None}
    if film:
        total, cur = pot(POT_TOTAL) or 0, pot(POT_CUR) or 0
        out["film"] = {"title": film["title"], "audio": film["audio"], "subs": film["subs"],
                       "position": cur, "duration": total, "paused": pot(POT_STATUS) == 1}
    return out

def take_screenshot():
    L, T, R, B = tv_rect()
    ps = ("Add-Type -Name D -Namespace W -MemberDefinition '[DllImport(\"user32.dll\")] public static extern bool SetProcessDpiAwarenessContext(IntPtr c);';"
          "[void][W.D]::SetProcessDpiAwarenessContext([IntPtr](-4));"
          "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
          f"$b=New-Object System.Drawing.Rectangle {L},{T},{R - L},{B - T};"
          "$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
          "$g=[System.Drawing.Graphics]::FromImage($i);"
          "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
          "$s=New-Object System.Drawing.Bitmap $i,800,([int](800*$b.Height/$b.Width));"
          f"$s.Save('{SHOT}',[System.Drawing.Imaging.ImageFormat]::Jpeg)")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=0x08000000, timeout=15)

# ---------------------------------------------------------------- PreHistory thumbnails
THUMBS = os.path.join(tempfile.gettempdir(), "precinema_thumbs")
_thumb_lock = threading.Lock()

def thumb_path(item):
    st = os.stat(item["file"])
    key = re.sub(r"\W", "_", os.path.basename(item["file"])) + f"_{st.st_size}"
    return key, os.path.join(THUMBS, key + ".jpg")

def cached_thumb(item):
    try:
        out = thumb_path(item)[1]
    except OSError:
        return None
    return out if os.path.exists(out) else None

def thumbnail(cfg, item):
    """A still frame from the video, made once with VLC in the background, then cached."""
    key, out = thumb_path(item)
    if os.path.exists(out):
        return out
    with _thumb_lock:
        os.makedirs(THUMBS, exist_ok=True)
        p = subprocess.Popen([vlc_exe(cfg), item["file"], "--intf=dummy", "--dummy-quiet", "--vout=dummy",
                              "--no-audio", "--no-one-instance", "--video-filter=scene", "--scene-format=jpg",
                              "--scene-width=480", "--scene-height=270", "--scene-ratio=1000", "--scene-replace",
                              "--scene-prefix=" + key, "--scene-path=" + THUMBS,
                              "--start-time=8", "--stop-time=9", "vlc://quit"],
                             creationflags=0x08000000)
        for _ in range(40):
            time.sleep(0.5)
            if os.path.exists(out) and os.path.getsize(out) > 0:
                time.sleep(0.3)
                break
        p.kill()
    return out if os.path.exists(out) else None

def thumb_from_tv():
    """Fallback: while a loop is on the TV (and no film), keep a snapshot of the TV as its picture."""
    item = state["idle"]
    if not item or state["film"] or cached_thumb(item):
        return
    if time.time() - state.get("idle_started", 0) < 6:
        return
    take_screenshot()
    os.makedirs(THUMBS, exist_ok=True)
    import shutil
    shutil.copy(SHOT, thumb_path(item)[1])

def make_thumbnails():
    cfg = config()
    c = catalog(cfg, fresh=True)
    for x in c["idle"]:
        try:
            thumbnail(cfg, c["items"][x["id"]])
        except Exception as e:
            print("thumbnail:", e)

# ---------------------------------------------------------------- self-update
DEFAULT_UPDATE_URL = "https://raw.githubusercontent.com/flyxtenerife/precinema-dashboard/main"
UPDATE_FILES = ["version.txt", "index.html", "manifest.json", "icon.svg", "logo.png", "server.py", "SETUP.bat", "setup.ps1", "README.txt"]

def local_version():
    try:
        with open(os.path.join(HERE, "version.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "0"

def restart():
    """Start the new version. (os.execv is not used: on Windows it breaks on folders with spaces.)"""
    stop_idle()                                   # the new copy starts its own loop
    if not os.environ.get("PRECINEMA_LOOP"):      # the autostart window restarts us by itself
        subprocess.Popen([sys.executable] + sys.argv)
    os._exit(0)

def check_for_update():
    base = (config().get("update_url") or DEFAULT_UPDATE_URL).rstrip("/")
    if not base:
        return "updates off (no update_url)"
    get = lambda n: urllib.request.urlopen(f"{base}/{n}?t={time.time():.0f}", timeout=20).read()
    remote = get("version.txt").decode().strip()
    if remote == local_version():
        return "up to date (v%s)" % remote
    if state["film"]:
        return "update v%s waits until the film ends" % remote
    files = {n: get(n) for n in UPDATE_FILES}
    for n, data in files.items():
        with open(os.path.join(HERE, n + ".new"), "wb") as f:
            f.write(data)
    for n in files:
        os.replace(os.path.join(HERE, n + ".new"), os.path.join(HERE, n))
    threading.Timer(1, restart).start()
    return "updated to v%s" % remote

def update_loop():
    while True:
        try:
            print(check_for_update())
        except Exception as e:
            print("update check failed:", e)
        time.sleep(15 * 60)

# ---------------------------------------------------------------- web server
class Handler(BaseHTTPRequestHandler):
    def send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        try:
            cfg = config()
            if url.path == "/":
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    return self.send(200, f.read(), "text/html; charset=utf-8")
            if url.path in ("/manifest.json", "/icon.svg", "/logo.png"):
                types = {"json": "application/manifest+json", "svg": "image/svg+xml", "png": "image/png"}
                with open(os.path.join(HERE, url.path[1:]), "rb") as f:
                    return self.send(200, f.read(), types[url.path.rsplit(".", 1)[1]])
            if url.path == "/api/thumb":
                items = catalog(cfg)["items"]
                t = cached_thumb(items[int(q["id"][0])])
                if not t:
                    return self.send(404, {"error": "no thumbnail yet"})
                with open(t, "rb") as f:
                    return self.send(200, f.read(), "image/jpeg")
            if url.path == "/api/version":
                return self.send(200, {"version": local_version()})
            if url.path == "/api/update":
                return self.send(200, {"result": check_for_update()})
            if url.path == "/api/catalog":
                c = catalog(cfg, fresh="fresh" in q)
                return self.send(200, {k: v for k, v in c.items() if k != "items"} |
                                 {"titles": {i["id"]: i["title"] for i in c["items"]}})
            if url.path == "/api/play":
                items = catalog(cfg)["items"]
                try:
                    item = items[int(q["id"][0])]
                except (KeyError, ValueError, IndexError):
                    return self.send(400, {"error": "Unknown video - reload the page"})
                if not os.path.exists(item["file"]):
                    return self.send(404, {"error": "File not found - is the USB plugged in?"})
                with lock:
                    if item["kind"] == "idle":
                        start_idle(cfg, item)
                        if state["film"]:   # keep the film in front of the new loop
                            threading.Timer(2.5, focus_player).start()
                    else:
                        start_film(cfg, item)
                return self.send(200, {"ok": True, "title": item["title"]})
            if url.path == "/api/stop":
                with lock:
                    end_film()
                return self.send(200, {"ok": True})
            if url.path == "/api/screens":
                mons = sorted(monitors(), key=lambda m: not m[4])
                tv = tv_rect()
                return self.send(200, {"choice": str(cfg.get("tv_screen", "auto")),
                    "screens": [{"n": i + 1, "w": m[2] - m[0], "h": m[3] - m[1], "main": m[4], "tv": m[:4] == tv}
                                for i, m in enumerate(mons)]})
            if url.path == "/api/tvscreen":
                choice = q["n"][0]
                with open(os.path.join(HERE, "movies.json"), encoding="utf-8") as f:
                    c = json.load(f)
                c["tv_screen"] = choice if choice == "auto" else int(choice)
                with open(os.path.join(HERE, "movies.json"), "w", encoding="utf-8") as f:
                    json.dump(c, f, indent=2)
                if state.get("vlc"):
                    threading.Thread(target=bring_vlc_front, args=(state["vlc"].pid,), daemon=True).start()
                h = pot_window()
                if h and not on_tv(h):                    # a film is on: move it too
                    def move_film():
                        if is_fullscreen(h):
                            send_to_player(0x0D); time.sleep(0.4)
                        move_to_tv(h); time.sleep(0.3); send_to_player(0x0D)
                    threading.Thread(target=move_film, daemon=True).start()
                return self.send(200, {"ok": True})
            if url.path == "/api/seek":
                if not pot_window():
                    return self.send(409, {"error": "No film is playing"})
                pot(POT_SEEK, max(0, int(float(q["ms"][0]))))
                return self.send(200, {"ok": True})
            if url.path == "/api/key":
                action = ACTIONS.get(q.get("a", [""])[0])
                if not action:
                    return self.send(400, {"error": "unknown action"})
                if not action():
                    return self.send(409, {"error": "No film is playing"})
                return self.send(200, {"ok": True})
            if url.path == "/api/status":
                return self.send(200, status())
            if url.path == "/api/screen.jpg":
                take_screenshot()
                with open(SHOT, "rb") as f:
                    return self.send(200, f.read(), "image/jpeg")
            self.send(404, {"error": "not found"})
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass  # the tablet stopped waiting (e.g. a newer screenshot was requested)
        except Exception as e:
            self.send(500, {"error": str(e)})

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    cfg = config()
    idle = catalog(cfg, fresh=True)["idle"]
    kill_leftover_loops()
    if idle and cfg.get("idle_on_start", True):          # start the idle loop straight away
        start_idle(cfg, catalog(cfg)["items"][idle[0]["id"]])
    threading.Thread(target=watcher, daemon=True).start()
    threading.Thread(target=make_thumbnails, daemon=True).start()
    threading.Thread(target=update_loop, daemon=True).start()
    print(f"FlyX Precinema v{local_version()} running - open http://<this-pc-ip>:{PORT} on the tablet")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
