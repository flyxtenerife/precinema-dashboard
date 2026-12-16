"""Precinema dashboard - runs on the laptop connected to the TV.
Start:  python server.py   (or double-click start.bat)
Then open http://<laptop-ip>:8080 on the tablet.
"""
import ctypes, ctypes.wintypes as wt, glob, hashlib, json, os, subprocess, sys, tempfile, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 8080
SHOT = os.path.join(tempfile.gettempdir(), "precinema_shot.jpg")
VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".m4v", ".ts", ".webm", ".mpg", ".mpeg"}
PLAYER_GUESSES = [
    r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini64.exe",
    r"C:\Program Files (x86)\DAUM\PotPlayer\PotPlayerMini.exe",
    r"C:\Program Files\DAUM\PotPlayer\PotPlayerMini.exe",
]
COLORS = ["#b5452f", "#2f6db5", "#2f9b5b", "#8a3fb5", "#b58a2f", "#2f9bb5", "#b52f6d", "#5b6b2f"]

user32 = ctypes.windll.user32
user32.GetForegroundWindow.restype = wt.HWND

# ---------- config & movie list ----------
def config():
    with open(os.path.join(HERE, "movies.json"), encoding="utf-8") as f:
        return json.load(f)

def player_path(cfg):
    p = cfg.get("player", "auto")
    if p and p != "auto":
        return p
    for g in PLAYER_GUESSES:
        if os.path.exists(g):
            return g
    raise RuntimeError("PotPlayer not found - set \"player\" in movies.json")

def movie_list(cfg):
    movies = [dict(m) for m in cfg.get("movies", [])]
    for folder in cfg.get("folders", []):
        if not os.path.isdir(folder):
            continue  # USB not plugged in
        for path in sorted(glob.glob(os.path.join(folder, "**", "*"), recursive=True)):
            if os.path.splitext(path)[1].lower() in VIDEO_EXT:
                movies.append({"title": os.path.splitext(os.path.basename(path))[0], "file": path})
    for m in movies:
        m.setdefault("color", COLORS[int(hashlib.md5(m["title"].encode()).hexdigest(), 16) % len(COLORS)])
    return movies

# ---------- talking to PotPlayer ----------
def potplayer_window():
    found = []
    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if cls.value in ("PotPlayer", "PotPlayer64") and user32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True
    user32.EnumWindows(cb, 0)
    return found[0] if found else None

def window_title(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value

def tap(vk):
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, 2, 0)  # KEYEVENTF_KEYUP

def focus_player():
    hwnd = potplayer_window()
    if not hwnd:
        return None
    if user32.GetForegroundWindow() != hwnd:
        tap(0x12)  # tapping Alt lets Windows hand focus to another window
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE if minimised
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.15)
    return hwnd

def send_to_player(vk):
    if not focus_player():
        return False
    tap(vk)
    return True

def is_fullscreen(hwnd):
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.right - r.left >= user32.GetSystemMetrics(0) and r.bottom - r.top >= user32.GetSystemMetrics(1)

def make_fullscreen_soon():
    """After a movie opens, make sure PotPlayer fills the TV."""
    for _ in range(60):  # wait up to 30 s for PotPlayer to open the file
        time.sleep(0.5)
        hwnd = potplayer_window()
        if hwnd and window_title(hwnd) not in ("", "PotPlayer"):
            time.sleep(0.8)
            if not is_fullscreen(hwnd):
                send_to_player(0x0D)  # Enter = fullscreen in PotPlayer
            return

def kill_player(cfg):
    subprocess.run(["taskkill", "/IM", os.path.basename(player_path(cfg)), "/F"], capture_output=True)

# Keys PotPlayer understands. Volume uses the Windows volume, so it works even if focus is lost.
ACTIONS = {
    "pause":      lambda: send_to_player(0x20),   # Space
    "back":       lambda: send_to_player(0x25),   # Left arrow  = -5 s
    "forward":    lambda: send_to_player(0x27),   # Right arrow = +5 s
    "fullscreen": lambda: send_to_player(0x0D),   # Enter
    "volup":      lambda: (tap(0xAF), tap(0xAF), True)[2],
    "voldown":    lambda: (tap(0xAE), tap(0xAE), True)[2],
    "mute":       lambda: (tap(0xAD), True)[1],
}

