"""
Employee Activity Monitor - desktop agent (Windows and macOS).

Records the active application, window title and idle time, and optionally a
screenshot every few minutes, and sends them to the monitoring server.
It does NOT record keystrokes, typed text, passwords or file contents.

    agent.py / ActivityMonitorAgent.exe      run (asks to register on first start)
    --register                               register this computer again
    --console                                register in the console instead of a window
    --no-tray                                run without the tray icon
    --no-startup                             don't start automatically at login
    --uninstall                              remove auto-start and this computer's registration
"""
import argparse
import ctypes
import getpass
import io
import json
import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
if IS_WIN:
    import ctypes.wintypes as wt
    import psutil

VERSION = "1.0.0"
APP_NAME = "Activity Monitor"
FROZEN = getattr(sys, "frozen", False)
PROGRAM_DIR = Path(sys.executable).parent if FROZEN else Path(__file__).resolve().parent

if IS_MAC:
    DATA_DIR = Path.home() / "Library" / "Application Support" / "ActivityMonitor"
else:
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "ActivityMonitor"
CONFIG_FILE = DATA_DIR / "config.json"
QUEUE_FILE = DATA_DIR / "queue.json"
LOG_FILE = DATA_DIR / "agent.log"
# For HTTPS with a self-signed certificate, put the server's cert.pem next to the agent as server_cert.pem.
# On a Mac the program is inside the .app bundle, so the file goes into the data folder instead.
CERT_FILE = (DATA_DIR if IS_MAC else PROGRAM_DIR) / "server_cert.pem"

SAMPLE_SEC = 5          # how often the active window is checked
FLUSH_SEC = 60          # how often data is sent to the server
MAX_QUEUE = 20_000      # offline buffer cap (segments)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "ActivityMonitorAgent"
MAC_LABEL = "com.activitymonitor.agent"
MAC_PLIST = Path.home() / "Library" / "LaunchAgents" / f"{MAC_LABEL}.plist"
TRAY_WHERE = "the icon in the menu bar at the top of the screen" if IS_MAC else "icon near the clock"

DEFAULT_SETTINGS = {"screenshots_enabled": False, "screenshot_interval_min": 10, "idle_threshold_sec": 180}

NOTICE = (
    "Your company monitors work activity on this computer.\n\n"
    "Recorded: the active application, window title (e.g. website or document name), "
    "idle time{shots}.\n"
    "NOT recorded: keystrokes, typed text, passwords, messages or file contents.\n\n"
    "You can see your own activity on the company dashboard."
)

log = logging.getLogger("agent")

# ------------------------------------------------------------------ platform: Windows

if IS_WIN:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetTickCount.restype = wt.DWORD
    kernel32.CreateMutexW.restype = wt.HANDLE
    user32.GetForegroundWindow.restype = wt.HWND

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]

    def idle_seconds() -> float:
        """Seconds since the last keyboard/mouse input (not what was typed)."""
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0

    def foreground_window() -> tuple[str, str]:
        """(process name, window title) of the window in front, or ('', '') if none."""
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return "", ""
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            name = psutil.Process(pid.value).name()
        except (psutil.Error, ValueError):
            name = "unknown"
        return name, buf.value

    def message_box(text: str, title: str = APP_NAME, error: bool = False) -> None:
        user32.MessageBoxW(None, text, title, 0x10 if error else 0x40)

    _mutex = None

    def already_running() -> bool:
        """One agent per Windows user session."""
        global _mutex
        _mutex = kernel32.CreateMutexW(None, False, "Local\\ActivityMonitorAgent")
        return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS

# ------------------------------------------------------------------ platform: macOS

