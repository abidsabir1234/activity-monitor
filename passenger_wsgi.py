"""Passenger entry file. The real app is in activity_wsgi.py.

Don't set "Application startup file" to passenger_wsgi.py in cPanel: cPanel would then generate a
passenger_wsgi.py that loads itself (RecursionError). Use activity_wsgi.py instead.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from activity_wsgi import application  # noqa: E402,F401