# ---------- self-update from the internet ----------
# Files that get replaced on update. movies.json (local settings) is never touched.
UPDATE_FILES = ["version.txt", "index.html", "manifest.json", "icon.svg", "server.py"]

def local_version():
    try:
        with open(os.path.join(HERE, "version.txt"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return "0"

def check_for_update():
    """If update_url is set, download newer files and restart. Returns a status string."""
    import urllib.request
    base = config().get("update_url", "").rstrip("/")
    if not base:
        return "updates off (no update_url)"
    get = lambda name: urllib.request.urlopen(f"{base}/{name}?t={time.time():.0f}", timeout=20).read()
    remote = get("version.txt").decode().strip()
    if remote == local_version():
        return "up to date (v%s)" % remote
    files = {n: get(n) for n in UPDATE_FILES}          # download everything first...
    for n, data in files.items():                       # ...then swap in, so a failed download changes nothing
        with open(os.path.join(HERE, n + ".new"), "wb") as f:
            f.write(data)
    for n in files:
        os.replace(os.path.join(HERE, n + ".new"), os.path.join(HERE, n))
    print("Updated to v%s - restarting" % remote)
    threading.Timer(1, lambda: os.execv(sys.executable, [sys.executable] + sys.argv)).start()
    return "updated to v%s" % remote

def update_loop():
    while True:
        try:
            print(check_for_update())
        except Exception as e:
            print("update check failed:", e)  # no internet etc. - keep running the current version
        time.sleep(15 * 60)

def take_screenshot():
    ps = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
        "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;"
        "$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
        "$g=[System.Drawing.Graphics]::FromImage($i);"
        "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
        "$s=New-Object System.Drawing.Bitmap $i,640,([int](640*$b.Height/$b.Width));"
        f"$s.Save('{SHOT}',[System.Drawing.Imaging.ImageFormat]::Jpeg)"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=0x08000000, timeout=15)

# ---------- web server ----------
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
            if url.path in ("/manifest.json", "/icon.svg"):
                with open(os.path.join(HERE, url.path[1:]), "rb") as f:
                    return self.send(200, f.read(), "application/manifest+json" if url.path.endswith("json") else "image/svg+xml")
            if url.path == "/api/version":
                return self.send(200, {"version": local_version()})
            if url.path == "/api/update":
                return self.send(200, {"result": check_for_update()})
            if url.path == "/api/movies":
                return self.send(200, [{"id": i, "title": m["title"], "color": m["color"]}
                                       for i, m in enumerate(movie_list(cfg))])
            if url.path == "/api/play":
                movies = movie_list(cfg)
                try:
                    m = movies[int(q["id"][0])]
                except (KeyError, ValueError, IndexError):
                    return self.send(400, {"error": "Unknown movie - reload the page"})
                if not os.path.exists(m["file"]):
                    return self.send(404, {"error": "File not found (is the USB plugged in?): " + m["file"]})
                kill_player(cfg)
                subprocess.Popen([player_path(cfg), m["file"]])
                threading.Thread(target=make_fullscreen_soon, daemon=True).start()
                return self.send(200, {"ok": True, "playing": m["title"]})
            if url.path == "/api/stop":
                kill_player(cfg)
                return self.send(200, {"ok": True})
            if url.path == "/api/key":
                action = ACTIONS.get(q.get("a", [""])[0])
                if not action:
                    return self.send(400, {"error": "unknown action"})
                if not action():
                    return self.send(409, {"error": "Nothing is playing"})
                return self.send(200, {"ok": True})
            if url.path == "/api/status":
                hwnd = potplayer_window()
                t = window_title(hwnd) if hwnd else None
                return self.send(200, {"playing": bool(t), "title": t})
            if url.path == "/api/screen.jpg":
                take_screenshot()
                with open(SHOT, "rb") as f:
                    return self.send(200, f.read(), "image/jpeg")
            self.send(404, {"error": "not found"})
        except Exception as e:
            self.send(500, {"error": str(e)})

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    threading.Thread(target=update_loop, daemon=True).start()
    print(f"Precinema dashboard v{local_version()} running - open http://<this-laptop-ip>:{PORT} on the tablet")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
