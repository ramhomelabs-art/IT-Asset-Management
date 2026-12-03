"""Shared SQLite connection helper usable across app.py, blueprints, and unit tests."""
import os
import sqlite3
from flask import g

from config import get_config


def resolve_db_path():
    cfg = get_config()
    p = os.environ.get("IT_DB_PATH") or cfg.DB_PATH
    parent = os.path.dirname(os.path.abspath(p))
    if parent:
        os.makedirs(parent, exist_ok=True)
    return p


def get_db_conn():
    if "db" not in g:
        db_path = resolve_db_path()
        conn = sqlite3.connect(db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        g.db = conn
    return g.db