elif IS_MAC:
    import subprocess

    _cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    _cg.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
    _cg.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]

    def idle_seconds() -> float:
        """Seconds since the last keyboard/mouse input (combined session state, any input event)."""
        return float(_cg.CGEventSourceSecondsSinceLastEventType(0, 0xFFFFFFFF))

    def foreground_window() -> tuple[str, str]:
        """(app name, window title) of the frontmost normal window.

        Window titles need the "Screen Recording" permission (System Settings > Privacy & Security);
        without it the app name is still recorded and the title is empty.
        """
        import Quartz
        session = Quartz.CGSessionCopyCurrentDictionary() or {}
        if session.get("CGSSessionScreenIsLocked"):
            return "loginwindow", ""   # lock screen = idle
        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
            owner = str(w.get("kCGWindowOwnerName") or "")
            if w.get("kCGWindowLayer", 0) != 0 or not owner or owner in ("Window Server", "Dock"):
                continue
            bounds = w.get("kCGWindowBounds") or {}
            if bounds.get("Width", 0) < 50 or bounds.get("Height", 0) < 50:
                continue  # tiny helper windows
            return owner, str(w.get("kCGWindowName") or "")
        return "", ""

    def message_box(text: str, title: str = APP_NAME, error: bool = False) -> None:
        esc = lambda v: v.replace("\\", "\\\\").replace('"', '\\"')
        icon = "stop" if error else "note"
        subprocess.run(["osascript", "-e", f'display dialog "{esc(text)}" with title "{esc(title)}" '
                        f'buttons {{"OK"}} default button 1 with icon {icon}'], capture_output=True)

    def request_screen_permission() -> None:
        """Ask once for Screen Recording (needed for window titles and screenshots on macOS 10.15+)."""
        try:
            import Quartz
            if not Quartz.CGPreflightScreenCaptureAccess():
                log.info("Asking for Screen Recording permission")
                Quartz.CGRequestScreenCaptureAccess()
        except Exception as e:  # older macOS / pyobjc: the prompt appears on the first screenshot instead
            log.warning("Could not check Screen Recording permission: %s", e)

    _lock_file = None

    def already_running() -> bool:
        """One agent per macOS user (exclusive lock on a file in the data folder)."""
        import fcntl
        global _lock_file
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _lock_file = open(DATA_DIR / "agent.lock", "w")
        try:
            fcntl.flock(_lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except OSError:
            return True

else:
    raise SystemExit("This agent supports Windows and macOS only.")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ------------------------------------------------------------------ auto-start

def startup_command() -> str:
    if FROZEN:
        return f'"{sys.executable}"'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    return f'"{exe}" "{Path(__file__).resolve()}"'


def set_startup(enabled: bool) -> None:
    if IS_MAC:
        return set_startup_mac(enabled)
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, startup_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass


def set_startup_mac(enabled: bool) -> None:
    """Start at login via a per-user LaunchAgent (~/Library/LaunchAgents)."""
    import plistlib
    if not enabled:
        MAC_PLIST.unlink(missing_ok=True)
        return
    args = [sys.executable] if FROZEN else [sys.executable, str(Path(__file__).resolve())]
    MAC_PLIST.parent.mkdir(parents=True, exist_ok=True)
    with open(MAC_PLIST, "wb") as f:
        plistlib.dump({"Label": MAC_LABEL, "ProgramArguments": args, "RunAtLoad": True,
                       "ProcessType": "Interactive", "LimitLoadToSessionType": "Aqua"}, f)


# ------------------------------------------------------------------ tracking

class Tracker:
    """Turns 5-second samples into continuous segments of (app, title, idle)."""

    def __init__(self, idle_threshold: int, sample_sec: float = SAMPLE_SEC):
        self.idle_threshold = idle_threshold
        self.sample_sec = sample_sec
        self.current: dict | None = None
        self.done: list[dict] = []
        self.last_state = {"app": None, "title": None, "idle": False}
        self.lock = threading.Lock()

    def _close(self, end: datetime) -> None:
        cur = self.current
        if cur:
            cur["end"] = max(end, cur["start"])
            if (cur["end"] - cur["start"]).total_seconds() >= 1:
                self.done.append(cur)
        self.current = None

    def _open(self, app: str, title: str, idle: bool, start: datetime, end: datetime | None = None) -> None:
        self.current = {"app": app, "title": title, "idle": idle, "start": start, "end": end or start}

    def sample(self) -> None:
        app, title = foreground_window()
        idle_for = idle_seconds()
        with self.lock:
            self._record(utcnow(), app, title, idle_for)

    def _record(self, now: datetime, app: str, title: str, idle_for: float) -> None:
        idle = idle_for >= self.idle_threshold
        if not app or app.lower() in ("lockapp.exe", "loginwindow"):   # no window / lock screen
            idle = True
        if idle:
            app, title = "Idle", ""
        self.last_state = {"app": app, "title": title, "idle": idle}

        cur = self.current
        gap_too_big = cur is not None and (now - cur["end"]).total_seconds() > self.sample_sec * 4  # sleep/hibernate
        if cur and not gap_too_big and (cur["app"], cur["title"], cur["idle"]) == (app, title, idle):
            cur["end"] = now
            return

        if gap_too_big:
            self._close(cur["end"])
            self._open(app, title, idle, now)
            return

        # State changed. When going idle, the idle period really began `idle_for` seconds ago.
        boundary = now
        if cur and idle and not cur["idle"]:
            boundary = max(cur["start"], now - timedelta(seconds=idle_for))
        self._close(boundary)
        self._open(app, title, idle, boundary, end=now)  # last observed at `now`, even when back-dated

    def drain(self) -> list[dict]:
        """Return finished segments; the open segment is split at 'now' so data is never older than a flush."""
        with self.lock:
            now = utcnow()
            if self.current:
                c = self.current
                self._close(max(now, c["end"]) if (now - c["end"]).total_seconds() <= self.sample_sec * 4 else c["end"])
                self._open(c["app"], c["title"], c["idle"], now)
            out, self.done = self.done, []
        return [
            {"app": s["app"], "title": s["title"], "idle": s["idle"],
             "start": s["start"].isoformat(), "end": s["end"].isoformat()}
            for s in out
        ]


# ------------------------------------------------------------------ persistence

def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def tls_verify():
    return str(CERT_FILE) if CERT_FILE.exists() else True


# ------------------------------------------------------------------ registration

class RegistrationError(Exception):
    pass


def api_register(server: str, email: str, password: str) -> dict:
    server = server.strip().rstrip("/")
    if not server.startswith(("http://", "https://")):
        server = "http://" + server
    hostname = socket.gethostname()
    try:
        resp = requests.post(f"{server}/api/agent/register",
                             json={"email": email.strip(), "password": password, "hostname": hostname},
                             timeout=15, verify=tls_verify())
    except requests.RequestException as e:
        raise RegistrationError(f"Cannot reach the server at {server}.\n\n{e.__class__.__name__}")
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text[:200]
        raise RegistrationError(f"Registration failed: {detail}")
    data = resp.json()
    cfg = {"server": server, "device_key": data["device_key"], "hostname": hostname,
           "user_name": data["user"]["name"], "settings": data["settings"]}
    save_json(CONFIG_FILE, cfg)
    return cfg


def register_console(existing: dict | None, server: str | None, email: str | None) -> dict:
    print("\n--- Register this computer with the monitoring server ---")
    default_server = server or (existing or {}).get("server", "http://localhost:8000")
    server = input(f"Server URL [{default_server}]: ").strip() or default_server
    email = email or input("Your work email: ").strip()
    password = getpass.getpass("Your password: ")
    try:
        cfg = api_register(server, email, password)
    except RegistrationError as e:
        sys.exit(str(e))
    print(f"Registered '{cfg['hostname']}' for {cfg['user_name']}.")
    return cfg


def register_gui(existing: dict | None, server: str | None, email: str | None) -> dict:
    import tkinter as tk
    from tkinter import messagebox, ttk

    result: dict = {}
    root = tk.Tk()
    root.title(f"{APP_NAME} – register this computer")
    root.resizable(False, False)
    frm = ttk.Frame(root, padding=18)
    frm.grid()
    ttk.Label(frm, text=NOTICE.format(shots=" and periodic screenshots if enabled"),
              wraplength=380, justify="left").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 14))

    v_server = tk.StringVar(value=server or (existing or {}).get("server", "http://localhost:8000"))
    v_email = tk.StringVar(value=email or "")
    v_pw = tk.StringVar()
    for i, (label, var, show) in enumerate([("Server address", v_server, ""), ("Work email", v_email, ""),
                                             ("Password", v_pw, "•")], start=1):
        ttk.Label(frm, text=label).grid(row=i, column=0, sticky="w", pady=4, padx=(0, 10))
        ent = ttk.Entry(frm, textvariable=var, width=36, show=show)
        ent.grid(row=i, column=1, pady=4)
        if i == 2:
            ent.focus_set()

    def submit(*_):
        btn.state(["disabled"])
        root.update()
        try:
            result.update(api_register(v_server.get(), v_email.get(), v_pw.get()))
            messagebox.showinfo(APP_NAME, f"This computer is now registered for {result['user_name']}.\n\n"
                                          f"The agent runs in the background ({TRAY_WHERE}).")
            root.destroy()
        except RegistrationError as e:
            messagebox.showerror(APP_NAME, str(e))
            btn.state(["!disabled"])

    btn = ttk.Button(frm, text="Register", command=submit)
    btn.grid(row=4, column=1, sticky="e", pady=(12, 0))
    root.bind("<Return>", submit)
    root.eval("tk::PlaceWindow . center")
    if IS_MAC:  # menu-bar apps start in the background; bring the window to the front
        root.lift()
        root.attributes("-topmost", True)
        root.after(500, lambda: root.attributes("-topmost", False))
        root.focus_force()
    root.mainloop()
    if not result:
        sys.exit(0)
    return result


