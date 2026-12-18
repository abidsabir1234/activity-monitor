"""Central configuration. Override any value with environment variables."""
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent          # backend/
PROJECT_DIR = BASE_DIR.parent                               # project root
DASHBOARD_DIR = PROJECT_DIR / "dashboard"

DATA_DIR = Path(os.getenv("MONITOR_DATA_DIR", BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

SCREENSHOT_DIR = DATA_DIR / "screenshots"
SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'monitor.db').as_posix()}")


def _load_secret() -> str:
    env = os.getenv("MONITOR_SECRET_KEY")
    if env:
        return env
    key_file = DATA_DIR / "secret.key"
    if key_file.exists():
        return key_file.read_text().strip()
    key = secrets.token_urlsafe(48)
    key_file.write_text(key)
    return key


SECRET_KEY = _load_secret()
TOKEN_TTL_HOURS = int(os.getenv("MONITOR_TOKEN_TTL_HOURS", "12"))

# A device is "online" if it reported within this many seconds.
ONLINE_THRESHOLD_SEC = int(os.getenv("MONITOR_ONLINE_THRESHOLD_SEC", "150"))

MAX_SCREENSHOT_BYTES = 5 * 1024 * 1024

# Built agent executable offered for download on the dashboard (created by agent/build_agent.bat).
AGENT_EXE = PROJECT_DIR / "agent" / "dist" / "ActivityMonitorAgent.exe"
# macOS agent zips (built on GitHub's Macs by .github/workflows/build-mac-agent.yml).
AGENT_MAC = {
    "mac-arm": PROJECT_DIR / "agent" / "dist" / "ActivityMonitorAgent-mac-arm.zip",
    "mac-intel": PROJECT_DIR / "agent" / "dist" / "ActivityMonitorAgent-mac-intel.zip",
}

# Optional HTTPS certificate (created by make_cert.bat); run_server.bat uses it automatically.
CERT_DIR = BASE_DIR / "certs"

# Settings editable from the dashboard (stored in the DB): key -> (type, default).
SETTINGS_SCHEMA: dict[str, tuple[type, object]] = {
    # monitoring
    "screenshots_enabled": (bool, True),
    "screenshot_interval_min": (int, 10),
    "idle_threshold_sec": (int, 180),
    "retention_days": (int, 90),
    # working hours, in the company time zone (empty = the server's own clock)
    "timezone": (str, ""),
    "work_start": (str, "09:00"),
    "work_end": (str, "18:00"),
    "work_days": (str, "1,2,3,4,5"),          # ISO weekdays, Monday = 1
    # alerts
    "alerts_enabled": (bool, True),
    "alert_idle_min": (int, 30),
    "alert_offline_min": (int, 15),
    "alert_late_min": (int, 30),
    "alert_unproductive_min": (int, 60),
    # email delivery of alerts
    "email_alerts_enabled": (bool, False),
    "alert_emails": (str, ""),
    "smtp_host": (str, ""),
    "smtp_port": (int, 587),
    "smtp_user": (str, ""),
    "smtp_password": (str, ""),
    "smtp_from": (str, ""),
    "smtp_tls": (bool, True),
}

# Settings sent to agents with every upload.
AGENT_SETTING_KEYS = ("screenshots_enabled", "screenshot_interval_min", "idle_threshold_sec")
