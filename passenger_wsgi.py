"""Entry point for cPanel "Setup Python App" (Phusion Passenger, WSGI).

cPanel runs WSGI apps; FastAPI is ASGI, so a2wsgi bridges the two.
Background jobs (alerts, data cleanup) don't run here: add the cron jobs from DEPLOY_CPANEL.md.
"""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "backend"))

from a2wsgi import ASGIMiddleware  # noqa: E402

from app.main import app, init_app  # noqa: E402

init_app()
application = ASGIMiddleware(app)