# ------------------------------------------------------------------ agent

def take_screenshot() -> bytes:
    import mss
    from PIL import Image

    with mss.mss() as sct:
        shot = sct.grab(sct.monitors[0])  # all monitors combined
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    img.thumbnail((1600, 1600))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=60, optimize=True)
    return buf.getvalue()


class Agent:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.server = cfg["server"]
        self.settings = {**DEFAULT_SETTINGS, **cfg.get("settings", {})}
        self.http = requests.Session()
        self.http.headers["X-Device-Key"] = cfg["device_key"]
        self.http.headers["User-Agent"] = f"ActivityMonitorAgent/{VERSION}"
        self.http.verify = tls_verify()
        self.tracker = Tracker(self.settings["idle_threshold_sec"])
        self.queue: list[dict] = load_json(QUEUE_FILE, [])
        self.stop = threading.Event()
        self.status = {"state": "starting", "last_sent": None}

    def _apply_settings(self, s: dict) -> None:
        if s and s != {k: self.settings.get(k) for k in s}:
            self.settings = {**self.settings, **s}
            self.tracker.idle_threshold = self.settings["idle_threshold_sec"]
            self.cfg["settings"] = self.settings
            save_json(CONFIG_FILE, self.cfg)
            log.info("Settings updated from server: %s", self.settings)

    def flush(self) -> None:
        self.queue.extend(self.tracker.drain())
        if len(self.queue) > MAX_QUEUE:
            self.queue = self.queue[-MAX_QUEUE:]
        state = self.tracker.last_state
        try:
            while True:
                batch = self.queue[:1000]
                resp = self.http.post(f"{self.server}/api/agent/activity",
                                      json={"segments": batch, "current": state, "agent_version": VERSION},
                                      timeout=20)
                if resp.status_code == 401:
                    self.status["state"] = "rejected"
                    log.error("Server rejected this device (removed or account disabled). Re-register with --register")
                    break
                resp.raise_for_status()
                self._apply_settings(resp.json().get("settings"))
                del self.queue[:len(batch)]
                self.status.update(state="connected", last_sent=time.time())
                if not self.queue:
                    break
        except requests.RequestException as e:
            self.status["state"] = "offline"
            log.warning("Server unreachable (%s); %d segments buffered", e.__class__.__name__, len(self.queue))
        save_json(QUEUE_FILE, self.queue)

    def screenshot(self) -> None:
        if self.tracker.last_state["idle"]:
            return  # nothing to see while the user is away
        try:
            data = take_screenshot()
            resp = self.http.post(f"{self.server}/api/agent/screenshot",
                                  files={"file": ("screen.jpg", data, "image/jpeg")},
                                  data={"taken_at": utcnow().isoformat()}, timeout=30)
            if resp.status_code not in (200, 403):
                log.warning("Screenshot upload failed: HTTP %s", resp.status_code)
        except Exception as e:  # screenshots must never crash the agent
            log.warning("Screenshot failed: %s", e)

    def run(self) -> None:
        log.info("Agent %s started for %s on %s -> %s", VERSION, self.cfg.get("user_name"),
                 self.cfg.get("hostname"), self.server)
        next_flush = time.monotonic() + 5   # report "online" quickly after start
        next_shot = time.monotonic() + 60
        while not self.stop.is_set():
            try:
                self.tracker.sample()
            except Exception:
                log.exception("Sampling failed")
            t = time.monotonic()
            if t >= next_flush:
                self.flush()
                next_flush = t + FLUSH_SEC
            if self.settings["screenshots_enabled"] and t >= next_shot:
                self.screenshot()
                next_shot = t + self.settings["screenshot_interval_min"] * 60
            self.stop.wait(SAMPLE_SEC)
        self.flush()
        log.info("Agent stopped")

    def status_text(self) -> str:
        state = self.status["state"]
        if state == "connected":
            ago = int(time.time() - self.status["last_sent"]) // 60
            return f"Connected – last sync {'just now' if ago < 1 else f'{ago} min ago'}"
        if state == "offline":
            return f"Server unreachable – {len(self.queue)} items saved for later"
        if state == "rejected":
            return "Not registered – run with --register"
        return "Starting…"


