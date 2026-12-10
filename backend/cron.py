"""Background jobs for hosting without a long-running server (e.g. cPanel).

    python backend/cron.py alerts      # every minute: check alert rules, send alert emails
    python backend/cron.py retention   # once a day: delete data older than the retention period
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.alerts import run_checks  # noqa: E402
from app.main import init_app, purge_old_data  # noqa: E402

JOBS = {"alerts": run_checks, "retention": purge_old_data}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in JOBS:
        sys.exit(f"usage: python cron.py {{{'|'.join(JOBS)}}}")
    init_app()
    result = JOBS[sys.argv[1]]()
    if sys.argv[1] == "alerts" and result:
        print(f"{result} new alert(s)")