# ------------------------------------------------------------------ tray icon

def make_icon_image():
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, 62, 62), fill=(59, 91, 219, 255))
    d.ellipse((20, 20, 44, 44), outline=(255, 255, 255, 255), width=6)
    return img


def run_with_tray(agent: Agent) -> None:
    import pystray

    worker = threading.Thread(target=agent.run, name="agent", daemon=True)
    worker.start()

    def about(_icon, _item):
        threading.Thread(target=message_box, args=(NOTICE.format(
            shots=", periodic screenshots" if agent.settings["screenshots_enabled"] else ""),), daemon=True).start()

    menu = pystray.Menu(
        pystray.MenuItem(f"{APP_NAME} {VERSION} – {agent.cfg.get('user_name', '')}", None, enabled=False),
        pystray.MenuItem(lambda _i: agent.status_text(), None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Open my activity", lambda *_: webbrowser.open(f"{agent.server}/#/me")),
        pystray.MenuItem("What is recorded?", about),
    )
    icon = pystray.Icon("ActivityMonitor", make_icon_image(), f"{APP_NAME} – monitoring is active", menu)

    def refresh(ic):
        ic.visible = True
        while worker.is_alive():
            ic.update_menu()
            time.sleep(15)
        ic.stop()

    icon.run(setup=refresh)


# ------------------------------------------------------------------ main

def self_test() -> None:
    """Load everything the agent needs and read this computer's state once (used by the build scripts)."""
    import tkinter

    import mss  # noqa: F401
    import pystray  # noqa: F401
    from PIL import Image  # noqa: F401
    tkinter.Tcl()
    make_icon_image()
    app, title = foreground_window()
    print(f"self-test OK: app={app!r} title_length={len(title)} idle={idle_seconds():.1f}s", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Employee Activity Monitor agent")
    parser.add_argument("--register", action="store_true", help="register this computer again")
    parser.add_argument("--console", action="store_true", help="register in the console instead of a window")
    parser.add_argument("--server", help="server address, e.g. http://192.168.1.10:8000")
    parser.add_argument("--email", help="employee email for registration")
    parser.add_argument("--no-tray", action="store_true", help="run without the tray icon")
    parser.add_argument("--no-startup", action="store_true", help="don't start automatically at login")
    parser.add_argument("--uninstall", action="store_true", help="remove auto-start and registration")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--self-test", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    if args.self_test:
        return self_test()

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [logging.FileHandler(LOG_FILE, encoding="utf-8")]
    if sys.stderr is not None:  # pythonw / windowed exe have no console
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)

    if args.uninstall:
        set_startup(False)
        for f in (CONFIG_FILE, QUEUE_FILE):
            f.unlink(missing_ok=True)
        msg = ("Auto-start and this computer's registration were removed. "
               + ("Restart the Mac (or quit the agent in Activity Monitor) to stop it now." if IS_MAC
                  else "Stop the running agent in Task Manager if needed."))
        print(msg) if sys.stdout else message_box(msg)
        return

    if already_running():
        if sys.stdout is None:
            message_box(f"The activity agent is already running (see {TRAY_WHERE}).")
        else:
            print("The activity agent is already running.")
        return

    if IS_MAC and FROZEN and "/AppTranslocation/" in sys.executable:
        # macOS runs downloaded apps from a temporary read-only copy until they are moved.
        message_box("Please move ActivityMonitorAgent into the Applications folder first "
                    "(drag it there in Finder), then open it from Applications.", error=True)
        return

    cfg = load_json(CONFIG_FILE, None)
    if args.register or not cfg:
        use_console = args.console or (sys.stdin is not None and sys.stdin.isatty() and not FROZEN)
        cfg = (register_console if use_console else register_gui)(cfg, args.server, args.email)
        if not args.no_startup:
            try:
                set_startup(True)
                log.info("Auto-start at login enabled")
            except OSError as e:
                log.warning("Could not enable auto-start: %s", e)

    if IS_MAC:
        request_screen_permission()

    agent = Agent(cfg)
    if sys.stdout is not None:
        print("\n" + NOTICE.format(shots=", periodic screenshots" if agent.settings["screenshots_enabled"] else "") + "\n")

    use_tray = not args.no_tray
    if use_tray:
        try:
            import pystray  # noqa: F401
        except ImportError:
            log.warning("pystray not installed; running without a tray icon")
            use_tray = False
    try:
        if use_tray:
            run_with_tray(agent)
        else:
            agent.run()
    except KeyboardInterrupt:
        agent.stop.set()
        agent.flush()


if __name__ == "__main__":
    main()
