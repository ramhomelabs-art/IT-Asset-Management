"""
IT Inventory Management Web App
───────────────────────────────
Flask + SQLite backend with:
• Custom RBAC Roles & Per-Page Permissions (Read / Write / Delete / Approve)
• Record Ownership (non-Admins cannot edit/delete other users' entries)
• Maker-Checker Approval Workflow (non-Admin changes queue for Admin approval)
• Full Excel Dashboard Parity (18 KPIs, 8 charts, 3 operational tables)
• Comprehensive Audit Logging (sessions, IP/device, duration, before/after diff, Excel export)
• Proactive Alerts System (Pending Approvals, Low Stock, Verification Due, Return Due, Faulty)
"""

import csv
import datetime
import html
import io
import json
import os
import shutil
import sqlite3
import uuid
from functools import wraps

import openpyxl
from flask import (
    Flask,
    Response,
    g,
    jsonify,
    render_template,
    request,
    send_file,
    session,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from config import get_config
from itam.db_access import resolve_db_path
from itam.db_schema import init_enterprise_schema
from itam.security import (
    ensure_csrf_token,
    get_actor_context,
    rate_limiter,
    record_security_event,
)
from itam.services.audit import AuditService
from itam.services.oidc import EntraOIDCService

cfg = get_config()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = cfg.DB_PATH
_db_parent = os.path.dirname(os.path.abspath(DB_PATH))
if _db_parent:
    os.makedirs(_db_parent, exist_ok=True)
BACKUP_DIR = os.environ.get("IT_BACKUP_DIR", os.path.join(BASE_DIR, "backups"))
os.makedirs(BACKUP_DIR, exist_ok=True)
UPLOAD_DIR = os.environ.get("IT_UPLOAD_DIR", os.path.join(BASE_DIR, "uploads"))
os.makedirs(UPLOAD_DIR, exist_ok=True)
EWASTE_CERT_DIR = os.path.join(UPLOAD_DIR, "ewaste_certs")
os.makedirs(EWASTE_CERT_DIR, exist_ok=True)
ALLOWED_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".eml", ".msg", ".txt"}
EXCEL_SEED_PATH = os.path.join(os.path.dirname(BASE_DIR), "IT_Inventory_Dashboard (5).xlsx")
DEFAULT_ADMIN_PW = os.environ.get("IT_ADMIN_PASSWORD", "IT@2026")
DEFAULT_STAFF_PW = os.environ.get("IT_STAFF_PASSWORD", "Staff@123")
REVERIFY_DAYS = 365

ALL_PAGES = [
    ("dashboard", "Dashboard"),
    ("assets", "IT Assets"),
    ("storage", "Accessories"),
    ("standby", "Standby"),
    ("audit", "Audit"),
    ("movement", "Asset Movement"),
    ("scrap", "Scrap Register"),
    ("handover", "Shift Handover"),
    ("maintenance", "Maintenance"),
    ("approvals", "Approvals"),
    ("history", "Logs"),
    ("settings", "Settings"),
    ("rbac", "Users"),
]

app = Flask(__name__)
if os.environ.get("IT_TRUST_PROXY", "0") == "1" or cfg.APP_ENV == "production":
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)
app.secret_key = cfg.SECRET_KEY
app.config["PERMANENT_SESSION_LIFETIME"] = datetime.timedelta(hours=12)
app.config["TEMPLATES_AUTO_RELOAD"] = cfg.TEMPLATES_AUTO_RELOAD
app.config["SESSION_COOKIE_HTTPONLY"] = cfg.SESSION_COOKIE_HTTPONLY
app.config["SESSION_COOKIE_SAMESITE"] = cfg.SESSION_COOKIE_SAMESITE
app.config["SESSION_COOKIE_SECURE"] = cfg.SESSION_COOKIE_SECURE
app.config["MAX_CONTENT_LENGTH"] = cfg.MAX_CONTENT_LENGTH


@app.after_request
def apply_security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=()")
    return resp


# ── Database Helpers ─────────────────────────────────────────────────────────
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(resolve_db_path(), timeout=15.0)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA journal_mode=WAL")
        g.db.execute("PRAGMA busy_timeout=5000")
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _ensure_col(cur, table, col, col_def):
    cols = [r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()]
    if col not in cols:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")


def init_db():
    conn = sqlite3.connect(resolve_db_path())
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS roles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            description TEXT DEFAULT '',
            is_system INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS role_permissions (
            role_name TEXT NOT NULL,
            page_key TEXT NOT NULL,
            can_read INTEGER DEFAULT 0,
            can_write INTEGER DEFAULT 0,
            can_delete INTEGER DEFAULT 0,
            can_approve INTEGER DEFAULT 0,
            PRIMARY KEY (role_name, page_key)
        );

        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            login_id TEXT DEFAULT '',
            email TEXT DEFAULT '',
            full_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'Staff',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS assets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_id TEXT NOT NULL,
            category TEXT,
            item_description TEXT,
            make_model TEXT,
            serial_number TEXT,
            quantity INTEGER DEFAULT 1,
            condition TEXT DEFAULT 'New',
            status TEXT DEFAULT 'In Stock',
            location TEXT,
            storage_id TEXT,
            assigned_to TEXT,
            ticket_ref TEXT,
            purchase_date TEXT,
            last_verified TEXT,
            verified_by TEXT,
            issued_date TEXT,
            expected_return TEXT,
            standby_purpose TEXT,
            scrap_date TEXT,
            scrap_reason TEXT,
            approved_by TEXT,
            disposal_method TEXT,
            disposal_status TEXT,
            remarks TEXT,
            created_by TEXT DEFAULT 'admin',
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS storage_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            storage_id TEXT NOT NULL,
            location TEXT,
            asset_id TEXT,
            category TEXT,
            item_description TEXT,
            quantity INTEGER DEFAULT 0,
            issued_allocated INTEGER DEFAULT 0,
            minimum_stock INTEGER DEFAULT 1,
            condition TEXT DEFAULT 'New',
            last_checked TEXT,
            checked_by TEXT,
            remarks TEXT,
            created_by TEXT DEFAULT 'admin',
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS shift_handovers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            handover_date TEXT NOT NULL,
            outgoing_shift TEXT,
            outgoing_person TEXT,
            incoming_shift TEXT,
            incoming_person TEXT,
            it_store_checked TEXT DEFAULT 'Done',
            pedestals_checked TEXT DEFAULT 'Done',
            inventory_updated TEXT DEFAULT 'Done',
            open_tickets_reviewed TEXT DEFAULT 'Done',
            missing_items TEXT,
            damaged_items TEXT,
            pending_actions TEXT,
            key_notes TEXT,
            created_by TEXT DEFAULT 'admin',
            created_at TEXT
        );

        CREATE TABLE IF NOT EXISTS pending_approvals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            requested_by TEXT NOT NULL,
            requested_username TEXT NOT NULL,
            requested_at TEXT NOT NULL,
            section TEXT NOT NULL,
            record_id TEXT,
            action TEXT NOT NULL,
            summary TEXT NOT NULL,
            payload_json TEXT,
            before_json TEXT,
            status TEXT NOT NULL DEFAULT 'Pending',
            reviewed_by TEXT,
            reviewed_at TEXT,
            review_note TEXT
        );

        CREATE TABLE IF NOT EXISTS asset_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_type TEXT DEFAULT 'asset',
            asset_db_id INTEGER,
            storage_db_id INTEGER,
            asset_id TEXT NOT NULL,
            item_description TEXT,
            quantity INTEGER DEFAULT 1,
            from_location TEXT,
            to_location TEXT NOT NULL,
            from_storage_id TEXT,
            to_storage_id TEXT,
            dc_number TEXT,
            reason TEXT,
            dc_file TEXT DEFAULT '',
            email_file TEXT DEFAULT '',
            moved_by TEXT NOT NULL,
            movement_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Completed',
            created_by TEXT DEFAULT 'admin',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dropdown_lists (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            list_name TEXT NOT NULL,
            value TEXT NOT NULL,
            UNIQUE(list_name, value)
        );

        CREATE TABLE IF NOT EXISTS user_sessions (
            id TEXT PRIMARY KEY,
            staff_name TEXT NOT NULL,
            role TEXT NOT NULL,
            login_time TEXT NOT NULL,
            last_seen TEXT NOT NULL,
            logout_time TEXT,
            duration_seconds INTEGER DEFAULT 0,
            ip_address TEXT DEFAULT '',
            device_info TEXT DEFAULT '',
            actions_count INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS history_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            staff_name TEXT NOT NULL,
            section TEXT NOT NULL,
            record_id TEXT,
            action TEXT NOT NULL,
            summary TEXT NOT NULL,
            before_json TEXT,
            after_json TEXT,
            session_id TEXT DEFAULT ''
        );
        """
    )

    _ensure_col(cur, "users", "login_id", "TEXT DEFAULT ''")
    _ensure_col(cur, "users", "email", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "created_by", "TEXT DEFAULT 'admin'")
    _ensure_col(cur, "assets", "cost", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "department", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "job_title", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "manager_name", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "accessories", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "audit_pending", "INTEGER DEFAULT 0")
    _ensure_col(cur, "assets", "source_storage_id", "INTEGER DEFAULT NULL")
    _ensure_col(cur, "assets", "site", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "make", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "model", "TEXT DEFAULT ''")
    for arow in cur.execute("SELECT id, make_model FROM assets WHERE COALESCE(TRIM(make), '') = '' AND COALESCE(TRIM(model), '') = '' AND COALESCE(TRIM(make_model), '') != ''").fetchall():
        parts = arow["make_model"].strip().split(None, 1)
        cur.execute("UPDATE assets SET make = ?, model = ? WHERE id = ?", (parts[0], parts[1] if len(parts) > 1 else "", arow["id"]))
    _ensure_col(cur, "storage_items", "created_by", "TEXT DEFAULT 'admin'")
    _ensure_col(cur, "storage_items", "cost", "TEXT DEFAULT ''")
    _ensure_col(cur, "storage_items", "serial_number", "TEXT DEFAULT ''")
    _ensure_col(cur, "storage_items", "site", "TEXT DEFAULT ''")
    _ensure_col(cur, "storage_items", "make_model", "TEXT DEFAULT ''")
    _ensure_col(cur, "storage_items", "make", "TEXT DEFAULT ''")
    _ensure_col(cur, "storage_items", "model", "TEXT DEFAULT ''")
    _ensure_col(cur, "storage_items", "audit_pending", "INTEGER DEFAULT 0")
    for srow in cur.execute("SELECT id, make_model FROM storage_items WHERE COALESCE(TRIM(make), '') = '' AND COALESCE(TRIM(model), '') = '' AND COALESCE(TRIM(make_model), '') != ''").fetchall():
        parts = srow["make_model"].strip().split(None, 1)
        cur.execute("UPDATE storage_items SET make = ?, model = ? WHERE id = ?", (parts[0], parts[1] if len(parts) > 1 else "", srow["id"]))
    for srow in cur.execute("SELECT id FROM storage_items WHERE COALESCE(TRIM(asset_id), '') = ''").fetchall():
        cur.execute("UPDATE storage_items SET asset_id = ? WHERE id = ?", (f"ACC-{srow['id']:03d}", srow["id"]))
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS storage_units (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            storage_item_id INTEGER NOT NULL,
            asset_id TEXT DEFAULT '',
            serial_number TEXT DEFAULT '',
            make_model TEXT DEFAULT '',
            make TEXT DEFAULT '',
            model TEXT DEFAULT '',
            condition TEXT DEFAULT 'New',
            status TEXT DEFAULT 'Available',
            assigned_to TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    _ensure_col(cur, "storage_units", "asset_id", "TEXT DEFAULT ''")
    _ensure_col(cur, "storage_units", "make", "TEXT DEFAULT ''")
    _ensure_col(cur, "storage_units", "model", "TEXT DEFAULT ''")
    for urow in cur.execute("SELECT id, make_model FROM storage_units WHERE COALESCE(TRIM(make), '') = '' AND COALESCE(TRIM(model), '') = '' AND COALESCE(TRIM(make_model), '') != ''").fetchall():
        parts = urow["make_model"].strip().split(None, 1)
        cur.execute("UPDATE storage_units SET make = ?, model = ? WHERE id = ?", (parts[0], parts[1] if len(parts) > 1 else "", urow["id"]))
    for srow in cur.execute("SELECT id, asset_id FROM storage_items").fetchall():
        parent_aid = (srow["asset_id"] or f"ACC-{srow['id']:03d}").strip()
        urows = cur.execute("SELECT id, asset_id FROM storage_units WHERE storage_item_id = ? ORDER BY id", (srow["id"],)).fetchall()
        for uidx, ur in enumerate(urows):
            if not (ur["asset_id"] or "").strip():
                cur.execute("UPDATE storage_units SET asset_id = ? WHERE id = ?", (f"{parent_aid}-{uidx+1:02d}", ur["id"]))
    _ensure_col(cur, "asset_movements", "serial_number", "TEXT DEFAULT ''")
    _ensure_col(cur, "shift_handovers", "created_by", "TEXT DEFAULT 'admin'")
    _ensure_col(cur, "shift_handovers", "audit_status", "TEXT DEFAULT 'Audited'")
    _ensure_col(cur, "user_sessions", "ip_address", "TEXT DEFAULT ''")
    _ensure_col(cur, "user_sessions", "device_info", "TEXT DEFAULT ''")
    cur.execute("UPDATE history_logs SET action = 'ReturnedToStock' WHERE action = 'LoanerReturn'")
    cur.execute("UPDATE history_logs SET action = 'StandbyIssue' WHERE action = 'LoanerIssue'")
    cur.execute("UPDATE history_logs SET action = 'StandbyExtend' WHERE action = 'LoanerExtend'")
    cur.execute("UPDATE pending_approvals SET action = 'ReturnedToStock' WHERE action = 'LoanerReturn'")
    cur.execute("UPDATE pending_approvals SET action = 'StandbyIssue' WHERE action = 'LoanerIssue'")
    cur.execute("UPDATE pending_approvals SET action = 'StandbyExtend' WHERE action = 'LoanerExtend'")
    _ensure_col(cur, "user_sessions", "actions_count", "INTEGER DEFAULT 0")
    _ensure_col(cur, "history_logs", "session_id", "TEXT DEFAULT ''")
    _ensure_col(cur, "asset_movements", "source_type", "TEXT DEFAULT 'asset'")
    _ensure_col(cur, "asset_movements", "storage_db_id", "INTEGER")
    _ensure_col(cur, "asset_movements", "quantity", "INTEGER DEFAULT 1")
    _ensure_col(cur, "asset_movements", "movement_type", "TEXT DEFAULT 'Non-Returnable'")
    _ensure_col(cur, "asset_movements", "items_json", "TEXT DEFAULT '[]'")
    _ensure_col(cur, "assets", "warranty_end", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "amc_vendor", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "employee_signature_b64", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "employee_signed_at", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "disposal_date", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "disposal_buyer", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "disposal_sale_value", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "disposal_invoice_ref", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "ewaste_cert_no", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "ewaste_recycler_auth", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "ewaste_norm", "TEXT DEFAULT 'E-Waste (Management) Rules, 2022 (CPCB Form-6)'")
    _ensure_col(cur, "assets", "ewaste_weight_kg", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "ewaste_cert_file", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "it_signature_b64", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "it_signed_by", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "it_signed_at", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "sign_token", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "employee_sign_ip", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "employee_sign_ref", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "it_sign_ip", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "it_sign_ref", "TEXT DEFAULT ''")
    _ensure_col(cur, "users", "signature_b64", "TEXT DEFAULT ''")
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS maintenance_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_db_id INTEGER,
            asset_code TEXT NOT NULL,
            service_type TEXT DEFAULT 'Preventive',
            vendor TEXT DEFAULT '',
            ticket_ref TEXT DEFAULT '',
            sent_date TEXT DEFAULT '',
            return_date TEXT DEFAULT '',
            cost TEXT DEFAULT '',
            status TEXT DEFAULT 'In Service',
            notes TEXT DEFAULT '',
            created_by TEXT DEFAULT 'admin',
            created_at TEXT NOT NULL
        )
        """
    )

    cur.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_assets_status ON assets(status);
        CREATE INDEX IF NOT EXISTS idx_assets_cat ON assets(category);
        CREATE INDEX IF NOT EXISTS idx_assets_loc ON assets(location);
        CREATE INDEX IF NOT EXISTS idx_storage_sid ON storage_items(storage_id);
        CREATE INDEX IF NOT EXISTS idx_hist_ts ON history_logs(timestamp);
        """
    )

    cur.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('brand_name', 'Herman Miller IT')")
    cur.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('brand_code', 'HM')")
    cur.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('brand_color', '#2563EB')")
    cur.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('audit_interval_days', '1')")
    cur.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('audit_interval_label', '1 Day')")

    default_asset_id_cfg = {
        "prefix": "AST",
        "accessory_prefix": "ACC",
        "include_site": True,
        "include_category": True,
        "separator": "-",
        "digits": 3,
        "site_codes": {"Bidadi - Plant": "BD"},
        "category_codes": {
            "Laptop": "LPT",
            "Desktop": "DT",
            "Monitor": "MON",
            "Server": "SRV",
            "Network Switch": "NSW",
            "Router / Firewall": "RTR",
            "Printer / Scanner": "PRT",
            "UPS": "UPS",
            "Docking Station": "DCK",
            "Thin Client": "TC",
            "Tablet / Mobile": "MOB",
            "Other IT Asset": "AST",
            "Keyboard & Mouse": "KBM",
            "Headset": "HDS",
            "Cable / Adapter": "CBL",
            "Charger / Power Adapter": "CHG",
            "Storage Drive / Pendrive": "STR",
            "Bag / Sleeve": "BAG",
            "RAM / SSD / Spare": "SPR",
            "Webcam": "CAM",
            "Other Accessory": "ACC",
        },
    }
    cur.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('asset_id_config', ?)", (json.dumps(default_asset_id_cfg),))
    default_site_mappings = {
        "Bidadi - Plant": {
            "locations": ["IT Store", "Server Room", "Main Floor", "Operations Bay", "Conference Room", "Reception"],
            "lockers": ["ST-01", "ST-02", "ST-03"],
        }
    }
    cur.execute("INSERT OR IGNORE INTO app_settings (key, value) VALUES ('site_mappings', ?)", (json.dumps(default_site_mappings),))

    seed_roles(conn)
    # Migrate legacy 'Staff' role to 'User'
    conn.execute("UPDATE users SET role = 'User' WHERE role = 'Staff'")
    conn.execute("DELETE FROM roles WHERE name = 'Staff'")
    default_lists = {
        "Assign Type": ["Temporary", "Replacement"],
        "Site": ["Bidadi - Plant"],
        "Category": [
            "Laptop", "Desktop", "Monitor", "Server", "Network Switch",
            "Router / Firewall", "Printer / Scanner", "UPS", "Docking Station",
            "Thin Client", "Tablet / Mobile", "Other IT Asset",
        ],
        "Accessory Category": [
            "Keyboard & Mouse", "Headset", "Cable / Adapter",
            "Charger / Power Adapter", "Storage Drive / Pendrive",
            "Docking Station", "Bag / Sleeve", "RAM / SSD / Spare",
            "Webcam", "Other Accessory",
        ],
        "Condition": ["New", "Good", "Fair", "Faulty", "Damaged"],
        "Status": ["In Stock", "In Use", "Standby", "Temporary", "Replacement", "Faulty", "Under Repair", "Scrap"],
        "Location": ["IT Store", "Server Room", "Main Floor", "Operations Bay", "Conference Room", "Reception"],
        "Storage Location": ["IT Store - Rack A", "IT Store - Rack B", "Cabinet 1", "Cabinet 2"],
        "Storage ID": ["ST-01", "ST-02", "ST-03"],
        "Item Description": [
            "USB-C Dock", "Wireless Mouse", "Wireless Keyboard",
            "HDMI Cable", "DP Cable", "Laptop Charger", "Headset", "Patch Cord",
        ],
        "Scrap Reason": [
            "Beyond repair", "Obsolete / End of life", "Physical damage",
            "Battery swollen / faulty", "Motherboard failure",
        ],
        "Disposal Method": ["Recycle", "Vendor Buyback", "Authorized E-Waste", "Destroy"],
        "Staff": ["IT Admin"],
    }
    # Separate accessory-only items from IT Asset Category if unused by existing assets
    for acc_only in ("Keyboard & Mouse", "Headset", "Cable / Adapter", "Storage Drive", "Other"):
        if cur.execute("SELECT COUNT(*) FROM assets WHERE category = ?", (acc_only,)).fetchone()[0] == 0:
            cur.execute("DELETE FROM dropdown_lists WHERE list_name = 'Category' AND value = ?", (acc_only,))
    for it_cat in ("Thin Client", "Tablet / Mobile", "Other IT Asset"):
        if cur.execute("SELECT COUNT(*) FROM dropdown_lists WHERE list_name = 'Category' AND value = ?", (it_cat,)).fetchone()[0] == 0:
            cur.execute("INSERT OR IGNORE INTO dropdown_lists (list_name, value) VALUES ('Category', ?)", (it_cat,))
    for lname, vals in default_lists.items():
        if cur.execute("SELECT COUNT(*) FROM dropdown_lists WHERE list_name = ?", (lname,)).fetchone()[0] == 0:
            for val in vals:
                cur.execute("INSERT OR IGNORE INTO dropdown_lists (list_name, value) VALUES (?, ?)", (lname, val))
    for desc_row in cur.execute("SELECT DISTINCT item_description FROM storage_items WHERE item_description != '' UNION SELECT DISTINCT item_description FROM assets WHERE item_description != ''").fetchall():
        cur.execute("INSERT OR IGNORE INTO dropdown_lists (list_name, value) VALUES ('Item Description', ?)", (desc_row[0],))
    cur.execute("UPDATE assets SET site = 'Bidadi - Plant' WHERE site IS NULL OR site = ''")
    cur.execute("UPDATE storage_items SET site = 'Bidadi - Plant' WHERE site IS NULL OR site = ''")
    conn.execute("DELETE FROM role_permissions WHERE role_name = 'Staff'")
    if cur.execute("SELECT COUNT(*) FROM assets").fetchone()[0] == 0 and os.path.exists(EXCEL_SEED_PATH):
        seed_from_excel(conn)
    seed_users(conn)
    for u_row in cur.execute("SELECT full_name FROM users WHERE full_name != ''").fetchall():
        cur.execute("INSERT OR IGNORE INTO dropdown_lists (list_name, value) VALUES ('Staff', ?)", (u_row[0],))
    init_enterprise_schema(conn)
    conn.commit()
    conn.close()
    # Daily automatic DB backup
    today_bak = os.path.join(BACKUP_DIR, f"inventory_{datetime.date.today()}.db")
    if os.path.exists(DB_PATH) and not os.path.exists(today_bak):
        try:
            shutil.copy2(DB_PATH, today_bak)
        except OSError:
            pass


def seed_roles(conn):
    cur = conn.cursor()
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    defaults = [
        ("Admin", "Full system control, approvals, RBAC, and audit logs", 1),
        ("User", "Standard operations; changes require Admin approval", 1),
        ("Viewer", "Read-only access to operational views", 1),
    ]
    for rname, desc, is_sys in defaults:
        cur.execute(
            "INSERT OR IGNORE INTO roles (name, description, is_system, created_at) VALUES (?, ?, ?, ?)",
            (rname, desc, is_sys, now_iso),
        )

    for pkey, _ in ALL_PAGES:
        cur.execute(
            "INSERT OR IGNORE INTO role_permissions (role_name, page_key, can_read, can_write, can_delete, can_approve) VALUES (?, ?, 1, 1, 1, 1)",
            ("Admin", pkey),
        )
        user_ops = 1 if pkey in ("dashboard", "assets", "storage", "standby", "audit", "movement", "scrap", "handover") else 0
        user_write = 1 if pkey in ("assets", "storage", "standby", "audit", "movement", "handover") else 0
        cur.execute(
            "INSERT OR IGNORE INTO role_permissions (role_name, page_key, can_read, can_write, can_delete, can_approve) VALUES (?, ?, ?, ?, 0, 0)",
            ("User", pkey, user_ops, user_write),
        )
        cur.execute(
            "INSERT OR IGNORE INTO role_permissions (role_name, page_key, can_read, can_write, can_delete, can_approve) VALUES (?, ?, ?, 0, 0, 0)",
            ("Viewer", pkey, user_ops),
        )


def _fmt_date(val):
    if val is None or str(val).strip() == "":
        return ""
    if isinstance(val, (datetime.datetime, datetime.date)):
        return val.strftime("%Y-%m-%d")
    return str(val).strip()[:10]


def _fmt_int(val, default=0):
    try:
        return int(float(val)) if val is not None and str(val).strip() != "" else default
    except (ValueError, TypeError):
        return default


def _fmt_str(val):
    return str(val).strip() if val is not None else ""


def seed_users(conn):
    cur = conn.cursor()
    if cur.execute("SELECT COUNT(*) FROM users").fetchone()[0] > 0:
        return
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cur.execute(
        "INSERT OR IGNORE INTO users (username, full_name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)",
        ("admin", "IT Admin", generate_password_hash(DEFAULT_ADMIN_PW), "Admin", now_iso),
    )
    for r in cur.execute("SELECT value FROM dropdown_lists WHERE list_name = 'Staff'").fetchall():
        full_name = r["value"].strip()
        uname = full_name.lower().replace(".", "").replace(" ", "")
        if uname and uname != "admin":
            cur.execute(
                "INSERT OR IGNORE INTO users (username, login_id, full_name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (uname, uname, full_name, generate_password_hash(DEFAULT_STAFF_PW), "User", now_iso),
            )


def seed_from_excel(conn):
    wb = openpyxl.load_workbook(EXCEL_SEED_PATH, data_only=True)
    cur = conn.cursor()
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if "IT Assets" in wb.sheetnames:
        ws = wb["IT Assets"]
        for r in ws.iter_rows(min_row=5, max_col=26, values_only=True):
            if not r[0] or str(r[0]).strip() == "":
                continue
            cur.execute(
                """
                INSERT INTO assets (
                    asset_id, category, item_description, make_model, serial_number,
                    quantity, condition, status, location, storage_id, assigned_to,
                    ticket_ref, purchase_date, last_verified, verified_by,
                    issued_date, expected_return, standby_purpose,
                    scrap_date, scrap_reason, approved_by, disposal_method, disposal_status,
                    remarks, created_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'admin', ?)
                """,
                (
                    _fmt_str(r[0]), _fmt_str(r[1]), _fmt_str(r[2]), _fmt_str(r[3]), _fmt_str(r[4]),
                    _fmt_int(r[5], 1), _fmt_str(r[6]) or "New", _fmt_str(r[7]) or "In Stock",
                    _fmt_str(r[8]), _fmt_str(r[9]), _fmt_str(r[10]), _fmt_str(r[11]),
                    _fmt_date(r[12]), _fmt_date(r[13]), _fmt_str(r[14]),
                    _fmt_date(r[17]), _fmt_date(r[18]), _fmt_str(r[19]),
                    _fmt_date(r[20]), _fmt_str(r[21]), _fmt_str(r[22]), _fmt_str(r[23]), _fmt_str(r[24]),
                    _fmt_str(r[25]), now_iso,
                ),
            )

    if "Storage" in wb.sheetnames:
        ws = wb["Storage"]
        for r in ws.iter_rows(min_row=5, max_col=14, values_only=True):
            if not r[0] or str(r[0]).strip() == "":
                continue
            cur.execute(
                """
                INSERT INTO storage_items (
                    storage_id, location, asset_id, category, item_description,
                    quantity, issued_allocated, minimum_stock, condition,
                    last_checked, checked_by, remarks, created_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'admin', ?)
                """,
                (
                    _fmt_str(r[0]), _fmt_str(r[1]), _fmt_str(r[2]), _fmt_str(r[3]), _fmt_str(r[4]),
                    _fmt_int(r[5], 0), _fmt_int(r[6], 0), _fmt_int(r[8], 1),
                    _fmt_str(r[10]) or "New", _fmt_date(r[11]), _fmt_str(r[12]), _fmt_str(r[13]), now_iso,
                ),
            )

    if "Shift Handover" in wb.sheetnames:
        ws = wb["Shift Handover"]
        for r in ws.iter_rows(min_row=5, max_col=15, values_only=True):
            if not r[0] or str(r[0]).strip() == "":
                continue
            cur.execute(
                """
                INSERT INTO shift_handovers (
                    handover_date, outgoing_shift, outgoing_person, incoming_shift, incoming_person,
                    it_store_checked, pedestals_checked, inventory_updated, open_tickets_reviewed,
                    missing_items, damaged_items, pending_actions, key_notes, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'admin', ?)
                """,
                (
                    _fmt_date(r[0]) or _fmt_str(r[0]), _fmt_str(r[1]), _fmt_str(r[2]),
                    _fmt_str(r[3]), _fmt_str(r[4]),
                    _fmt_str(r[5]) or "Done", _fmt_str(r[6]) or "Done",
                    _fmt_str(r[7]) or "Done", _fmt_str(r[8]) or "Done",
                    _fmt_str(r[11]), _fmt_str(r[12]), _fmt_str(r[13]), _fmt_str(r[14]), now_iso,
                ),
            )

    if "Lists" in wb.sheetnames:
        ws = wb["Lists"]
        headers = [ws.cell(4, c).value for c in range(1, 13)]
        for col_idx, h in enumerate(headers, start=1):
            if not h:
                continue
            lname = str(h).strip()
            for r in range(5, 35):
                val = ws.cell(r, col_idx).value
                if val is not None and str(val).strip():
                    cur.execute(
                        "INSERT OR IGNORE INTO dropdown_lists (list_name, value) VALUES (?, ?)",
                        (lname, str(val).strip()),
                    )

    cur.execute(
        "INSERT INTO history_logs (timestamp, staff_name, section, record_id, action, summary) VALUES (?, ?, ?, ?, ?, ?)",
        (now_iso, "System", "Migration", "ALL", "Seed", "Initial data imported from IT_Inventory_Dashboard (5).xlsx"),
    )


# ── Computed Helpers & RBAC Decorators ───────────────────────────────────────
def get_audit_interval_days(db=None):
    try:
        conn = db or get_db()
        row = conn.execute("SELECT value FROM app_settings WHERE key = 'audit_interval_days'").fetchone()
        return max(1, _fmt_int(row["value"] if row else 1, 1))
    except Exception:
        return REVERIFY_DAYS


def compute_verification(last_verified_str, status_str, audit_pending=0, interval_days=1):
    if status_str == "Scrap":
        return "n/a"
    if audit_pending:
        return "Pending"
    if not last_verified_str:
        return "Never"
    try:
        dt = datetime.datetime.strptime(last_verified_str[:10], "%Y-%m-%d").date()
        return "Due" if (datetime.date.today() - dt).days >= max(1, interval_days) else "OK"
    except ValueError:
        return "Never"


def compute_listed_in(status_str):
    if status_str in ("Standby", "Temporary", "Replacement"):
        return "Standby"
    if status_str == "Scrap":
        return "Scrap"
    return "Active"


def compute_due_info(expected_return_str):
    if not expected_return_str:
        return None, "No Due Date"
    try:
        ret_dt = datetime.datetime.strptime(expected_return_str[:10], "%Y-%m-%d").date()
        diff = (ret_dt - datetime.date.today()).days
        if diff < 0:
            return diff, f"Overdue by {abs(diff)}d"
        if diff == 0:
            return 0, "Due Today"
        if diff <= 2:
            return diff, f"Due in {diff}d"
        return diff, f"{diff}d left"
    except ValueError:
        return None, "Invalid Date"


def parse_device(ua_str):
    ua = (ua_str or "").lower()
    browser = "Edge" if "edg" in ua else ("Chrome" if "chrome" in ua else ("Firefox" if "firefox" in ua else ("Safari" if "safari" in ua else "Browser")))
    os_name = "Windows" if "windows" in ua else ("macOS" if "mac" in ua else ("Linux" if "linux" in ua else "Desktop"))
    return f"{browser} / {os_name}"


def get_role_perms(db, role_name):
    rows = db.execute("SELECT * FROM role_permissions WHERE role_name = ?", (role_name,)).fetchall()
    return {
        r["page_key"]: {
            "read": bool(r["can_read"]),
            "write": bool(r["can_write"]),
            "delete": bool(r["can_delete"]),
            "approve": bool(r["can_approve"]),
        }
        for r in rows
    }


def has_perm(page_key, action_type):
    if session.get("role") in ("Admin", "System Administrator"):
        return True
    db = get_db()
    perms = get_role_perms(db, session.get("role", ""))
    return bool(perms.get(page_key, {}).get(action_type, False))


def is_admin():
    return session.get("role") in ("Admin", "System Administrator")


def can_edit_record(created_by):
    if is_admin():
        return True
    return (created_by or "").lower() == (session.get("username") or "").lower()


def log_history(db, staff_name, section, record_id, action, summary, before_obj=None, after_obj=None):
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sid = session.get("session_id", "")
    db.execute(
        """
        INSERT INTO history_logs (timestamp, staff_name, section, record_id, action, summary, before_json, after_json, session_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            now_iso, staff_name, section, str(record_id), action, summary,
            json.dumps(before_obj, default=str) if before_obj is not None else None,
            json.dumps(after_obj, default=str) if after_obj is not None else None,
            sid,
        ),
    )
    if sid and action not in ("Login", "Logout"):
        db.execute("UPDATE user_sessions SET actions_count = COALESCE(actions_count, 0) + 1 WHERE id = ?", (sid,))


def require_login(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("staff_name"):
            return jsonify({"error": "Authentication required"}), 401
        return fn(*args, **kwargs)
    return wrapper


def require_admin(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("staff_name"):
            return jsonify({"error": "Authentication required"}), 401
        if not is_admin():
            return jsonify({"error": "Admin access required"}), 403
        return fn(*args, **kwargs)
    return wrapper


def require_perm(page_key, action_type="read"):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not session.get("staff_name"):
                return jsonify({"error": "Authentication required"}), 401
            if not has_perm(page_key, action_type):
                return jsonify({"error": f"Permission denied ({page_key}: {action_type})"}), 403
            return fn(*args, **kwargs)
        return wrapper
    return decorator


# ── Brand Settings ───────────────────────────────────────────────────────────
@app.route("/api/settings/brand", methods=["GET"])
def get_brand_settings():
    db = get_db()
    d = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM app_settings").fetchall()}
    return jsonify({
        "brand_name": d.get("brand_name", "Herman Miller IT"),
        "brand_code": d.get("brand_code", "HM"),
        "brand_color": d.get("brand_color", "#2563EB"),
    })


@app.route("/api/settings/brand", methods=["POST", "PUT"])
@require_perm("settings", "write")
def update_brand_settings():
    data = request.get_json(force=True)
    bname = (data.get("brand_name") or "").strip()[:40]
    bcode = (data.get("brand_code") or "").strip()[:4].upper()
    bcol = (data.get("brand_color") or "#2563EB").strip()[:20]
    if not bname:
        return jsonify({"error": "Brand name cannot be empty"}), 400
    db = get_db()
    old = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM app_settings").fetchall()}
    for k, v in [("brand_name", bname), ("brand_code", bcode or bname[:2].upper()), ("brand_color", bcol)]:
        db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)", (k, v))
    log_history(db, session["staff_name"], "Settings", "Brand", "BrandUpdate", f"Updated brand to {bname} ({bcode})", old, {"brand_name": bname, "brand_code": bcode, "brand_color": bcol})
    db.commit()
    return jsonify({"ok": True})


@app.route("/favicon.ico")
@app.route("/favicon.svg")
def favicon():
    db = get_db()
    d = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM app_settings").fetchall()}
    bcol = d.get("brand_color") or "#2563EB"
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        f'<rect width="64" height="64" rx="16" fill="{bcol}"/>'
        f'<path d="M32 14L48 23V41L32 50L16 41V23L32 14Z" fill="none" stroke="#ffffff" stroke-width="3.5" stroke-linejoin="round"/>'
        f'<path d="M16 23L32 32L48 23M32 32V50" fill="none" stroke="#ffffff" stroke-width="3.5" stroke-linejoin="round"/>'
        f'</svg>'
    )
    return Response(svg, mimetype="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})


# ── Auth & Password Management ───────────────────────────────────────────────
@app.route("/")
def index():
    db = get_db()
    d = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM app_settings").fetchall()}
    brand = {
        "brand_name": d.get("brand_name", "Herman Miller IT"),
        "brand_code": d.get("brand_code", "HM"),
        "brand_color": d.get("brand_color", "#2563EB"),
    }
    authed = bool(session.get("staff_name"))
    user_ctx = {
        "staff_name": session.get("staff_name", ""),
        "role": session.get("role", ""),
        "is_admin": is_admin() if authed else False,
        "permissions": get_role_perms(db, session.get("role", "")) if authed else {},
    }
    return render_template("index.html", brand=brand, authenticated=authed, user_ctx=user_ctx)


@app.route("/api/auth/me", methods=["GET"])
def auth_me():
    oidc = EntraOIDCService(cfg)
    if not session.get("staff_name"):
        return jsonify({
            "authenticated": False,
            "auth_mode": cfg.AUTH_MODE,
            "oidc_configured": oidc.is_configured(),
        })
    db = get_db()
    perms = get_role_perms(db, session.get("role", "Staff"))
    actor = get_actor_context(db) or {}
    return jsonify({
        "authenticated": True,
        "auth_mode": cfg.AUTH_MODE,
        "oidc_configured": oidc.is_configured(),
        "csrf_token": ensure_csrf_token(),
        "username": session.get("username"),
        "staff_name": session.get("staff_name"),
        "employee_id": actor.get("employee_id", ""),
        "department": actor.get("department", ""),
        "role": session.get("role"),
        "role_keys": actor.get("role_keys", []),
        "perm_keys": sorted(actor.get("perm_keys", set())),
        "auth_method": actor.get("auth_method", "Local Password"),
        "mfa_verified": actor.get("mfa_verified", False),
        "is_admin": is_admin(),
        "permissions": perms,
        "session_id": session.get("session_id"),
        "login_time": session.get("login_time"),
    })


@app.route("/api/auth/login", methods=["POST"])
def auth_login():
    db = get_db()
    if cfg.AUTH_MODE == "oidc_only":
        return jsonify({"error": "Local password login is disabled; sign in using Corporate SSO"}), 403
    data = request.get_json(force=True)
    identifier = (data.get("username") or data.get("login_id") or "").strip().lower()
    password = data.get("password") or ""
    if not identifier or not password:
        return jsonify({"error": "Login ID / Email and password are required"}), 400
    ip = request.headers.get("X-Forwarded-For", request.remote_addr or "127.0.0.1").split(",")[0].strip()
    if not rate_limiter.allow(f"login:{ip}", 25, 60):
        record_security_event(db, "LOGIN_RATE_LIMIT", f"Rate limit hit for {identifier}", identifier)
        db.commit()
        return jsonify({"error": "Too many login attempts. Try again shortly."}), 429

    user = db.execute(
        """
        SELECT * FROM users
        WHERE deleted_at IS NULL AND COALESCE(is_active, 1) = 1
          AND (
               lower(trim(username)) = ?
            OR (login_id != '' AND lower(trim(login_id)) = ?)
            OR (email != '' AND lower(trim(email)) = ?)
            OR lower(trim(full_name)) = ?
          )
        """,
        (identifier, identifier, identifier, identifier),
    ).fetchone()
    if not user or not check_password_hash(user["password_hash"], password):
        record_security_event(db, "LOGIN_FAILED", "Invalid credentials", identifier)
        db.commit()
        return jsonify({"error": "Invalid credentials"}), 401

    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sid = str(uuid.uuid4())[:8]
    dev = parse_device(request.headers.get("User-Agent", ""))

    db.execute(
        "INSERT INTO user_sessions (id, staff_name, role, login_time, last_seen, duration_seconds, ip_address, device_info, actions_count) VALUES (?, ?, ?, ?, ?, 0, ?, ?, 0)",
        (sid, user["full_name"], user["role"], now_iso, now_iso, ip, dev),
    )
    session.permanent = True
    session["user_id"] = user["id"]
    session["username"] = user["username"]
    session["staff_name"] = user["full_name"]
    session["role"] = user["role"]
    session["session_id"] = sid
    session["login_time"] = now_iso
    session["auth_method"] = "Local Password"
    session["mfa_verified"] = False
    session["auth_time"] = int(datetime.datetime.now(datetime.timezone.utc).timestamp())
    ensure_csrf_token()

    actor = get_actor_context(db)
    AuditService.record(db, "LOGIN", actor, details={"provider": "local", "device": dev})
    log_history(db, user["full_name"], "Session", sid, "Login", f"{user['full_name']} signed in from {dev} ({ip})")
    db.commit()
    return jsonify({"ok": True, "username": user["username"], "staff_name": user["full_name"], "role": user["role"]})


@app.route("/api/auth/change-password", methods=["POST"])
@require_login
def change_password():
    data = request.get_json(force=True)
    current_pw = data.get("current_password") or ""
    new_pw = data.get("new_password") or ""
    if len(new_pw) < 4:
        return jsonify({"error": "New password must be at least 4 characters"}), 400
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    if not user or not check_password_hash(user["password_hash"], current_pw):
        return jsonify({"error": "Current password is incorrect"}), 403
    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(new_pw), user["id"]))
    log_history(db, session["staff_name"], "Security", user["username"], "PasswordChange", f"{session['staff_name']} updated account password")
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/auth/heartbeat", methods=["POST"])
def auth_heartbeat():
    sid = session.get("session_id")
    if not sid:
        return jsonify({"ok": False})
    db = get_db()
    row = db.execute("SELECT login_time FROM user_sessions WHERE id = ?", (sid,)).fetchone()
    if row:
        now = datetime.datetime.now()
        login_dt = datetime.datetime.strptime(row["login_time"], "%Y-%m-%d %H:%M:%S")
        dur = max(0, int((now - login_dt).total_seconds()))
        db.execute("UPDATE user_sessions SET last_seen = ?, duration_seconds = ? WHERE id = ?", (now.strftime("%Y-%m-%d %H:%M:%S"), dur, sid))
        db.commit()
    return jsonify({"ok": True})


@app.route("/api/auth/logout", methods=["POST"])
def auth_logout():
    sid = session.get("session_id")
    staff = session.get("staff_name")
    if sid and staff:
        db = get_db()
        actor = get_actor_context(db)
        row = db.execute("SELECT login_time FROM user_sessions WHERE id = ?", (sid,)).fetchone()
        now = datetime.datetime.now()
        now_iso = now.strftime("%Y-%m-%d %H:%M:%S")
        dur = 0
        if row:
            login_dt = datetime.datetime.strptime(row["login_time"], "%Y-%m-%d %H:%M:%S")
            dur = max(0, int((now - login_dt).total_seconds()))
        db.execute("UPDATE user_sessions SET last_seen = ?, logout_time = ?, duration_seconds = ? WHERE id = ?", (now_iso, now_iso, dur, sid))
        AuditService.record(db, "LOGOUT", actor or {"full_name": staff}, details={"duration_seconds": dur})
        log_history(db, staff, "Session", sid, "Logout", f"{staff} signed out (duration: {dur // 60}m {dur % 60}s)")
        db.commit()
    session.clear()
    return jsonify({"ok": True})


# ── Custom RBAC Roles, Permissions & User Management ─────────────────────────
@app.route("/api/rbac/roles", methods=["GET"])
@require_perm("rbac", "read")
def list_roles():
    db = get_db()
    roles = [dict(r) for r in db.execute("SELECT * FROM roles ORDER BY id").fetchall()]
    for r in roles:
        r["permissions"] = get_role_perms(db, r["name"])
    return jsonify({"roles": roles, "pages": [{"key": k, "label": lbl} for k, lbl in ALL_PAGES]})


@app.route("/api/rbac/roles", methods=["POST"])
@require_perm("rbac", "write")
def create_role():
    data = request.get_json(force=True)
    name = (data.get("name") or "").strip()
    desc = (data.get("description") or "").strip()
    if not name:
        return jsonify({"error": "Role name is required"}), 400
    db = get_db()
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        db.execute("INSERT INTO roles (name, description, is_system, created_at) VALUES (?, ?, 0, ?)", (name, desc, now_iso))
        for pkey, _ in ALL_PAGES:
            db.execute("INSERT OR IGNORE INTO role_permissions (role_name, page_key, can_read, can_write, can_delete, can_approve) VALUES (?, ?, ?, 0, 0, 0)", (name, pkey, 1 if pkey == "dashboard" else 0))
        log_history(db, session["staff_name"], "RBAC", name, "CreateRole", f"Created RBAC role '{name}'")
        db.commit()
    except sqlite3.IntegrityError:
        return jsonify({"error": "Role already exists"}), 409
    return jsonify({"ok": True})


@app.route("/api/rbac/roles/<role_name>/permissions", methods=["PUT"])
@require_perm("rbac", "write")
def update_role_permissions(role_name):
    data = request.get_json(force=True)
    perms = data.get("permissions") or {}
    db = get_db()
    old_perms = get_role_perms(db, role_name)
    for pkey, _ in ALL_PAGES:
        p = perms.get(pkey, {})
        db.execute(
            """
            INSERT OR REPLACE INTO role_permissions (role_name, page_key, can_read, can_write, can_delete, can_approve)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (role_name, pkey, int(bool(p.get("read"))), int(bool(p.get("write"))), int(bool(p.get("delete"))), int(bool(p.get("approve")))),
        )
    log_history(db, session["staff_name"], "RBAC", role_name, "UpdatePermissions", f"Updated page permissions for role '{role_name}'", old_perms, perms)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/users", methods=["GET"])
@require_perm("rbac", "read")
def list_users():
    db = get_db()
    return jsonify([dict(r) for r in db.execute("SELECT id, username, login_id, email, full_name, role, created_at FROM users ORDER BY role, full_name").fetchall()])


@app.route("/api/users", methods=["POST"])
@require_perm("rbac", "write")
def create_user():
    data = request.get_json(force=True)
    login_id = (data.get("login_id") or data.get("username") or "").strip().lower()
    uname = (data.get("username") or login_id).strip().lower()
    email = (data.get("email") or "").strip().lower()
    fname = (data.get("full_name") or "").strip()
    role = (data.get("role") or "Staff").strip()
    pw = data.get("password") or DEFAULT_STAFF_PW
    if not uname or not fname:
        return jsonify({"error": "Login ID and Full Name are required"}), 400
    db = get_db()
    if email and db.execute("SELECT 1 FROM users WHERE lower(email) = ?", (email,)).fetchone():
        return jsonify({"error": "Email ID already exists"}), 409
    if login_id and db.execute("SELECT 1 FROM users WHERE lower(login_id) = ? OR lower(username) = ?", (login_id, login_id)).fetchone():
        return jsonify({"error": "Login ID already exists"}), 409
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    u_uuid = str(uuid.uuid4())
    emp_id = (data.get("employee_id") or "").strip()
    dept = (data.get("department") or "IT Operations").strip()
    try:
        cur = db.execute(
            "INSERT INTO users (user_uuid, username, login_id, email, full_name, employee_id, department, password_hash, role, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (u_uuid, uname, login_id, email, fname, emp_id, dept, generate_password_hash(pw), role, now_iso, now_iso),
        )
        new_uid = cur.lastrowid
        if not emp_id:
            db.execute("UPDATE users SET employee_id = ? WHERE id = ?", (f"EMP-{new_uid:05d}", new_uid))
        r_row = db.execute("SELECT id FROM roles WHERE name = ? OR role_key = ?", (role, role)).fetchone()
        if r_row:
            db.execute("INSERT OR IGNORE INTO user_roles (user_id, role_id, granted_by, granted_at) VALUES (?, ?, ?, ?)", (new_uid, r_row["id"], session.get("username", "admin"), now_iso))
        db.execute("INSERT OR IGNORE INTO dropdown_lists (list_name, value) VALUES ('Staff', ?)", (fname,))
        log_history(db, session["staff_name"], "Users", uname, "Create", f"Created user {fname} (Login ID: {login_id}, Email: {email or '—'}, Role: {role})")
        db.commit()
    except sqlite3.IntegrityError:
        return jsonify({"error": "Username or Login ID already exists"}), 409
    return jsonify({"ok": True})


@app.route("/api/users/<int:uid>", methods=["PUT"])
@require_perm("rbac", "write")
def update_user_profile(uid):
    data = request.get_json(force=True)
    uname = (data.get("username") or "").strip().lower()
    login_id = (data.get("login_id") or uname).strip().lower()
    email = (data.get("email") or "").strip().lower()
    fname = (data.get("full_name") or "").strip()
    role = (data.get("role") or "User").strip()
    if not uname or not fname:
        return jsonify({"error": "Username and Full Name are required"}), 400
    db = get_db()
    old = db.execute("SELECT id, username, login_id, email, full_name, role FROM users WHERE id = ?", (uid,)).fetchone()
    if not old:
        return jsonify({"error": "User not found"}), 404
    old_d = dict(old)
    if email and db.execute("SELECT 1 FROM users WHERE lower(email) = ? AND id != ?", (email, uid)).fetchone():
        return jsonify({"error": "Email ID already in use"}), 409
    try:
        now_ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db.execute(
            "UPDATE users SET username = ?, login_id = ?, email = ?, full_name = ?, role = ?, updated_at = ? WHERE id = ?",
            (uname, login_id, email, fname, role, now_ts, uid),
        )
        r_row = db.execute("SELECT id FROM roles WHERE name = ? OR role_key = ?", (role, role)).fetchone()
        if r_row:
            db.execute("DELETE FROM user_roles WHERE user_id = ?", (uid,))
            db.execute("INSERT OR IGNORE INTO user_roles (user_id, role_id, granted_by, granted_at) VALUES (?, ?, ?, ?)", (uid, r_row["id"], session.get("username", "admin"), now_ts))
        db.execute("INSERT OR IGNORE INTO dropdown_lists (list_name, value) VALUES ('Staff', ?)", (fname,))
        log_history(db, session["staff_name"], "Users", uname, "UpdateProfile", f"Updated profile for {fname}", old_d, {"username": uname, "login_id": login_id, "email": email, "full_name": fname, "role": role})
        db.commit()
    except sqlite3.IntegrityError:
        return jsonify({"error": "Username already exists"}), 409
    return jsonify({"ok": True})


@app.route("/api/users/<int:uid>/role", methods=["PUT"])
@require_perm("rbac", "write")
def update_user_role(uid):
    data = request.get_json(force=True)
    role = (data.get("role") or "").strip()
    db = get_db()
    u = db.execute("SELECT username, role FROM users WHERE id = ?", (uid,)).fetchone()
    if not u:
        return jsonify({"error": "User not found"}), 404
    db.execute("UPDATE users SET role = ?, updated_at = ? WHERE id = ?", (role, datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), uid))
    r_row = db.execute("SELECT id FROM roles WHERE name = ? OR role_key = ?", (role, role)).fetchone()
    if r_row:
        db.execute("DELETE FROM user_roles WHERE user_id = ?", (uid,))
        db.execute("INSERT OR IGNORE INTO user_roles (user_id, role_id, granted_by, granted_at) VALUES (?, ?, ?, ?)", (uid, r_row["id"], session.get("username", "admin"), datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    actor = get_actor_context(db)
    AuditService.record(db, "USER_ROLE_CHANGED", actor, details={"target_username": u["username"], "old_role": u["role"], "new_role": role})
    log_history(db, session["staff_name"], "Users", u["username"], "UpdateRole", f"Changed {u['username']} role from {u['role']} to {role}")
    db.commit()
    return jsonify({"ok": True})


def _check_reset_current_password(db, target_uid, current_pw):
    if not current_pw:
        return None, ("Current password is required", 400)
    target = db.execute("SELECT id, username, password_hash FROM users WHERE id = ?", (target_uid,)).fetchone()
    if not target:
        return None, ("User not found", 404)
    actor = db.execute("SELECT id, password_hash FROM users WHERE id = ?", (session.get("user_id"),)).fetchone()
    valid_target = check_password_hash(target["password_hash"], current_pw)
    valid_actor = bool(actor and target["id"] != actor["id"] and check_password_hash(actor["password_hash"], current_pw))
    if not valid_target and not valid_actor:
        return None, ("Current password is incorrect", 403)
    return target, None


@app.route("/api/users/<int:uid>/verify-current-password", methods=["POST"])
@require_perm("rbac", "write")
def verify_user_current_password(uid):
    data = request.get_json(force=True)
    current_pw = data.get("current_password") or ""
    db = get_db()
    target, err = _check_reset_current_password(db, uid, current_pw)
    if err:
        return jsonify({"error": err[0]}), err[1]
    return jsonify({"ok": True, "username": target["username"]})


@app.route("/api/users/<int:uid>/reset-password", methods=["POST"])
@require_perm("rbac", "write")
def reset_user_password(uid):
    data = request.get_json(force=True)
    current_pw = data.get("current_password") or ""
    pw = data.get("new_password") or ""
    if len(pw) < 4:
        return jsonify({"error": "New password must be at least 4 characters"}), 400
    db = get_db()
    u, err = _check_reset_current_password(db, uid, current_pw)
    if err:
        return jsonify({"error": err[0]}), err[1]
    db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (generate_password_hash(pw), uid))
    log_history(db, session["staff_name"], "Users", u["username"], "ResetPassword", f"Reset password for {u['username']}")
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/users/<int:uid>", methods=["DELETE"])
@require_perm("rbac", "delete")
def delete_user(uid):
    if uid == session.get("user_id"):
        return jsonify({"error": "Cannot delete your own active account"}), 400
    db = get_db()
    u = db.execute("SELECT username FROM users WHERE id = ?", (uid,)).fetchone()
    if not u:
        return jsonify({"error": "User not found"}), 404
    db.execute("DELETE FROM users WHERE id = ?", (uid,))
    log_history(db, session["staff_name"], "Users", u["username"], "Delete", f"Deleted user {u['username']}")
    db.commit()
    return jsonify({"ok": True})


# ── Maker-Checker Approval Workflow ──────────────────────────────────────────
def queue_approval(db, section, record_id, action, summary, payload_obj, before_obj=None):
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cur = db.execute(
        """
        INSERT INTO pending_approvals (requested_by, requested_username, requested_at, section, record_id, action, summary, payload_json, before_json, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending')
        """,
        (
            session["staff_name"], session["username"], now_iso, section, str(record_id or ""), action, summary,
            json.dumps(payload_obj, default=str),
            json.dumps(before_obj, default=str) if before_obj is not None else None,
        ),
    )
    log_history(db, session["staff_name"], section, record_id or "NEW", "ApprovalRequested", f"Submitted for approval: {summary}", before_obj, payload_obj)
    db.commit()
    return jsonify({"ok": True, "pending_approval": True, "approval_id": cur.lastrowid, "message": "Change submitted for Admin approval"})


@app.route("/api/approvals", methods=["GET"])
@require_perm("approvals", "read")
def list_approvals():
    db = get_db()
    rows = [dict(r) for r in db.execute("SELECT * FROM pending_approvals ORDER BY CASE WHEN status='Pending' THEN 0 ELSE 1 END, id DESC LIMIT 200").fetchall()]
    return jsonify(rows)


@app.route("/api/approvals/<int:aid>/decide", methods=["POST"])
@require_perm("approvals", "approve")
def decide_approval(aid):
    data = request.get_json(force=True)
    decision = data.get("decision")
    note = (data.get("note") or "").strip()
    if decision not in ("Approved", "Rejected"):
        return jsonify({"error": "Decision must be Approved or Rejected"}), 400

    db = get_db()
    req_row = db.execute("SELECT * FROM pending_approvals WHERE id = ?", (aid,)).fetchone()
    if not req_row:
        return jsonify({"error": "Approval request not found"}), 404
    if req_row["status"] != "Pending":
        return jsonify({"error": "Already reviewed"}), 400

    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    payload = json.loads(req_row["payload_json"]) if req_row["payload_json"] else {}

    if decision == "Approved":
        sec = req_row["section"]
        act = req_row["action"]
        rec_id = req_row["record_id"]
        owner = req_row["requested_username"]

        if sec == "IT Assets":
            if act == "Create":
                _apply_create_asset(db, payload, owner)
            elif act == "Update":
                _apply_update_asset(db, int(rec_id), payload)
            elif act == "Delete":
                db.execute("DELETE FROM assets WHERE id = ?", (int(rec_id),))
            elif act == "MoveToScrap":
                _apply_asset_scrap(db, int(rec_id), payload, session["staff_name"])
            elif act == "AssetAssign":
                _apply_asset_assign(db, int(rec_id), payload)
        elif sec in ("Standby", "Standby & Temp"):
            if act in ("StandbyIssue", "LoanerIssue"):
                _apply_issue_loaner(db, int(rec_id), payload)
            elif act in ("ReturnedToStock", "LoanerReturn"):
                _apply_return_stock(db, int(rec_id), req_row["requested_by"])
            elif act in ("StandbyExtend", "LoanerExtend"):
                _apply_extend_loaner(db, int(rec_id))
        elif sec == "Storage":
            if act == "Create":
                _apply_create_storage(db, payload, owner)
            elif act == "Update":
                _apply_update_storage(db, int(rec_id), payload)
            elif act == "Delete":
                db.execute("DELETE FROM storage_items WHERE id = ?", (int(rec_id),))
            elif act == "MoveToScrap":
                _apply_storage_scrap(db, int(rec_id), payload, session["staff_name"])
            elif act == "StorageAssign":
                _apply_storage_assign(db, int(rec_id), payload, owner)
        elif sec == "Asset Movement" and act == "AssetMove":
            _apply_asset_movement(db, int(rec_id))
        elif sec == "Shift Handover" and act == "Create":
            _apply_create_handover(db, payload, owner)
    elif decision == "Rejected":
        if req_row["section"] == "Asset Movement" and req_row["action"] == "AssetMove":
            db.execute("UPDATE asset_movements SET status = 'Rejected' WHERE id = ?", (int(req_row["record_id"]),))

    db.execute(
        "UPDATE pending_approvals SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
        (decision, session["staff_name"], now_iso, note, aid),
    )
    log_history(db, session["staff_name"], "Approvals", aid, decision, f"{decision} request #{aid} ({req_row['summary']})" + (f" — {note}" if note else ""))
    db.commit()
    return jsonify({"ok": True})


# ── Alerts System API ────────────────────────────────────────────────────────
@app.route("/api/alerts", methods=["GET"])
@require_login
def get_alerts():
    db = get_db()
    alerts = []

    if has_perm("approvals", "approve"):
        pend = db.execute("SELECT COUNT(*) FROM pending_approvals WHERE status = 'Pending'").fetchone()[0]
        if pend > 0:
            alerts.append({
                "severity": "high", "type": "Approval Pending",
                "title": f"{pend} change request(s) awaiting review",
                "detail": "Open the Approvals page to approve or reject pending changes.",
                "target_tab": "approvals", "target_search": "", "record_type": "approvals",
            })

    if is_admin():
        for h in [dict(r) for r in db.execute("SELECT * FROM shift_handovers ORDER BY handover_date DESC, id DESC LIMIT 20").fetchall()]:
            done = sum(1 for k in ("it_store_checked", "pedestals_checked", "inventory_updated", "open_tickets_reviewed") if "Done" in (h.get(k) or ""))
            pct = round((done / 4) * 100)
            if pct < 50:
                alerts.append({
                    "severity": "high",
                    "type": "Handover Investigation",
                    "title": f"{h['handover_date']} - {h['outgoing_person'] or 'Unknown'} ({pct}%)",
                    "detail": f"Checklist below 50% ({done}/4 done). Missing: {h['missing_items'] or 'None'} | Damaged: {h['damaged_items'] or 'None'}",
                    "target_tab": "handover", "target_search": h["handover_date"], "record_id": h["id"], "record_type": "handover",
                })

    # Show user their own pending/rejected submissions
    my_reqs = db.execute(
        "SELECT id, summary, status, review_note FROM pending_approvals WHERE requested_username = ? AND status IN ('Pending', 'Rejected') ORDER BY id DESC LIMIT 5",
        (session.get("username", ""),),
    ).fetchall()
    for mr in my_reqs:
        alerts.append({
            "severity": "medium" if mr["status"] == "Pending" else "high",
            "type": f"Request {mr['status']}",
            "title": mr["summary"],
            "detail": mr["review_note"] or ("Awaiting Admin review" if mr["status"] == "Pending" else "Rejected by Admin"),
            "target_tab": "approvals", "target_search": "", "record_id": mr["id"], "record_type": "approvals",
        })

    iv = get_audit_interval_days()
    for s in [dict(r) for r in db.execute("SELECT * FROM storage_items").fetchall()]:
        avail = max(0, (s["quantity"] or 0) - (s["issued_allocated"] or 0))
        min_s = s["minimum_stock"] or 0
        if avail < min_s:
            alerts.append({
                "severity": "high", "type": "Low Stock",
                "title": f"{s['storage_id']} - {s['item_description'] or s['category']}",
                "detail": f"Available: {avail} (Min: {min_s}) at {s['location']}",
                "target_tab": "storage", "target_search": s["storage_id"], "record_id": s["id"], "record_type": "storage",
            })
        acc_ver = compute_verification(s.get("last_checked"), "Active", s.get("audit_pending", 0), iv)
        if acc_ver in ("Overdue", "Never", "Pending"):
            alerts.append({
                "severity": "medium", "type": "Accessory Audit Due",
                "title": f"{s['storage_id']} - {s['item_description'] or s['category']}",
                "detail": f"Status: {acc_ver} (Last checked: {s.get('last_checked') or 'Never'})",
                "target_tab": "audit", "target_search": s["storage_id"], "record_id": s["id"], "record_type": "audit_acc",
            })

    pend_audit = db.execute("SELECT COUNT(*) FROM assets WHERE status != 'Scrap' AND COALESCE(audit_pending, 0) = 1").fetchone()[0]
    if pend_audit > 0:
        alerts.append({
            "severity": "high",
            "type": "Audit Pending",
            "title": f"{pend_audit} IT Asset(s) awaiting shift audit",
            "detail": "Shift handover was logged without completing the Audit. Complete verification on the Audit page.",
            "target_tab": "audit", "target_search": "", "record_type": "audit_asset",
        })

    for a in [dict(r) for r in db.execute("SELECT * FROM assets").fetchall()]:
        ver = compute_verification(a["last_verified"], a["status"], a.get("audit_pending", 0), iv)
        if ver in ("Overdue", "Never", "Pending"):
            alerts.append({
                "severity": "medium", "type": "Verification Due",
                "title": f"{a['asset_id']} - {a['item_description']}",
                "detail": f"Status: {ver} (Last verified: {a['last_verified'] or 'Never'})",
                "target_tab": "audit", "target_search": a["asset_id"], "record_id": a["id"], "record_type": "audit_asset",
            })
        if a["status"] in ("Standby", "Temporary"):
            days_left, due_label = compute_due_info(a["expected_return"])
            if days_left is not None and days_left <= 2:
                alerts.append({
                    "severity": "high" if days_left <= 0 else "medium", "type": "Return Due Reminder",
                    "title": f"{a['asset_id']} - {a['assigned_to'] or 'Unassigned'}",
                    "detail": f"{due_label} (Due: {a['expected_return']})",
                    "target_tab": "standby", "target_search": a["asset_id"], "record_id": a["id"], "record_type": "asset",
                })
        if a["status"] in ("Faulty", "Under Repair"):
            alerts.append({
                "severity": "medium", "type": a["status"],
                "title": f"{a['asset_id']} - {a['item_description']}",
                "detail": f"Condition: {a['condition']} at {a['location']}",
                "target_tab": "assets", "target_search": a["asset_id"], "record_id": a["id"], "record_type": "asset",
            })
        if a["status"] != "Scrap" and (a.get("warranty_end") or "").strip():
            wdays, wlbl = compute_due_info(a.get("warranty_end"))
            if wdays is not None and wdays <= 30:
                alerts.append({
                    "severity": "high" if wdays < 0 else "medium",
                    "type": "Warranty Expired" if wdays < 0 else "Warranty Expiring",
                    "title": f"{a['asset_id']} - {a['item_description']}",
                    "detail": f"{wlbl} (Warranty End: {a['warranty_end']}{', AMC: ' + a['amc_vendor'] if a.get('amc_vendor') else ''})",
                    "target_tab": "assets", "target_search": a["asset_id"], "record_id": a["id"], "record_type": "asset",
                })

    return jsonify({"count": len(alerts), "alerts": alerts})


# ── Complete Excel-Parity Dashboard API ──────────────────────────────────────
@app.route("/api/dashboard", methods=["GET"])
@require_perm("dashboard", "read")
def get_dashboard():
    db = get_db()
    assets = [_row_to_asset(r) for r in db.execute("SELECT * FROM assets").fetchall()]
    storage = [_row_to_storage(r) for r in db.execute("SELECT * FROM storage_items").fetchall()]
    handovers = [dict(r) for r in db.execute("SELECT * FROM shift_handovers ORDER BY handover_date DESC, id DESC").fetchall()]

    it_total = sum(a["quantity"] or 0 for a in assets if a["status"] != "Scrap")
    store_total = sum(s["quantity"] or 0 for s in storage)
    store_issued = sum(s["issued_allocated"] or 0 for s in storage)
    store_avail = sum(max(0, (s["quantity"] or 0) - (s["issued_allocated"] or 0)) for s in storage)

    it_in_use = sum(a["quantity"] or 0 for a in assets if a["status"] == "In Use")
    it_in_stock = sum(a["quantity"] or 0 for a in assets if a["status"] == "In Stock")
    it_faulty = sum(a["quantity"] or 0 for a in assets if a["status"] in ("Faulty", "Under Repair"))
    in_use = it_in_use + store_issued
    in_stock = it_in_stock + store_avail
    standby_temp = sum(a["quantity"] or 0 for a in assets if a["status"] in ("Standby", "Temporary", "Replacement"))
    faulty_repair = it_faulty + sum(
        s["quantity"] or 0 for s in storage if s["condition"] in ("Faulty", "Damaged")
    )
    scrapped = sum(a["quantity"] or 0 for a in assets if a["status"] == "Scrap")
    low_stock = sum(1 for s in storage if s["stock_status"] == "LOW")
    ver_due = sum(1 for a in assets if a["status"] != "Scrap" and a["verification"] in ("Overdue", "Never", "Pending"))
    acc_ver_due = sum(1 for s in storage if s["verification"] in ("Overdue", "Never", "Pending"))

    overdue_returns = sum(1 for a in assets if a["listed_in"] == "Standby" and a["due_days_left"] is not None and a["due_days_left"] < 0)
    due_soon_returns = sum(1 for a in assets if a["listed_in"] == "Standby" and a["due_days_left"] is not None and 0 <= a["due_days_left"] <= 2)

    total_combined = it_total + store_total
    utilization_pct = round((in_use / total_combined) * 100, 1) if total_combined else 0
    verified_ok = sum(1 for a in assets if a["status"] != "Scrap" and a["verification"] == "OK") + sum(1 for s in storage if s["verification"] == "OK")
    total_auditable = len([a for a in assets if a["status"] != "Scrap"]) + len(storage)
    verified_pct = round((verified_ok / total_auditable) * 100, 1) if total_auditable else 100
    stock_health_pct = round(((len(storage) - low_stock) / len(storage)) * 100, 1) if storage else 100
    fault_rate_pct = round((faulty_repair / total_combined) * 100, 1) if total_combined else 0
    scrap_rate_pct = round((scrapped / it_total) * 100, 1) if it_total else 0

    ages = []
    age_buckets_map = {"< 1 Yr": 0, "1-2 Yrs": 0, "2-3 Yrs": 0, "3+ Yrs": 0, "No Date": 0}
    warranty_valid = warranty_soon = warranty_expired = warranty_unset = 0
    total_asset_value = 0.0
    today = datetime.date.today()
    for a in assets:
        if a.get("status") == "Scrap":
            continue
        qty = a.get("quantity") or 1
        raw_cost = str(a.get("cost") or "").replace(",", "").replace("$", "").replace("₹", "").strip()
        try:
            if raw_cost:
                total_asset_value += max(0.0, float(raw_cost)) * qty
        except ValueError:
            pass
        ws = a.get("warranty_status") or ""
        if ws == "Valid":
            warranty_valid += qty
        elif ws == "Expiring Soon":
            warranty_soon += qty
        elif ws == "Expired":
            warranty_expired += qty
        else:
            warranty_unset += qty
        if a.get("purchase_date"):
            try:
                pdt = datetime.datetime.strptime(a["purchase_date"][:10], "%Y-%m-%d").date()
                yrs = max(0.0, round((today - pdt).days / 365.25, 1))
                ages.append(yrs)
                if yrs < 1.0:
                    age_buckets_map["< 1 Yr"] += qty
                elif yrs < 2.0:
                    age_buckets_map["1-2 Yrs"] += qty
                elif yrs < 3.0:
                    age_buckets_map["2-3 Yrs"] += qty
                else:
                    age_buckets_map["3+ Yrs"] += qty
            except ValueError:
                age_buckets_map["No Date"] += qty
        else:
            age_buckets_map["No Date"] += qty
    avg_age_yrs = round(sum(ages) / len(ages), 1) if ages else 0
    oldest_age_yrs = round(max(ages), 1) if ages else 0
    aging_3plus = age_buckets_map["3+ Yrs"]
    age_buckets = [{"label": k, "count": v} for k, v in age_buckets_map.items()]

    last_ho = handovers[0] if handovers else None
    ho_checks_done = sum(1 for k in ("it_store_checked", "pedestals_checked", "inventory_updated", "open_tickets_reviewed") if last_ho and "Done" in (last_ho.get(k) or ""))
    missing_damaged = sum(1 for h in handovers if (h.get("missing_items") or "").strip() or (h.get("damaged_items") or "").strip())

    def count_by(rows, key, exclude_scrap=False):
        agg = {}
        for r in rows:
            if exclude_scrap and r.get("status") == "Scrap":
                continue
            k = r.get(key) or "Unspecified"
            agg[k] = agg.get(k, 0) + (r.get("quantity") or 0)
        return sorted(agg.items(), key=lambda x: x[1], reverse=True)

    # Ageing by purchase year
    year_agg = {}
    for a in assets:
        yr = (a.get("purchase_date") or "")[:4] or "Unknown"
        year_agg[yr] = year_agg.get(yr, 0) + (a.get("quantity") or 0)

    # Verification breakdown
    ver_agg = {}
    for a in assets:
        v = a["verification"]
        ver_agg[v] = ver_agg.get(v, 0) + 1

    # Scrap reasons
    scrap_agg = {}
    for a in assets:
        if a["status"] == "Scrap":
            sr = a.get("scrap_reason") or "Unspecified"
            scrap_agg[sr] = scrap_agg.get(sr, 0) + (a.get("quantity") or 0)

    iv_days = get_audit_interval_days(db)
    lbl_row = db.execute("SELECT value FROM app_settings WHERE key = 'audit_interval_label'").fetchone()
    iv_label = (lbl_row["value"] if lbl_row and lbl_row["value"] else f"{iv_days} Day{'s' if iv_days != 1 else ''}")

    activity_days = []
    if iv_days == 1:
        today_str_d = today.strftime("%Y-%m-%d")
        for hr in range(0, 24, 3):
            hrs = [f"{today_str_d} {h:02d}:" for h in range(hr, hr + 3)]
            total_c = sum(db.execute("SELECT COUNT(*) FROM history_logs WHERE timestamp LIKE ?", (f"{p}%",)).fetchone()[0] for p in hrs)
            audit_c = sum(db.execute("SELECT COUNT(*) FROM history_logs WHERE timestamp LIKE ? AND action LIKE 'Audit%'", (f"{p}%",)).fetchone()[0] for p in hrs)
            activity_days.append({"date": f"{hr:02d}:00", "count": total_c, "audit_count": audit_c})
    elif iv_days <= 31:
        for i in range(iv_days - 1, -1, -1):
            d_str = (today - datetime.timedelta(days=i)).strftime("%Y-%m-%d")
            cnt = db.execute("SELECT COUNT(*) FROM history_logs WHERE timestamp LIKE ?", (f"{d_str}%",)).fetchone()[0]
            audit_c = db.execute("SELECT COUNT(*) FROM history_logs WHERE timestamp LIKE ? AND action LIKE 'Audit%'", (f"{d_str}%",)).fetchone()[0]
            activity_days.append({"date": d_str[5:], "count": cnt, "audit_count": audit_c})
    else:
        import math
        step = max(2, math.ceil(iv_days / 12))
        start_d = today - datetime.timedelta(days=iv_days - 1)
        cur_d = start_d
        while cur_d <= today:
            end_d = min(today, cur_d + datetime.timedelta(days=step - 1))
            s_str = cur_d.strftime("%Y-%m-%d")
            e_str = end_d.strftime("%Y-%m-%d") + " 23:59:59"
            cnt = db.execute("SELECT COUNT(*) FROM history_logs WHERE timestamp >= ? AND timestamp <= ?", (s_str, e_str)).fetchone()[0]
            audit_c = db.execute("SELECT COUNT(*) FROM history_logs WHERE timestamp >= ? AND timestamp <= ? AND action LIKE 'Audit%'", (s_str, e_str)).fetchone()[0]
            activity_days.append({"date": cur_d.strftime("%m-%d"), "count": cnt, "audit_count": audit_c})
            cur_d = end_d + datetime.timedelta(days=1)

    pending_approvals_cnt = db.execute("SELECT COUNT(*) FROM pending_approvals WHERE status = 'Pending'").fetchone()[0]

    today_str = today.strftime("%Y-%m-%d")
    active_non_scrap = [a for a in assets if a["status"] != "Scrap"]
    audit_total_active = len(active_non_scrap) + len(storage)
    audit_today_count = sum(1 for a in active_non_scrap if a.get("last_verified") == today_str and not a.get("audit_pending")) + sum(1 for s in storage if s.get("last_checked") == today_str and not s.get("audit_pending"))
    audit_today_pct = round((audit_today_count / audit_total_active) * 100, 1) if audit_total_active else 100
    audit_pending_count = sum(1 for a in active_non_scrap if a.get("audit_pending")) + sum(1 for s in storage if s.get("audit_pending"))
    permanent_assigned = sum(a["quantity"] or 0 for a in active_non_scrap if a["status"] == "In Use" and (a.get("assigned_to") or "").strip() not in ("", "IT Storage"))

    assignee_agg = {}
    for a in active_non_scrap:
        if a["status"] == "In Use":
            emp = (a.get("assigned_to") or "").strip()
            if emp and emp != "IT Storage":
                assignee_agg[emp] = assignee_agg.get(emp, 0) + (a.get("quantity") or 0)
    top_assignees = sorted(assignee_agg.items(), key=lambda x: x[1], reverse=True)[:8]

    handover_trend = []
    for h in reversed(handovers[:7]):
        done_c = sum(1 for k in ("it_store_checked", "pedestals_checked", "inventory_updated", "open_tickets_reviewed") if "Done" in (h.get(k) or ""))
        handover_trend.append({"date": (h.get("handover_date") or "")[5:], "pct": round((done_c / 4) * 100), "person": h.get("outgoing_person") or ""})

    movements_total = db.execute("SELECT COUNT(*) FROM asset_movements").fetchone()[0]
    movements_pending = db.execute("SELECT COUNT(*) FROM asset_movements WHERE status = 'Pending'").fetchone()[0]
    maint_active = db.execute("SELECT COUNT(*) FROM maintenance_logs WHERE status = 'In Service'").fetchone()[0]
    warranty_expiring = sum(1 for a in active_non_scrap if a.get("warranty_status") in ("Expired", "Expiring Soon"))
    recent_movements = [dict(r) for r in db.execute("SELECT id, movement_date, source_type, asset_id, item_description, quantity, from_location, to_location, dc_number, status FROM asset_movements ORDER BY id DESC LIMIT 5").fetchall()]
    recent_activity = [dict(r) for r in db.execute("SELECT id, timestamp, staff_name, section, record_id, action, summary FROM history_logs ORDER BY id DESC LIMIT 6").fetchall()]

    attention_items = []
    for s in storage:
        if s["stock_status"] == "LOW":
            attention_items.append({"kind": "Low Stock", "severity": "high", "label": f"{s['storage_id']} - {s['item_description'] or s['category']}", "meta": f"Avail: {s['available_stock']} / Min: {s['minimum_stock']}", "tab": "storage", "id": s["id"]})
    for a in active_non_scrap:
        if a["listed_in"] == "Standby" and a["due_days_left"] is not None and a["due_days_left"] <= 2:
            attention_items.append({"kind": "Standby Due", "severity": "high" if a["due_days_left"] < 0 else "medium", "label": f"{a['asset_id']} ({a.get('assigned_to') or 'Unassigned'})", "meta": a["due_label"], "tab": "standby", "id": a["id"]})
        if a.get("warranty_status") in ("Expired", "Expiring Soon"):
            attention_items.append({"kind": a["warranty_status"], "severity": "high" if a["warranty_status"] == "Expired" else "medium", "label": f"{a['asset_id']} - {a.get('item_description') or a['category']}", "meta": f"Warranty: {a.get('warranty_end')}", "tab": "assets", "id": a["id"]})

    return jsonify({
        "kpis": {
            "total_assets": total_combined,
            "it_assets_qty": it_total,
            "it_assets_records": len(active_non_scrap),
            "it_in_use": it_in_use,
            "it_in_stock": it_in_stock,
            "it_faulty": it_faulty,
            "storage_qty": store_total,
            "storage_skus": len(storage),
            "store_avail": store_avail,
            "store_issued": store_issued,
            "acc_ver_due": acc_ver_due,
            "combined_ver_due": ver_due + acc_ver_due,
            "in_use": in_use,
            "in_stock": in_stock,
            "standby_temp": standby_temp,
            "faulty_repair": faulty_repair,
            "scrapped": scrapped,
            "low_stock": low_stock,
            "verification_due": ver_due,
            "overdue_returns": overdue_returns,
            "due_soon_returns": due_soon_returns,
            "last_handover_date": last_ho["handover_date"] if last_ho else "None",
            "handover_checklist": f"{ho_checks_done}/4" if last_ho else "0/4",
            "missing_damaged": missing_damaged,
            "utilization_pct": utilization_pct,
            "verified_pct": verified_pct,
            "stock_health_pct": stock_health_pct,
            "fault_rate_pct": fault_rate_pct,
            "scrap_rate_pct": scrap_rate_pct,
            "avg_age_yrs": avg_age_yrs,
            "oldest_age_yrs": oldest_age_yrs,
            "aging_3plus": aging_3plus,
            "total_asset_value": round(total_asset_value, 2),
            "warranty_valid": warranty_valid,
            "warranty_soon": warranty_soon,
            "warranty_expired": warranty_expired,
            "warranty_unset": warranty_unset,
            "pending_approvals": pending_approvals_cnt,
            "audit_today_count": audit_today_count,
            "audit_total_active": audit_total_active,
            "audit_interval_days": iv_days,
            "audit_interval_label": iv_label,
            "audit_today_pct": audit_today_pct,
            "audit_pending_count": audit_pending_count,
            "permanent_assigned": permanent_assigned,
            "movements_total": movements_total,
            "movements_pending": movements_pending,
            "maint_active": maint_active,
            "warranty_expiring": warranty_expiring,
        },
        "charts": {
            "age_buckets": age_buckets,
            "by_category": count_by([a for a in assets if a["status"] != "Scrap"] + storage, "category"),
            "by_status": count_by(assets, "status"),
            "by_condition": count_by(assets, "condition", exclude_scrap=True),
            "by_location": count_by([a for a in assets if a["status"] != "Scrap"] + storage, "location"),
            "by_purchase_year": sorted(year_agg.items()),
            "by_verification": sorted(ver_agg.items()),
            "by_scrap_reason": sorted(scrap_agg.items(), key=lambda x: x[1], reverse=True),
            "top_assignees": top_assignees,
            "handover_trend": handover_trend,
            "activity_trend": activity_days,
            "storage_stock": [
                {
                    "id": s["id"],
                    "asset_id": s.get("asset_id") or "",
                    "storage_id": s["storage_id"],
                    "label": f"{s['storage_id']} - {s['item_description'] or s['category']}",
                    "available": s["available_stock"],
                    "minimum": s["minimum_stock"] or 0,
                    "total": s["quantity"] or 0,
                    "short_by": max(0, (s["minimum_stock"] or 0) - s["available_stock"]),
                }
                for s in storage
            ],
        },
        "tables": {
            "standby_loans": [a for a in assets if a["listed_in"] == "Standby"][:8],
            "latest_handovers": [
                {
                    **h,
                    "done_count": sum(1 for k in ("it_store_checked", "pedestals_checked", "inventory_updated", "open_tickets_reviewed") if "Done" in (h.get(k) or "")),
                }
                for h in handovers[:5]
            ],
            "reorder_watchlist": [s for s in storage if s["stock_status"] == "LOW"],
            "recent_movements": recent_movements,
            "recent_activity": recent_activity,
            "attention_items": attention_items[:8],
        },
    })


# ── Assets CRUD + Ownership + Approval Integration ───────────────────────────
def _row_to_asset(r, interval_days=None):
    d = dict(r)
    iv = interval_days if interval_days is not None else get_audit_interval_days()
    d["verification"] = compute_verification(d.get("last_verified"), d.get("status"), d.get("audit_pending", 0), iv)
    d["next_audit_due"] = ""
    if d.get("last_verified") and d.get("status") != "Scrap":
        try:
            dt = datetime.datetime.strptime(d["last_verified"][:10], "%Y-%m-%d").date()
            d["next_audit_due"] = (dt + datetime.timedelta(days=iv)).strftime("%Y-%m-%d")
        except ValueError:
            pass
    d["listed_in"] = compute_listed_in(d.get("status"))
    days_left, due_label = compute_due_info(d.get("expected_return"))
    d["due_days_left"] = days_left
    d["due_label"] = due_label
    wdays, wlbl = compute_due_info(d.get("warranty_end"))
    d["warranty_days_left"] = wdays
    if not (d.get("warranty_end") or "").strip():
        d["warranty_status"] = ""
    elif wdays is not None and wdays < 0:
        d["warranty_status"] = "Expired"
    elif wdays is not None and wdays <= 30:
        d["warranty_status"] = "Expiring Soon"
    else:
        d["warranty_status"] = "Valid"
    mm = (d.get("make_model") or "").strip()
    mk = (d.get("make") or "").strip()
    md = (d.get("model") or "").strip()
    if not mk and not md and mm:
        parts = mm.split(None, 1)
        mk = parts[0]
        md = parts[1] if len(parts) > 1 else ""
    d["make"] = mk
    d["model"] = md
    if not mm and (mk or md):
        d["make_model"] = f"{mk} {md}".strip()
    return d


def _apply_create_asset(db, data, owner):
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    units = data.get("units")
    if isinstance(units, list) and len(units) > 1:
        created_ids = []
        for u in units:
            row_data = {**data, "units": None, "quantity": 1}
            if (u.get("asset_id") or "").strip():
                row_data["asset_id"] = u["asset_id"].strip()
            if (u.get("make") or "").strip():
                row_data["make"] = u["make"].strip()
            if (u.get("model") or "").strip():
                row_data["model"] = u["model"].strip()
            if (u.get("make_model") or "").strip():
                row_data["make_model"] = u["make_model"].strip()
            if (u.get("serial_number") or "").strip():
                row_data["serial_number"] = u["serial_number"].strip()
            if (u.get("condition") or "").strip():
                row_data["condition"] = u["condition"].strip()
            created_ids.append(_apply_create_asset(db, row_data, owner))
        return created_ids[0]
    norm = dict(data)
    mk = (norm.get("make") or "").strip()
    md = (norm.get("model") or "").strip()
    if mk or md:
        norm["make"] = mk
        norm["model"] = md
        norm["make_model"] = f"{mk} {md}".strip()
    elif (norm.get("make_model") or "").strip():
        parts = norm["make_model"].strip().split(None, 1)
        norm["make"] = parts[0]
        norm["model"] = parts[1] if len(parts) > 1 else ""
    fields = [
        "asset_id", "category", "item_description", "make", "model", "make_model", "serial_number",
        "quantity", "condition", "status", "site", "location", "storage_id", "assigned_to",
        "ticket_ref", "purchase_date", "warranty_end", "amc_vendor", "last_verified", "verified_by",
        "issued_date", "expected_return", "standby_purpose", "cost",
        "scrap_date", "scrap_reason", "approved_by", "disposal_method", "disposal_status", "remarks",
    ]
    vals = [norm.get(f, "" if f != "quantity" else 1) for f in fields]
    vals[7] = _fmt_int(vals[7], 1)
    cur = db.execute(f"INSERT INTO assets ({', '.join(fields)}, created_by, updated_at) VALUES ({', '.join(['?']*len(fields))}, ?, ?)", vals + [owner, now_iso])
    return cur.lastrowid


def _apply_update_asset(db, item_id, data):
    old = dict(db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone())
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    fields = [
        "asset_id", "category", "item_description", "make", "model", "make_model", "serial_number",
        "quantity", "condition", "status", "site", "location", "storage_id", "assigned_to",
        "ticket_ref", "purchase_date", "warranty_end", "amc_vendor", "last_verified", "verified_by",
        "issued_date", "expected_return", "standby_purpose", "cost",
        "scrap_date", "scrap_reason", "approved_by", "disposal_method", "disposal_status", "remarks",
    ]
    merged = {f: data.get(f, old.get(f)) for f in fields}
    if "make" in data or "model" in data:
        mk = (merged.get("make") or "").strip()
        md = (merged.get("model") or "").strip()
        merged["make"] = mk
        merged["model"] = md
        merged["make_model"] = f"{mk} {md}".strip()
    elif "make_model" in data and (merged.get("make_model") or "").strip():
        parts = merged["make_model"].strip().split(None, 1)
        merged["make"] = parts[0]
        merged["model"] = parts[1] if len(parts) > 1 else ""
    if merged.get("status") == "Scrap":
        merged["condition"] = "Scrap"
        if not (merged.get("scrap_date") or "").strip():
            merged["scrap_date"] = today_str
        if not (merged.get("scrap_reason") or "").strip():
            merged["scrap_reason"] = "Beyond repair"
        if not (merged.get("disposal_method") or "").strip():
            merged["disposal_method"] = "Recycle"
        if not (merged.get("disposal_status") or "").strip():
            merged["disposal_status"] = "Approved"
        if not (merged.get("approved_by") or "").strip():
            try:
                merged["approved_by"] = session.get("staff_name") or "Admin"
            except RuntimeError:
                merged["approved_by"] = "Admin"
    vals = [merged[f] for f in fields]
    vals[7] = _fmt_int(vals[7], 1)
    db.execute(f"UPDATE assets SET {', '.join(f'{f} = ?' for f in fields)}, audit_pending = 1, updated_at = ? WHERE id = ?", vals + [now_iso, item_id])


def _apply_issue_loaner(db, item_id, data):
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    loan_type = (data.get("status") or "Temporary").strip()
    db.execute(
        "UPDATE assets SET status = ?, assigned_to = ?, issued_date = ?, expected_return = ?, standby_purpose = ?, audit_pending = 1, updated_at = ? WHERE id = ?",
        (loan_type, data.get("assigned_to", ""), today_str, data.get("expected_return", ""), data.get("standby_purpose", ""), now_iso, item_id),
    )


def _apply_return_stock(db, item_id, actor_name):
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    row = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if row:
        a = dict(row)
        src_sid = a.get("source_storage_id")
        is_from_acc = bool(src_sid) or ((a.get("asset_id") or "").startswith("ST-") and bool(a.get("storage_id")))
        if is_from_acc:
            st = None
            if src_sid:
                st = db.execute("SELECT id FROM storage_items WHERE id = ?", (src_sid,)).fetchone()
            if not st and a.get("storage_id"):
                st = db.execute(
                    "SELECT id FROM storage_items WHERE storage_id = ? AND item_description = ? LIMIT 1",
                    (a.get("storage_id"), a.get("item_description") or ""),
                ).fetchone()
            if st:
                qty = max(1, _fmt_int(a.get("quantity"), 1))
                db.execute(
                    "UPDATE storage_items SET issued_allocated = MAX(0, COALESCE(issued_allocated, 0) - ?), last_checked = ?, checked_by = ?, updated_at = ? WHERE id = ?",
                    (qty, today_str, actor_name, now_iso, st["id"]),
                )
                sn = (a.get("serial_number") or "").strip()
                if sn:
                    db.execute(
                        "UPDATE storage_units SET status = 'Available', assigned_to = '' WHERE storage_item_id = ? AND serial_number = ? AND status = 'Issued'",
                        (st["id"], sn),
                    )
                else:
                    issued_units = db.execute(
                        "SELECT id FROM storage_units WHERE storage_item_id = ? AND status = 'Issued' ORDER BY id DESC LIMIT ?",
                        (st["id"], qty),
                    ).fetchall()
                    for iu in issued_units:
                        db.execute("UPDATE storage_units SET status = 'Available', assigned_to = '' WHERE id = ?", (iu["id"],))
            db.execute("DELETE FROM assets WHERE id = ?", (item_id,))
            return
    db.execute(
        "UPDATE assets SET status = 'In Stock', assigned_to = 'IT Storage', issued_date = '', expected_return = '', standby_purpose = '', department = '', job_title = '', manager_name = '', accessories = '', last_verified = ?, verified_by = ?, updated_at = ? WHERE id = ?",
        (today_str, actor_name, now_iso, item_id),
    )


def _apply_extend_loaner(db, item_id):
    old_d = dict(db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone())
    base_dt = datetime.date.today()
    if old_d.get("expected_return"):
        try:
            parsed = datetime.datetime.strptime(old_d["expected_return"][:10], "%Y-%m-%d").date()
            if parsed > base_dt:
                base_dt = parsed
        except ValueError:
            pass
    new_due = (base_dt + datetime.timedelta(days=7)).strftime("%Y-%m-%d")
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE assets SET expected_return = ?, updated_at = ? WHERE id = ?", (new_due, now_iso, item_id))
    return new_due


@app.route("/api/assets", methods=["GET"])
@require_perm("assets", "read")
def list_assets():
    db = get_db()
    return jsonify([_row_to_asset(r) for r in db.execute("SELECT * FROM assets ORDER BY id DESC").fetchall()])


@app.route("/api/assets", methods=["POST"])
@require_perm("assets", "write")
def create_asset():
    data = request.get_json(force=True)
    if data.get("last_verified") or data.get("verified_by"):
        data["verified_by"] = session["staff_name"]
    db = get_db()
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(db, "IT Assets", data.get("asset_id") or "NEW", "Create", f"Add asset {data.get('asset_id')} ({data.get('item_description')})", data)
    new_id = _apply_create_asset(db, data, session["username"])
    log_history(db, session["staff_name"], "IT Assets", data.get("asset_id") or new_id, "Create", f"Added asset {data.get('asset_id')} ({data.get('item_description')})", None, data)
    db.commit()
    return jsonify({"ok": True, "id": new_id})


@app.route("/api/assets/<int:item_id>", methods=["PUT"])
@require_perm("assets", "write")
def update_asset(item_id):
    data = request.get_json(force=True)
    db = get_db()
    old = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Asset not found"}), 404
    old_d = dict(old)
    if not can_edit_record(old_d.get("created_by")):
        return jsonify({"error": "Ownership restriction: you can only edit records you created. Only Admin can edit all records."}), 403
    data["checked_by"] = session["staff_name"]
    if data.get("last_verified") and data.get("last_verified") != old_d.get("last_verified"):
        data["verified_by"] = session["staff_name"]
    elif data.get("verified_by"):
        data["verified_by"] = session["staff_name"]
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(db, "IT Assets", item_id, "Update", f"Update asset {old_d['asset_id']}", data, old_d)
    _apply_update_asset(db, item_id, data)
    log_history(db, session["staff_name"], "IT Assets", old_d["asset_id"], "Update", f"Updated {old_d['asset_id']}", old_d, data)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/assets/<int:item_id>", methods=["DELETE"])
@require_perm("assets", "delete")
def delete_asset(item_id):
    db = get_db()
    old = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Not found"}), 404
    old_d = dict(old)
    if not can_edit_record(old_d.get("created_by")):
        return jsonify({"error": "Ownership restriction: only the creator or Admin can delete this record."}), 403
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(db, "IT Assets", item_id, "Delete", f"Delete asset {old_d['asset_id']}", {}, old_d)
    db.execute("DELETE FROM assets WHERE id = ?", (item_id,))
    log_history(db, session["staff_name"], "IT Assets", old_d["asset_id"], "Delete", f"Deleted asset {old_d['asset_id']}", old_d, None)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/assets/<int:item_id>/issue-loaner", methods=["POST"])
@require_perm("standby", "write")
def issue_loaner(item_id):
    data = request.get_json(force=True)
    db = get_db()
    old = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Asset not found"}), 404
    old_d = dict(old)
    if not (data.get("assigned_to") or "").strip() or not (data.get("expected_return") or "").strip():
        return jsonify({"error": "Assigned To and Expected Return Date are required"}), 400
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(db, "Standby", item_id, "StandbyIssue", f"Issue {old_d['asset_id']} to {data.get('assigned_to')} due {data.get('expected_return')}", data, old_d)
    _apply_issue_loaner(db, item_id, data)
    log_history(db, session["staff_name"], "Standby", old_d["asset_id"], "StandbyIssue", f"Issued {old_d['asset_id']} to {data.get('assigned_to')} due {data.get('expected_return')}", old_d, data)
    db.commit()
    return jsonify({"ok": True})


def _apply_asset_scrap(db, item_id, data, approver_name):
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute(
        """
        UPDATE assets
        SET status = 'Scrap', condition = 'Scrap', scrap_date = ?, scrap_reason = ?,
            approved_by = ?, disposal_method = ?, disposal_status = 'Approved',
            remarks = COALESCE(NULLIF(?, ''), remarks), updated_at = ?
        WHERE id = ?
        """,
        (today_str, data.get("scrap_reason", "Beyond repair"), approver_name, data.get("disposal_method", "Recycle"), data.get("remarks", ""), now_iso, item_id),
    )


def _apply_storage_scrap(db, item_id, data, approver_name):
    row = db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        return
    s = dict(row)
    scrap_qty = max(1, min(_fmt_int(data.get("quantity"), s["quantity"]), s["quantity"] or 1))
    remaining = max(0, (s["quantity"] or 0) - scrap_qty)
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    if remaining == 0:
        db.execute("DELETE FROM storage_items WHERE id = ?", (item_id,))
    else:
        db.execute("UPDATE storage_items SET quantity = ?, updated_at = ? WHERE id = ?", (remaining, now_iso, item_id))
    scrap_aid = s.get("asset_id") or f"SCR-{s['storage_id']}-{item_id}"
    db.execute(
        """
        INSERT INTO assets (
            asset_id, category, item_description, quantity, condition, status, location, storage_id,
            scrap_date, scrap_reason, approved_by, disposal_method, disposal_status, remarks, created_by, updated_at
        ) VALUES (?, ?, ?, ?, 'Scrap', 'Scrap', ?, ?, ?, ?, ?, ?, 'Approved', ?, ?, ?)
        """,
        (
            scrap_aid, s.get("category", ""), s.get("item_description", ""), scrap_qty,
            s.get("location", ""), s.get("storage_id", ""), today_str,
            data.get("scrap_reason", "Beyond repair"), approver_name, data.get("disposal_method", "Recycle"),
            data.get("remarks", f"Scrapped from Storage {s['storage_id']}"), s.get("created_by", "admin"), now_iso,
        ),
    )


def _apply_asset_movement(db, mov_id):
    mov = db.execute("SELECT * FROM asset_movements WHERE id = ?", (mov_id,)).fetchone()
    if not mov:
        return
    m = dict(mov)
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE asset_movements SET status = 'Completed' WHERE id = ?", (mov_id,))
    items = json.loads(m.get("items_json") or "[]")
    if items:
        for it in items:
            if it.get("source_type") == "storage" and it.get("id"):
                st = db.execute("SELECT * FROM storage_items WHERE id = ?", (int(it["id"]),)).fetchone()
                if st:
                    qty = max(1, _fmt_int(it.get("quantity"), 1))
                    new_qty = max(0, (st["quantity"] or 0) - qty)
                    db.execute("UPDATE storage_items SET quantity = ?, updated_at = ? WHERE id = ?", (new_qty, now_iso, int(it["id"])))
            elif it.get("id"):
                db.execute(
                    "UPDATE assets SET location = ?, storage_id = COALESCE(NULLIF(?, ''), storage_id), audit_pending = 1, updated_at = ? WHERE id = ?",
                    (m["to_location"], m.get("to_storage_id") or "", now_iso, int(it["id"])),
                )
        return
    if m.get("source_type") == "storage" and m.get("storage_db_id"):
        st = db.execute("SELECT * FROM storage_items WHERE id = ?", (m["storage_db_id"],)).fetchone()
        if st:
            qty = max(1, m.get("quantity") or 1)
            new_qty = max(0, (st["quantity"] or 0) - qty)
            db.execute("UPDATE storage_items SET quantity = ?, updated_at = ? WHERE id = ?", (new_qty, now_iso, m["storage_db_id"]))
    elif m.get("asset_db_id"):
        db.execute(
            "UPDATE assets SET location = ?, storage_id = COALESCE(NULLIF(?, ''), storage_id), updated_at = ? WHERE id = ?",
            (m["to_location"], m.get("to_storage_id") or "", now_iso, m["asset_db_id"]),
        )


def _save_upload(file_obj):
    if not file_obj or not file_obj.filename:
        return ""
    orig = secure_filename(file_obj.filename)
    ext = os.path.splitext(orig)[1].lower()
    if ext not in ALLOWED_EXTS:
        raise ValueError(f"Unsupported file type '{ext}'. Allowed: PDF, PNG, JPG, WEBP, EML, MSG, TXT")
    fname = f"{uuid.uuid4().hex[:8]}_{orig}"
    file_obj.save(os.path.join(UPLOAD_DIR, fname))
    return fname


def _apply_asset_assign(db, item_id, data):
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    new_status = data.get("status") or "In Use"
    assigned_to = (data.get("assigned_to") or "").strip()
    ticket_ref = (data.get("ticket_ref") or "").strip()
    expected_return = (data.get("expected_return") or "").strip()
    remarks = (data.get("remarks") or "").strip()
    issued_date = today_str if new_status in ("Standby", "Temporary", "In Use") else ""
    db.execute(
        """
        UPDATE assets
        SET status = ?, assigned_to = ?, ticket_ref = COALESCE(NULLIF(?, ''), ticket_ref),
            issued_date = ?, expected_return = ?, remarks = COALESCE(NULLIF(?, ''), remarks),
            department = COALESCE(NULLIF(?, ''), department),
            job_title = COALESCE(NULLIF(?, ''), job_title),
            manager_name = COALESCE(NULLIF(?, ''), manager_name),
            accessories = COALESCE(NULLIF(?, ''), accessories),
            audit_pending = 1,
            updated_at = ?
        WHERE id = ?
        """,
        (
            new_status, assigned_to, ticket_ref, issued_date, expected_return, remarks,
            (data.get("department") or "").strip(), (data.get("job_title") or "").strip(),
            (data.get("manager_name") or "").strip(), (data.get("accessories") or "").strip(),
            now_iso, item_id,
        ),
    )


def _apply_storage_assign(db, item_id, data, owner):
    row = db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        return
    s = dict(row)
    qty = max(1, _fmt_int(data.get("quantity"), 1))
    avail = max(0, (s["quantity"] or 0) - (s["issued_allocated"] or 0))
    qty = min(qty, avail) if avail > 0 else qty
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    db.execute(
        "UPDATE storage_items SET issued_allocated = COALESCE(issued_allocated, 0) + ?, updated_at = ? WHERE id = ?",
        (qty, now_iso, item_id),
    )
    assigned_to = (data.get("assigned_to") or "").strip()
    if not data.get("_unit_already_marked"):
        avail_units = db.execute(
            "SELECT id FROM storage_units WHERE storage_item_id = ? AND status = 'Available' ORDER BY id LIMIT ?",
            (item_id, qty),
        ).fetchall()
        for au in avail_units:
            db.execute("UPDATE storage_units SET status = 'Issued', assigned_to = ? WHERE id = ?", (assigned_to, au["id"]))
    assign_status = data.get("status") or "In Use"
    new_aid = data.get("unit_asset_id") or s.get("asset_id") or f"ST-{s['storage_id']}-{uuid.uuid4().hex[:4].upper()}"
    db.execute(
        """
        INSERT INTO assets (
            asset_id, category, item_description, make_model, serial_number, quantity, condition, status, site, location, storage_id,
            assigned_to, ticket_ref, issued_date, expected_return, standby_purpose, remarks,
            department, job_title, manager_name, accessories, source_storage_id, created_by, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            new_aid, s.get("category", ""), s.get("item_description", ""),
            data.get("make_model") or s.get("make_model", ""),
            data.get("serial_number") or s.get("serial_number", ""),
            qty, s.get("condition", "New"),
            assign_status, s.get("site") or "Bidadi - Plant", s.get("location", ""), s.get("storage_id", ""),
            (data.get("assigned_to") or "").strip(), (data.get("ticket_ref") or "").strip(),
            today_str, (data.get("expected_return") or "").strip(), (data.get("standby_purpose") or "").strip(),
            (data.get("remarks") or f"Assigned from Accessories {s['storage_id']}").strip(),
            (data.get("department") or "").strip(), (data.get("job_title") or "").strip(),
            (data.get("manager_name") or "").strip(), (data.get("accessories") or "").strip(),
            item_id, owner, now_iso,
        ),
    )


@app.route("/api/assets/<int:item_id>/assign", methods=["POST"])
@require_perm("assets", "write")
def assign_asset(item_id):
    data = request.get_json(force=True)
    if not (data.get("assigned_to") or "").strip():
        return jsonify({"error": "Assigned To is required"}), 400
    db = get_db()
    old = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Asset not found"}), 404
    old_d = dict(old)
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(
            db, "IT Assets", item_id, "AssetAssign",
            f"Assign {old_d['asset_id']} to {data.get('assigned_to')} ({data.get('status', 'In Use')})",
            data, old_d,
        )
    _apply_asset_assign(db, item_id, data)
    log_history(db, session["staff_name"], "IT Assets", old_d["asset_id"], "AssetAssign", f"Assigned {old_d['asset_id']} to {data.get('assigned_to')} ({data.get('status', 'In Use')})", old_d, data)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/storage/<int:item_id>/assign", methods=["POST"])
@require_perm("storage", "write")
def assign_storage_item(item_id):
    data = request.get_json(force=True)
    if not (data.get("assigned_to") or "").strip():
        return jsonify({"error": "Assigned To is required"}), 400
    db = get_db()
    old = db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Storage item not found"}), 404
    old_d = dict(old)
    avail = max(0, (old_d["quantity"] or 0) - (old_d["issued_allocated"] or 0))
    qty = _fmt_int(data.get("quantity"), 1)
    if qty < 1 or qty > avail:
        return jsonify({"error": f"Quantity must be between 1 and {avail} available"}), 400
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(
            db, "Storage", item_id, "StorageAssign",
            f"Assign {qty}x {old_d['item_description']} ({old_d['storage_id']}) to {data.get('assigned_to')} ({data.get('status', 'In Use')})",
            {**data, "quantity": qty}, old_d,
        )
    _apply_storage_assign(db, item_id, {**data, "quantity": qty}, session["username"])
    log_history(db, session["staff_name"], "Storage", old_d["storage_id"], "StorageAssign", f"Assigned {qty}x {old_d['item_description']} to {data.get('assigned_to')}", old_d, data)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/assets/<int:item_id>/move-to-scrap", methods=["POST"])
@require_perm("assets", "write")
def move_asset_to_scrap(item_id):
    data = request.get_json(force=True)
    db = get_db()
    old = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Asset not found"}), 404
    old_d = dict(old)
    if (old_d.get("condition") or "").lower() not in ("faulty", "damaged", "poor"):
        return jsonify({"error": "Only Faulty / Damaged assets can be moved to Scrap"}), 400
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(
            db, "IT Assets", item_id, "MoveToScrap",
            f"Move {old_d['asset_id']} ({old_d['item_description']}) to Scrap - {data.get('scrap_reason', 'Beyond repair')}",
            data, old_d,
        )
    _apply_asset_scrap(db, item_id, data, session["staff_name"])
    log_history(db, session["staff_name"], "IT Assets", old_d["asset_id"], "MoveToScrap", f"Moved {old_d['asset_id']} to Scrap ({data.get('scrap_reason', 'Beyond repair')})", old_d, data)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/assets/bulk-scrap", methods=["POST"])
@require_perm("assets", "write")
def bulk_scrap_assets():
    data = request.get_json(force=True)
    ids = [int(x) for x in (data.get("asset_ids") or []) if str(x).isdigit()]
    if not ids:
        return jsonify({"error": "Select at least one asset"}), 400
    db = get_db()
    pending = not is_admin() and not has_perm("approvals", "approve")
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    count = 0
    for item_id in ids:
        old = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
        if not old:
            continue
        old_d = dict(old)
        if old_d.get("status") == "Scrap":
            continue
        if pending:
            db.execute(
                """
                INSERT INTO pending_approvals (requested_by, requested_username, requested_at, section, record_id, action, summary, payload_json, before_json, status)
                VALUES (?, ?, ?, 'IT Assets', ?, 'MoveToScrap', ?, ?, ?, 'Pending')
                """,
                (
                    session["staff_name"], session["username"], now_iso, str(item_id),
                    f"Bulk Scrap: {old_d['asset_id']} ({old_d.get('item_description', '')})",
                    json.dumps(data), json.dumps(old_d),
                ),
            )
        else:
            _apply_asset_scrap(db, item_id, data, session["staff_name"])
            log_history(db, session["staff_name"], "IT Assets", old_d["asset_id"], "MoveToScrap", f"Bulk moved {old_d['asset_id']} to Scrap", old_d, data)
        count += 1
    db.commit()
    return jsonify({"ok": True, "count": count, "pending_approval": pending})


@app.route("/api/assets/<int:item_id>/return-stock", methods=["POST"])
@require_login
def return_to_stock(item_id):
    if not (has_perm("assets", "write") or has_perm("standby", "write")):
        return jsonify({"error": "Permission denied"}), 403
    db = get_db()
    old = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Asset not found"}), 404
    old_d = dict(old)
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(db, "Standby", item_id, "ReturnedToStock", f"Return {old_d['asset_id']} to In Stock", {}, old_d)
    _apply_return_stock(db, item_id, session["staff_name"])
    log_history(db, session["staff_name"], "Standby", old_d["asset_id"], "ReturnedToStock", f"Returned {old_d['asset_id']} back to In Stock", old_d, None)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/assets/<int:item_id>/extend-loaner", methods=["POST"])
@require_perm("standby", "write")
def extend_loaner(item_id):
    db = get_db()
    old = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Asset not found"}), 404
    old_d = dict(old)
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(db, "Standby", item_id, "StandbyExtend", f"Extend return date (+7d) for {old_d['asset_id']}", {}, old_d)
    new_due = _apply_extend_loaner(db, item_id)
    log_history(db, session["staff_name"], "Standby", old_d["asset_id"], "StandbyExtend", f"Extended due date for {old_d['asset_id']} to {new_due}", old_d, {**old_d, "expected_return": new_due})
    db.commit()
    return jsonify({"ok": True, "expected_return": new_due})


@app.route("/api/audit", methods=["GET"])
@require_perm("audit", "read")
def get_audit_status():
    db = get_db()
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    iv_days = get_audit_interval_days(db)
    iv_row = db.execute("SELECT value FROM app_settings WHERE key = 'audit_interval_label'").fetchone()
    iv_label = iv_row["value"] if iv_row else f"{iv_days} Day(s)"
    rows = [_row_to_asset(r, iv_days) for r in db.execute("SELECT * FROM assets WHERE status != 'Scrap' ORDER BY id").fetchall()]
    acc_rows = [_row_to_storage(r, iv_days) for r in db.execute("SELECT * FROM storage_items ORDER BY id").fetchall()]
    audited_ok = sum(1 for r in rows if r.get("verification") == "OK") + sum(1 for s in acc_rows if s.get("verification") == "OK")
    total = len(rows) + len(acc_rows)
    pct = round((audited_ok / total) * 100) if total else 100
    audit_hist = [dict(r) for r in db.execute("SELECT timestamp, staff_name, record_id, action, summary FROM history_logs WHERE section = 'Audit' ORDER BY id DESC LIMIT 100").fetchall()]
    return jsonify({
        "today": today_str,
        "interval_days": iv_days,
        "interval_label": iv_label,
        "total": total,
        "audited_today": audited_ok,
        "pct": pct,
        "completed": total > 0 and audited_ok == total,
        "assets": rows,
        "accessories": acc_rows,
        "audit_history": audit_hist,
    })


@app.route("/api/audit/verify", methods=["POST"])
@require_perm("audit", "write")
def run_audit_verify():
    data = request.get_json(force=True)
    asset_ids = data.get("asset_ids") or []
    storage_ids = data.get("storage_ids") or []
    mark_all = bool(data.get("all"))
    db = get_db()
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if mark_all:
        db.execute("UPDATE assets SET last_verified = ?, verified_by = ?, audit_pending = 0, updated_at = ? WHERE status != 'Scrap'", (today_str, session["staff_name"], now_iso))
        db.execute("UPDATE storage_items SET last_checked = ?, checked_by = ?, audit_pending = 0, updated_at = ?", (today_str, session["staff_name"], now_iso))
        cnt = db.execute("SELECT COUNT(*) FROM assets WHERE status != 'Scrap'").fetchone()[0] + db.execute("SELECT COUNT(*) FROM storage_items").fetchone()[0]
        rec_lbl = "ALL_ACTIVE"
        detail_msg = f"Completed full audit for {cnt} active IT asset(s) & accessory record(s) on {today_str}"
    else:
        if not asset_ids and not storage_ids:
            return jsonify({"error": "No items selected"}), 400
        cnt = 0
        names = []
        if asset_ids:
            ids_int = [int(x) for x in asset_ids]
            placeholders = ",".join("?" for _ in ids_int)
            names.extend([r["asset_id"] for r in db.execute(f"SELECT asset_id FROM assets WHERE id IN ({placeholders})", ids_int).fetchall()])
            db.execute(f"UPDATE assets SET last_verified = ?, verified_by = ?, audit_pending = 0, updated_at = ? WHERE id IN ({placeholders})", [today_str, session["staff_name"], now_iso] + ids_int)
            cnt += len(ids_int)
        if storage_ids:
            sids_int = [int(x) for x in storage_ids]
            placeholders = ",".join("?" for _ in sids_int)
            names.extend([f"{r['storage_id']} ({r['item_description']})" for r in db.execute(f"SELECT storage_id, item_description FROM storage_items WHERE id IN ({placeholders})", sids_int).fetchall()])
            db.execute(f"UPDATE storage_items SET last_checked = ?, checked_by = ?, audit_pending = 0, updated_at = ? WHERE id IN ({placeholders})", [today_str, session["staff_name"], now_iso] + sids_int)
            cnt += len(sids_int)
        rec_lbl = ", ".join(names[:4]) + (f" (+{len(names)-4})" if len(names) > 4 else "")
        detail_msg = f"Audited {cnt} item(s): {', '.join(names)} on {today_str}"
    log_history(db, session["staff_name"], "Audit", rec_lbl, "Audit", detail_msg)
    db.commit()
    return jsonify({"ok": True, "audited": cnt, "today": today_str})


@app.route("/api/audit/scan", methods=["POST"])
@require_perm("audit", "write")
def scan_audit_code():
    data = request.get_json(force=True)
    raw = (data.get("code") or "").strip()
    if not raw:
        return jsonify({"error": "No barcode or QR code provided"}), 400
    code = raw
    for prefix in ("ASSET:", "ACC:", "SN:", "STORAGE:"):
        if code.upper().startswith(prefix):
            code = code[len(prefix):].strip()
            break
    db = get_db()
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    code_l = code.lower()

    asset = db.execute(
        "SELECT * FROM assets WHERE status != 'Scrap' AND (LOWER(TRIM(asset_id)) = ? OR LOWER(TRIM(serial_number)) = ?) LIMIT 1",
        (code_l, code_l),
    ).fetchone()
    if asset:
        a = dict(asset)
        db.execute(
            "UPDATE assets SET last_verified = ?, verified_by = ?, audit_pending = 0, updated_at = ? WHERE id = ?",
            (today_str, session["staff_name"], now_iso, a["id"]),
        )
        log_history(db, session["staff_name"], "Audit", a["asset_id"], "AuditScan", f"Scanned & verified IT Asset {a['asset_id']} ({a.get('item_description') or a.get('category')}) via code '{raw}'")
        db.commit()
        return jsonify({
            "ok": True, "type": "asset", "id": a["id"], "code": a["asset_id"],
            "label": f"{a['asset_id']} - {a.get('item_description') or a.get('category')}",
            "location": a.get("location") or "", "today": today_str,
        })

    acc = db.execute(
        "SELECT * FROM storage_items WHERE LOWER(TRIM(storage_id)) = ? OR LOWER(TRIM(asset_id)) = ? OR LOWER(TRIM(serial_number)) = ? LIMIT 1",
        (code_l, code_l, code_l),
    ).fetchone()
    if not acc:
        su = db.execute(
            "SELECT storage_item_id FROM storage_units WHERE LOWER(TRIM(serial_number)) = ? OR LOWER(TRIM(asset_id)) = ? LIMIT 1",
            (code_l, code_l),
        ).fetchone()
        if su:
            acc = db.execute("SELECT * FROM storage_items WHERE id = ?", (su["storage_item_id"],)).fetchone()
    if acc:
        s = dict(acc)
        db.execute(
            "UPDATE storage_items SET last_checked = ?, checked_by = ?, audit_pending = 0, updated_at = ? WHERE id = ?",
            (today_str, session["staff_name"], now_iso, s["id"]),
        )
        rec_code = s.get("asset_id") or s["storage_id"]
        log_history(db, session["staff_name"], "Audit", rec_code, "AuditScan", f"Scanned & verified Accessory {s['storage_id']} ({s.get('item_description') or s.get('category')}) via code '{raw}'")
        db.commit()
        return jsonify({
            "ok": True, "type": "accessory", "id": s["id"], "code": rec_code,
            "label": f"{s['storage_id']} ({rec_code}) - {s.get('item_description') or s.get('category')}",
            "location": s.get("location") or "", "today": today_str,
        })

    return jsonify({"error": f"No active IT Asset or Accessory matched '{raw}'"}), 404


@app.route("/api/settings/audit", methods=["GET", "POST"])
@require_login
def settings_audit():
    db = get_db()
    if request.method == "GET":
        days = get_audit_interval_days(db)
        lbl_r = db.execute("SELECT value FROM app_settings WHERE key = 'audit_interval_label'").fetchone()
        return jsonify({"audit_interval_days": days, "audit_interval_label": lbl_r["value"] if lbl_r else f"{days} Day(s)"})
    if not has_perm("settings", "write"):
        return jsonify({"error": "Permission denied"}), 403
    data = request.get_json(force=True)
    days = max(1, _fmt_int(data.get("audit_interval_days"), 1))
    label = (data.get("audit_interval_label") or f"{days} Day(s)").strip()
    db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('audit_interval_days', ?)", (str(days),))
    db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('audit_interval_label', ?)", (label,))
    log_history(db, session["staff_name"], "Settings", "AuditInterval", "Update", f"Set Audit Interval to {label} ({days} day(s))")
    db.commit()
    return jsonify({"ok": True, "audit_interval_days": days, "audit_interval_label": label})


@app.route("/api/assets/<int:item_id>/verify-now", methods=["POST"])
@require_perm("assets", "write")
def verify_asset_now(item_id):
    db = get_db()
    old = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Asset not found"}), 404
    old_d = dict(old)
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE assets SET last_verified = ?, verified_by = ?, updated_at = ? WHERE id = ?", (today_str, session["staff_name"], now_iso, item_id))
    log_history(db, session["staff_name"], "IT Assets", old_d["asset_id"], "Verify", f"Verified {old_d['asset_id']} on {today_str}", old_d, {**old_d, "last_verified": today_str, "verified_by": session["staff_name"]})
    db.commit()
    return jsonify({"ok": True, "last_verified": today_str})


@app.route("/api/assets/<int:item_id>/timeline", methods=["GET"])
@require_perm("assets", "read")
def get_asset_timeline(item_id):
    db = get_db()
    asset = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not asset:
        return jsonify({"error": "Asset not found"}), 404
    a = dict(asset)
    logs = [dict(r) for r in db.execute("SELECT timestamp, staff_name, section, action, summary FROM history_logs WHERE record_id = ? OR record_id = ? ORDER BY id DESC LIMIT 100", (a["asset_id"], str(item_id))).fetchall()]
    movs = [dict(r) for r in db.execute("SELECT movement_date, from_location, to_location, dc_number, dc_file, moved_by, status FROM asset_movements WHERE asset_db_id = ? OR asset_id = ? ORDER BY id DESC", (item_id, a["asset_id"])).fetchall()]
    return jsonify({"asset": _row_to_asset(asset), "logs": logs, "movements": movs})


def _pdf_safe(txt):
    return (txt or "").replace("\u2013", "-").replace("\u2014", "-").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"').encode("latin-1", "replace").decode("latin-1")


def _get_active_allotment_template(db=None):
    custom_path = os.path.join(UPLOAD_DIR, "allotment_template_custom.docx")
    default_path = os.path.join(BASE_DIR, "templates", "allotment_template.docx")
    if os.path.exists(custom_path):
        name, upd = "allotment_template_custom.docx", ""
        if db is not None:
            row_n = db.execute("SELECT value FROM app_settings WHERE key = 'allotment_template_name'").fetchone()
            row_u = db.execute("SELECT value FROM app_settings WHERE key = 'allotment_template_updated_at'").fetchone()
            if row_n and row_n["value"]:
                name = row_n["value"]
            if row_u and row_u["value"]:
                upd = row_u["value"]
        return custom_path, True, name, upd
    if os.path.exists(default_path):
        return default_path, False, "allotment_template.docx (Default)", ""
    return None, False, "", ""


def _set_w_tc_text(dom, tc, value):
    t_nodes = tc.getElementsByTagName("w:t")
    if t_nodes:
        for idx, t in enumerate(t_nodes):
            while t.firstChild:
                t.removeChild(t.firstChild)
            if idx == 0:
                t.setAttribute("xml:space", "preserve")
                t.appendChild(dom.createTextNode(value or ""))
        return
    p_nodes = tc.getElementsByTagName("w:p")
    p = p_nodes[0] if p_nodes else dom.createElement("w:p")
    if not p_nodes:
        tc.appendChild(p)
    r = dom.createElement("w:r")
    t = dom.createElement("w:t")
    t.setAttribute("xml:space", "preserve")
    t.appendChild(dom.createTextNode(value or ""))
    r.appendChild(t)
    p.appendChild(r)


def _replace_placeholders_in_xml(xml_bytes, placeholders):
    from xml.dom import minidom

    dom = minidom.parseString(xml_bytes)
    matched_any = False
    for p in dom.getElementsByTagName("w:p"):
        t_nodes = [t for t in p.getElementsByTagName("w:t") if t.firstChild and t.firstChild.nodeValue is not None]
        if not t_nodes:
            continue
        combined = "".join(t.firstChild.nodeValue for t in t_nodes)
        if "{{" not in combined:
            continue
        updated = combined
        for k, v in placeholders.items():
            if k in updated:
                updated = updated.replace(k, v or "")
        if updated != combined:
            matched_any = True
            t_nodes[0].setAttribute("xml:space", "preserve")
            t_nodes[0].firstChild.nodeValue = updated
            for extra in t_nodes[1:]:
                extra.firstChild.nodeValue = ""
    return dom, matched_any


def _fill_docx_template(src_docx, dst_docx, fields):
    import zipfile
    from xml.dom import minidom

    placeholders = {
        "{{employee_name}}": fields.get("employee_name", ""),
        "{{assigned_to}}": fields.get("employee_name", ""),
        "{{department}}": fields.get("department", ""),
        "{{job_title}}": fields.get("job_title", ""),
        "{{manager}}": fields.get("manager", ""),
        "{{device_details}}": fields.get("device_details", ""),
        "{{make}}": fields.get("make", ""),
        "{{model}}": fields.get("model", ""),
        "{{make_model}}": fields.get("make_model", ""),
        "{{category}}": fields.get("category", ""),
        "{{item_description}}": fields.get("item_description", ""),
        "{{serial_number}}": fields.get("serial_tag", ""),
        "{{serial_tag}}": fields.get("serial_tag", ""),
        "{{asset_id}}": fields.get("asset_id", ""),
        "{{site}}": fields.get("site", ""),
        "{{location}}": fields.get("location", ""),
        "{{issue_date}}": fields.get("issue_dt", ""),
        "{{issue_dt}}": fields.get("issue_dt", ""),
        "{{return_date}}": fields.get("ret_dt", ""),
        "{{ret_dt}}": fields.get("ret_dt", ""),
        "{{remarks}}": fields.get("remarks", ""),
        "{{it_rep}}": fields.get("it_rep", ""),
        "{{date}}": fields.get("today_fmt", ""),
        "{{today}}": fields.get("today_fmt", ""),
        "{{emp_signed_date}}": fields.get("emp_signed_date", ""),
        "{{it_signed_date}}": fields.get("it_signed_date", ""),
    }

    with zipfile.ZipFile(src_docx, "r") as zin:
        doc_xml = zin.read("word/document.xml")
        dom, has_placeholders = _replace_placeholders_in_xml(doc_xml, placeholders)

        if not has_placeholders:
            # Fill standard 3-table Allotment Form layout directly
            tables = dom.getElementsByTagName("w:tbl")
            if len(tables) >= 1:
                t0_rows = [n for n in tables[0].childNodes if n.nodeName == "w:tr"]
                if len(t0_rows) >= 1:
                    t0_r0 = [n for n in t0_rows[0].childNodes if n.nodeName == "w:tc"]
                    if len(t0_r0) >= 2:
                        _set_w_tc_text(dom, t0_r0[1], fields["employee_name"])
                    if len(t0_r0) >= 4:
                        _set_w_tc_text(dom, t0_r0[3], fields["department"])
                if len(t0_rows) >= 2:
                    t0_r1 = [n for n in t0_rows[1].childNodes if n.nodeName == "w:tc"]
                    if len(t0_r1) >= 2:
                        _set_w_tc_text(dom, t0_r1[1], fields["job_title"])
                    if len(t0_r1) >= 4:
                        _set_w_tc_text(dom, t0_r1[3], fields["manager"])
            if len(tables) >= 2:
                t1_rows = [n for n in tables[1].childNodes if n.nodeName == "w:tr"]
                if len(t1_rows) >= 2:
                    t1_r1 = [n for n in t1_rows[1].childNodes if n.nodeName == "w:tc"]
                    vals = [fields["device_details"], fields["serial_tag"], fields["issue_dt"], fields["ret_dt"], fields["remarks"]]
                    for ci, val in enumerate(vals):
                        if ci < len(t1_r1):
                            _set_w_tc_text(dom, t1_r1[ci], val)

        # Fill signature Date: line if present
        emp_dt = fields.get("emp_signed_date") or ""
        it_dt = fields.get("it_signed_date") or ""
        if emp_dt or it_dt:
            for p in dom.getElementsByTagName("w:p"):
                t_list = p.getElementsByTagName("w:t")
                full_p = "".join(t.firstChild.nodeValue for t in t_list if t.firstChild and t.firstChild.nodeValue)
                if full_p.strip().startswith("Date:") and full_p.count("Date:") >= 2:
                    seen = 0
                    for t in t_list:
                        if t.firstChild and t.firstChild.nodeValue and "Date:" in t.firstChild.nodeValue:
                            if seen == 0 and emp_dt:
                                t.firstChild.nodeValue = t.firstChild.nodeValue.replace("Date:", f"Date: {emp_dt}", 1)
                            elif seen == 1 and it_dt:
                                t.firstChild.nodeValue = t.firstChild.nodeValue.replace("Date:", f"Date: {it_dt}", 1)
                            seen += 1

        new_xml = dom.toxml(encoding="utf-8")
        with zipfile.ZipFile(dst_docx, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename == "word/document.xml":
                    zout.writestr(item, new_xml)
                elif item.filename.startswith(("word/header", "word/footer")) and item.filename.endswith(".xml"):
                    hf_dom, _ = _replace_placeholders_in_xml(zin.read(item.filename), placeholders)
                    zout.writestr(item, hf_dom.toxml(encoding="utf-8"))
                else:
                    zout.writestr(item, zin.read(item.filename))


def _decode_b64_png(b64_str, out_path):
    import base64
    if not b64_str or "base64," not in b64_str:
        return None
    try:
        raw = base64.b64decode(b64_str.split("base64,", 1)[1])
        if not raw:
            return None
        with open(out_path, "wb") as f:
            f.write(raw)
        return out_path
    except Exception:
        return None


def _make_anchor_sig_drawing(rid, doc_pr_id, name_lbl, h_align="left", v_offset=-110000, cx=1188720, cy=280000):
    """Build a floating OOXML DrawingML anchor positioned above the signature underline."""
    from xml.dom import minidom
    xml_frag = (
        f'<w:drawing xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        f'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        f'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" '
        f'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" '
        f'relativeHeight="{251658240 + doc_pr_id}" behindDoc="1" locked="0" layoutInCell="1" allowOverlap="1">'
        f'<wp:simplePos x="0" y="0"/>'
        f'<wp:positionH relativeFrom="column"><wp:align>{h_align}</wp:align></wp:positionH>'
        f'<wp:positionV relativeFrom="paragraph"><wp:posOffset>{v_offset}</wp:posOffset></wp:positionV>'
        f'<wp:extent cx="{cx}" cy="{cy}"/>'
        f'<wp:effectExtent l="0" t="0" r="0" b="0"/>'
        f'<wp:wrapNone/>'
        f'<wp:docPr id="{doc_pr_id}" name="{name_lbl}"/>'
        f'<wp:cNvGraphicFramePr><a:graphicFrameLocks noChangeAspect="1"/></wp:cNvGraphicFramePr>'
        f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:pic>'
        f'<pic:nvPicPr><pic:cNvPr id="{doc_pr_id}" name="{name_lbl}"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        f'</pic:pic>'
        f'</a:graphicData></a:graphic>'
        f'</wp:anchor></w:drawing>'
    )
    return minidom.parseString(xml_frag).documentElement


def _inject_sigs_into_docx(docx_path, emp_sig_png=None, it_sig_png=None, audit_stamp=""):
    import zipfile
    from xml.dom import minidom

    if not emp_sig_png and not it_sig_png and not audit_stamp:
        return
    tmp_out = docx_path + ".sig.docx"
    extra_media = {}
    extra_rels = []

    with zipfile.ZipFile(docx_path, "r") as zin:
        doc_dom = minidom.parseString(zin.read("word/document.xml"))
        rels_path = "word/_rels/document.xml.rels"
        rels_dom = minidom.parseString(zin.read(rels_path)) if rels_path in zin.namelist() else None
        ct_dom = minidom.parseString(zin.read("[Content_Types].xml"))

        def _normalize_sig_row_paragraph(p_el, left_text, right_text, space_before=None, space_after=None, keep_next=False):
            """Rebuild a signature-block paragraph with a single right-aligned tab stop at 9639 twips."""
            ppr_list = [c for c in p_el.childNodes if c.nodeType == c.ELEMENT_NODE and c.nodeName == "w:pPr"]
            if ppr_list:
                ppr = ppr_list[0]
            else:
                ppr = doc_dom.createElement("w:pPr")
                p_el.insertBefore(ppr, p_el.firstChild)
            for tag in ("w:tabs", "w:ind", "w:keepNext", "w:spacing"):
                if tag == "w:spacing" and space_before is None and space_after is None:
                    continue
                for old in [c for c in list(ppr.childNodes) if getattr(c, "nodeName", None) == tag]:
                    ppr.removeChild(old)
            tabs = doc_dom.createElement("w:tabs")
            tab = doc_dom.createElement("w:tab")
            tab.setAttribute("w:val", "right")
            tab.setAttribute("w:pos", "9639")
            tabs.appendChild(tab)
            ppr.appendChild(tabs)
            if keep_next:
                ppr.appendChild(doc_dom.createElement("w:keepNext"))
            if space_before is not None or space_after is not None:
                sp = doc_dom.createElement("w:spacing")
                if space_before is not None:
                    sp.setAttribute("w:before", str(space_before))
                if space_after is not None:
                    sp.setAttribute("w:after", str(space_after))
                ppr.appendChild(sp)

            sample_rpr = None
            for ch in list(p_el.childNodes):
                if getattr(ch, "nodeName", None) == "w:r":
                    if sample_rpr is None:
                        rprs = [rc for rc in ch.childNodes if getattr(rc, "nodeName", None) == "w:rPr"]
                        if rprs:
                            sample_rpr = rprs[0].cloneNode(True)
                    p_el.removeChild(ch)

            def _make_txt_run(txt):
                r_el = doc_dom.createElement("w:r")
                if sample_rpr is not None:
                    r_el.appendChild(sample_rpr.cloneNode(True))
                t_el = doc_dom.createElement("w:t")
                t_el.setAttribute("xml:space", "preserve")
                t_el.appendChild(doc_dom.createTextNode(txt))
                r_el.appendChild(t_el)
                return r_el

            r_tab = doc_dom.createElement("w:r")
            if sample_rpr is not None:
                r_tab.appendChild(sample_rpr.cloneNode(True))
            r_tab.appendChild(doc_dom.createElement("w:tab"))

            p_el.appendChild(_make_txt_run(left_text))
            p_el.appendChild(r_tab)
            p_el.appendChild(_make_txt_run(right_text))

        # Normalize the 3 signature-block paragraphs so LibreOffice never wraps tabs or breaks labels
        sig_underline_p = None
        for p_el in doc_dom.getElementsByTagName("w:p"):
            p_txt = "".join((t.firstChild.nodeValue or "") for t in p_el.getElementsByTagName("w:t") if t.firstChild)
            if "______________________" in p_txt and "________________________" in p_txt:
                _normalize_sig_row_paragraph(p_el, "______________________", "________________________", space_before="360", space_after="20", keep_next=True)
                sig_underline_p = p_el
            elif "Employee Signature" in p_txt and "Signature of IT" in p_txt:
                _normalize_sig_row_paragraph(p_el, "Employee Signature", "Signature of IT Representative", space_before="0", space_after="60", keep_next=True)
            elif p_txt.count("Date:") >= 2:
                idx2 = p_txt.find("Date:", p_txt.find("Date:") + 5)
                if idx2 > 0:
                    _normalize_sig_row_paragraph(p_el, p_txt[:idx2].strip(), p_txt[idx2:].strip())

        def add_sig_image(png_path, media_name, marker_list, doc_pr_id, h_align="left"):
            if not png_path or not os.path.exists(png_path):
                return
            with open(png_path, "rb") as pf:
                extra_media[f"word/media/{media_name}"] = pf.read()
            rid = f"rIdSig{doc_pr_id}"
            extra_rels.append((rid, f"media/{media_name}"))
            drawing_el = doc_dom.importNode(_make_anchor_sig_drawing(rid, doc_pr_id, media_name, h_align=h_align), deep=True)
            # First check explicit {{placeholder}} markers if template has custom tags
            for t in doc_dom.getElementsByTagName("w:t"):
                if t.firstChild and t.firstChild.nodeValue:
                    for mk in marker_list:
                        if mk.startswith("{{") and mk in t.firstChild.nodeValue:
                            t.firstChild.nodeValue = t.firstChild.nodeValue.replace(mk, "")
                            run = t.parentNode
                            if run and run.nodeName == "w:r":
                                run.insertBefore(drawing_el, t)
                                return
            # Attach floating anchor to the normalized underline paragraph so no line height/tabs shift
            if sig_underline_p is not None:
                r = doc_dom.createElement("w:r")
                r.appendChild(drawing_el)
                sig_underline_p.appendChild(r)
                return
            for t in doc_dom.getElementsByTagName("w:t"):
                if t.firstChild and t.firstChild.nodeValue and any(mk in t.firstChild.nodeValue for mk in marker_list):
                    run = t.parentNode
                    if run and run.nodeName == "w:r":
                        run.insertBefore(drawing_el, t)
                        return
            # Fallback: append signature drawing at end of body if no underline marker matched
            body = doc_dom.getElementsByTagName("w:body")[0]
            p = doc_dom.createElement("w:p")
            r = doc_dom.createElement("w:r")
            r.appendChild(drawing_el)
            p.appendChild(r)
            sect = body.getElementsByTagName("w:sectPr")
            if sect:
                body.insertBefore(p, sect[0])
            else:
                body.appendChild(p)

        add_sig_image(emp_sig_png, "sig_emp_901.png", ["{{employee_signature}}", "______________________"], 901, h_align="left")
        add_sig_image(it_sig_png, "sig_it_902.png", ["{{it_signature}}", "________________________"], 902, h_align="right")

        if audit_stamp:
            body = doc_dom.getElementsByTagName("w:body")[0]
            p = doc_dom.createElement("w:p")
            r = doc_dom.createElement("w:r")
            rpr = doc_dom.createElement("w:rPr")
            sz = doc_dom.createElement("w:sz")
            sz.setAttribute("w:val", "16")
            col = doc_dom.createElement("w:color")
            col.setAttribute("w:val", "64748B")
            rpr.appendChild(sz)
            rpr.appendChild(col)
            t = doc_dom.createElement("w:t")
            t.setAttribute("xml:space", "preserve")
            t.appendChild(doc_dom.createTextNode(audit_stamp))
            r.appendChild(rpr)
            r.appendChild(t)
            p.appendChild(r)
            sect = body.getElementsByTagName("w:sectPr")
            if sect:
                body.insertBefore(p, sect[0])
            else:
                body.appendChild(p)

        if rels_dom and extra_rels:
            root_rel = rels_dom.documentElement
            for rid, tgt in extra_rels:
                rel = rels_dom.createElement("Relationship")
                rel.setAttribute("Id", rid)
                rel.setAttribute("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image")
                rel.setAttribute("Target", tgt)
                root_rel.appendChild(rel)

        # Ensure png content type exists
        if extra_media:
            has_png = any(el.getAttribute("Extension").lower() == "png" for el in ct_dom.getElementsByTagName("Default"))
            if not has_png:
                d_el = ct_dom.createElement("Default")
                d_el.setAttribute("Extension", "png")
                d_el.setAttribute("ContentType", "image/png")
                ct_dom.documentElement.appendChild(d_el)

        with zipfile.ZipFile(tmp_out, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename == "word/document.xml":
                    zout.writestr(item, doc_dom.toxml(encoding="utf-8"))
                elif rels_dom and item.filename == rels_path:
                    zout.writestr(item, rels_dom.toxml(encoding="utf-8"))
                elif item.filename == "[Content_Types].xml":
                    zout.writestr(item, ct_dom.toxml(encoding="utf-8"))
                else:
                    zout.writestr(item, zin.read(item.filename))
            for mpath, mbytes in extra_media.items():
                zout.writestr(mpath, mbytes)

    shutil.move(tmp_out, docx_path)


def _convert_docx_to_pdf(docx_path, pdf_path, emp_sig_png=None, it_sig_png=None, audit_stamp=""):
    import subprocess
    import sys

    soffice_bin = shutil.which("soffice") or shutil.which("libreoffice")
    if sys.platform == "win32":
        try:
            sig_ps = ""
            if emp_sig_png:
                sig_ps += (
                    "$r1 = $doc.Content; "
                    "if ($r1.Find.Execute('______________________')) { "
                    "$r1.Collapse(1); "
                    f"$s1 = $r1.InlineShapes.AddPicture('{emp_sig_png}', $false, $true, $r1); "
                    "$s1.LockAspectRatio = -1; $s1.Height = 26; "
                    "}; "
                )
            if it_sig_png:
                sig_ps += (
                    "$r2 = $doc.Content; "
                    "if ($r2.Find.Execute('________________________')) { "
                    "$r2.Collapse(1); "
                    f"$s2 = $r2.InlineShapes.AddPicture('{it_sig_png}', $false, $true, $r2); "
                    "$s2.LockAspectRatio = -1; $s2.Height = 26; "
                    "}; "
                )
            if audit_stamp:
                safe_stamp = audit_stamp.replace("'", "''")
                sig_ps += (
                    "$endRng = $doc.Content; $endRng.Collapse(0); "
                    f"$endRng.InsertAfter(\"`n{safe_stamp}\"); "
                    "$endRng.Font.Size = 8; $endRng.Font.Color = 6579300; "
                )
            ps_script = (
                "$ErrorActionPreference = 'Stop'; "
                "$word = $null; $doc = $null; "
                "try { "
                "$word = New-Object -ComObject Word.Application; "
                "$word.Visible = $false; "
                "$word.DisplayAlerts = 0; "
                f"$doc = $word.Documents.Open('{docx_path}'); "
                + sig_ps +
                f"$doc.ExportAsFixedFormat('{pdf_path}', 17); "
                "} finally { "
                "if ($doc -ne $null) { try { $doc.Close() } catch {} }; "
                "if ($word -ne $null) { try { $word.Quit() } catch {} }; "
                "}"
            )
            subprocess.run(["powershell", "-NoProfile", "-STA", "-Command", ps_script], check=True, timeout=45, capture_output=True)
            return
        except Exception:
            if not soffice_bin:
                raise

    if not soffice_bin:
        raise RuntimeError("LibreOffice (soffice) is not installed for DOCX-to-PDF conversion")

    _inject_sigs_into_docx(docx_path, emp_sig_png=emp_sig_png, it_sig_png=it_sig_png, audit_stamp=audit_stamp)
    out_dir = os.path.dirname(pdf_path)
    lo_prof = os.path.join(out_dir, "_lo_prof")
    os.makedirs(lo_prof, exist_ok=True)
    subprocess.run(
        [
            soffice_bin,
            "--headless",
            "--norestore",
            "--nofirststartwizard",
            f"-env:UserInstallation=file://{lo_prof}",
            "--convert-to",
            "pdf",
            "--outdir",
            out_dir,
            docx_path,
        ],
        check=True,
        timeout=45,
        capture_output=True,
    )
    converted_pdf = os.path.join(out_dir, os.path.splitext(os.path.basename(docx_path))[0] + ".pdf")
    if converted_pdf != pdf_path and os.path.exists(converted_pdf):
        shutil.move(converted_pdf, pdf_path)
    if not os.path.exists(pdf_path):
        raise RuntimeError("LibreOffice did not produce output PDF")


@app.route("/allotment-form/<int:item_id>", methods=["GET"])
@require_login
def render_allotment_form(item_id):
    return _render_allotment_pdf_for_asset(item_id)


def _render_allotment_pdf_for_asset(item_id):
    from fpdf import FPDF
    import tempfile

    db = get_db()
    asset = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not asset:
        return "Asset not found", 404
    a = dict(asset)
    b = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM app_settings").fetchall()}
    brand_name = _pdf_safe(b.get("brand_name", "Herman Miller"))
    brand_code = _pdf_safe(b.get("brand_code", "HM"))
    issue_dt = a.get("issued_date") or datetime.date.today().strftime("%d/%m/%Y")
    if len(issue_dt) == 10 and issue_dt[4] == "-":
        parts = issue_dt.split("-")
        issue_dt = f"{parts[2]}/{parts[1]}/{parts[0]}"
    ret_dt = a.get("expected_return") or ""
    if len(ret_dt) == 10 and ret_dt[4] == "-":
        parts = ret_dt.split("-")
        ret_dt = f"{parts[2]}/{parts[1]}/{parts[0]}"
    device_line = _pdf_safe(f"{a.get('make_model') or ''} {a.get('item_description') or ''}".strip() or a.get("category", ""))
    serial_tag = _pdf_safe(a.get("serial_number") or a.get("asset_id") or "")
    acc = _pdf_safe((a.get("accessories") or "").strip())
    it_rep = _pdf_safe(session.get("staff_name") or a.get("verified_by") or "IT Representative")
    remarks = _pdf_safe(a.get("remarks") or "")
    today_fmt = datetime.date.today().strftime("%d/%m/%Y")

    # Resolve IT Representative signature (asset snapshot or logged-in user's saved signature)
    it_sig_b64 = a.get("it_signature_b64") or ""
    if not it_sig_b64 and session.get("username"):
        urow = db.execute("SELECT signature_b64 FROM users WHERE username = ?", (session["username"],)).fetchone()
        if urow and urow["signature_b64"]:
            it_sig_b64 = urow["signature_b64"]
    emp_sig_b64 = a.get("employee_signature_b64") or ""
    emp_signed_dt = a.get("employee_signed_at") or ""
    it_signed_dt = a.get("it_signed_at") or (today_fmt if it_sig_b64 else "")

    safe_aid = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (a.get("asset_id") or str(item_id)))
    disp = "attachment" if request.args.get("download") == "1" else "inline"

    tpl_path, _, _, _ = _get_active_allotment_template(db)
    if tpl_path:
        try:
            with tempfile.TemporaryDirectory() as tmpd:
                filled_docx = os.path.join(tmpd, f"Allotment_{safe_aid}.docx")
                out_pdf = os.path.join(tmpd, f"Allotment_{safe_aid}.pdf")
                emp_png = _decode_b64_png(emp_sig_b64, os.path.join(tmpd, "emp_sig.png"))
                it_png = _decode_b64_png(it_sig_b64, os.path.join(tmpd, "it_sig.png"))
                full_device = device_line + (f" (Accessories: {acc})" if acc else "")
                _fill_docx_template(tpl_path, filled_docx, {
                    "employee_name": a.get("assigned_to") or "",
                    "department": a.get("department") or "",
                    "job_title": a.get("job_title") or "",
                    "manager": a.get("manager_name") or "",
                    "device_details": full_device,
                    "make": a.get("make") or "",
                    "model": a.get("model") or "",
                    "make_model": a.get("make_model") or "",
                    "category": a.get("category") or "",
                    "item_description": a.get("item_description") or "",
                    "serial_tag": serial_tag,
                    "asset_id": a.get("asset_id") or "",
                    "site": a.get("site") or "",
                    "location": a.get("location") or "",
                    "issue_dt": issue_dt,
                    "ret_dt": ret_dt,
                    "remarks": remarks,
                    "it_rep": it_rep,
                    "today_fmt": today_fmt,
                    "emp_signed_date": emp_signed_dt,
                    "it_signed_date": it_signed_dt,
                })
                stamp_parts = []
                if emp_sig_b64:
                    eref = a.get("employee_sign_ref") or f"ES-{item_id:04d}"
                    eip = a.get("employee_sign_ip") or ""
                    stamp_parts.append(f"Employee e-Sign: {eref} ({emp_signed_dt}{', IP ' + eip if eip else ''})")
                if it_sig_b64:
                    iref = a.get("it_sign_ref") or f"IT-{item_id:04d}"
                    stamp_parts.append(f"IT Rep e-Sign: {iref} ({it_rep}, {it_signed_dt})")
                audit_stamp = "Verified Electronic Signature Audit Trail | " + " | ".join(stamp_parts) if stamp_parts else ""
                _convert_docx_to_pdf(filled_docx, out_pdf, emp_sig_png=emp_png, it_sig_png=it_png, audit_stamp=audit_stamp)
                with open(out_pdf, "rb") as pf:
                    pdf_bytes = pf.read()
                return Response(
                    pdf_bytes,
                    mimetype="application/pdf",
                    headers={"Content-Disposition": f'{disp}; filename="Allotment_Form_{safe_aid}.pdf"'},
                )
        except Exception as exc:
            print(f"[AllotmentForm] Word template conversion fallback to FPDF: {exc}")

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=10)
    pdf.add_page()
    pdf.set_margins(12, 10, 12)

    # Header
    pdf.set_fill_color(71, 85, 105)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(10, 9, brand_code[:3], border=0, align="C", fill=True)
    pdf.set_text_color(17, 24, 39)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(65, 9, f"  {brand_name}", border=0, align="L")
    pdf.set_font("Helvetica", "B", 15)
    pdf.cell(0, 9, "Asset Allotment Form", border=0, align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    # Employee info table (usable width = 186mm)
    pdf.set_draw_color(148, 163, 184)
    pdf.set_line_width(0.25)

    def info_row(l1, v1, l2, v2):
        pdf.set_fill_color(226, 232, 240)
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(32, 6.5, _pdf_safe(l1), border=1, fill=True)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(61, 6.5, _pdf_safe(v1)[:38], border=1)
        pdf.set_fill_color(226, 232, 240)
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.cell(28, 6.5, _pdf_safe(l2), border=1, fill=True)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(65, 6.5, _pdf_safe(v2)[:40], border=1, new_x="LMARGIN", new_y="NEXT")

    info_row("Employee Name", a.get("assigned_to") or "", "Department", a.get("department") or "")
    info_row("Job Title", a.get("job_title") or "", "Manager", a.get("manager_name") or "")
    pdf.ln(2.5)

    # Device Details Table
    col_w = [52, 54, 22, 22, 36]
    headers = ["Device Details", "IMEI / Serial No / Asset Tag", "Issue Dt", "Return Dt", "Remarks"]
    pdf.set_fill_color(226, 232, 240)
    pdf.set_font("Helvetica", "B", 8.5)
    for w, h_txt in zip(col_w, headers):
        pdf.cell(w, 6.5, h_txt, border=1, fill=True)
    pdf.ln()

    pdf.set_font("Helvetica", "", 8.5)
    row1 = [device_line[:36], serial_tag[:34], issue_dt, ret_dt, remarks[:24]]
    for w, val in zip(col_w, row1):
        pdf.cell(w, 7, val, border=1)
    pdf.ln()

    if acc:
        row2 = [acc[:36], _pdf_safe(a.get("asset_id") or "")[:34], issue_dt, "", "Accessories"]
    else:
        row2 = ["", "", "", "", ""]
    for w, val in zip(col_w, row2):
        pdf.cell(w, 6.5, val, border=1)
    pdf.ln(3)

    # Note & Policy Text
    pdf.set_font("Helvetica", "I", 7.8)
    pdf.multi_cell(0, 3.8, "Note: In case of Mobile phone with SIM, please specify how it will be used and if there will be a deduction for personal use")
    pdf.ln(1.5)

    pdf.set_font("Helvetica", "", 7.9)
    paras = [
        f"I hereby acknowledge that I have been allotted the above asset for my office use and I affirm that I understand the Information Technology and Acceptable Use Policies as well as general guidelines of ethical use of company assets of {brand_name} and shall always abide by the same. If I do not understand any part of any of the policies, then it will be my responsibility to obtain clarification from the IT department.",
        f"I also understand that assets allocated will have to be used for a minimum number of years as defined by the {brand_name} policy and I will have to bear the expenses of protective gear, covers, pouches or any other accessories and repairs / replacements if there is any damage to the device or its default accessories, which have been allocated to me, unless it is a manufacturing defect which will be covered under warranty or our annual maintenance contracts.",
        f"At the time of being relieved from the services of {brand_name}, or as per internal organizational or IT policy, I assure to return the allocated asset in working condition along with all accessories originally allotted to me.",
        "I assure the organization that I shall not perform any of the following actions during or at the end of my service with the organization.",
    ]
    for p_txt in paras:
        pdf.multi_cell(0, 3.8, _pdf_safe(p_txt))
        pdf.ln(1.2)

    clauses = [
        "1. Format the laptop hard drive, delete data, corrupt data, password protect or encrypt any of the data stored on the office laptop when handing over the computer back to the IT team.",
        "2. I acknowledge to ensure the allocated technology asset will be returned by me in full working condition to the IT team at the time of end of service with the organization.",
        "3. I shall not retain any accessories either of the laptop, mobile phone or any other asset provided by the company.",
        "4. During my possession of these assets, I will ensure I take precautions to protect the assets from physical damage and other natural causes such as rain, fire etc.",
        "5. If a SIM card has been issued by the company for my official use, I shall return the same and not request for transfer to my individual name. If I have used my personal SIM for office work, I will either transfer the SIM over to the company or shall ensure that all of my business contacts and stakeholders are informed of my decision to leave the company and an alternate contact number shall be provided to them.",
        "6. Anything not explicitly covered in this document cannot be assumed as covered or not covered and shall have to be specifically clarified with the IT team and should be in compliance with the local and global IT and HR policies.",
    ]
    for cl in clauses:
        pdf.set_x(15)
        pdf.multi_cell(183, 3.7, _pdf_safe(cl))
        pdf.ln(0.8)

    pdf.ln(1)
    pdf.set_font("Helvetica", "", 7.9)
    pdf.multi_cell(0, 3.8, "I have read and understood the IT Asset usage policy document.")
    pdf.set_text_color(37, 99, 235)
    pdf.set_font("Helvetica", "U", 7.6)
    pdf.cell(0, 4, "https://hermanmiller.sharepoint.com/sites/Portal/en-gb/IT/Pages/Employee%20IT%20Policy.aspx", new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(17, 24, 39)
    pdf.ln(10)

    # Signatures
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(75, 5, "______________________________", border=0)
    pdf.cell(36, 5, "", border=0)
    pdf.cell(75, 5, "______________________________", border=0, new_x="LMARGIN", new_y="NEXT")
    pdf.cell(75, 4.5, "Employee Signature", border=0)
    pdf.cell(36, 4.5, "", border=0)
    pdf.cell(75, 4.5, f"Signature of IT Representative ({it_rep[:22]})", border=0, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 8.5)
    pdf.cell(75, 5, f"Date: {issue_dt}", border=0)
    pdf.cell(36, 5, "", border=0)
    pdf.cell(75, 5, f"Date: {today_fmt}", border=0, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    # Bottom Acknowledgement Table
    pdf.set_fill_color(226, 232, 240)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(34, 7, "Collected By", border=1, fill=True)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.cell(54, 7, "", border=1)
    pdf.set_fill_color(226, 232, 240)
    pdf.set_font("Helvetica", "B", 8.5)
    pdf.cell(48, 7, "Employee Acknowledgement", border=1, fill=True)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.cell(50, 7, "", border=1, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    # Footer
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(71, 85, 105)
    pdf.cell(93, 5, "ITDOC01 - V4", border=0, align="L")
    pdf.set_font("Helvetica", "B", 9.5)
    pdf.cell(93, 5, brand_name, border=0, align="R")

    pdf_bytes = bytes(pdf.output())
    safe_aid = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (a.get("asset_id") or str(item_id)))
    disp = "attachment" if request.args.get("download") == "1" else "inline"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f'{disp}; filename="Allotment_Form_{safe_aid}.pdf"'},
    )


@app.route("/api/settings/allotment-template", methods=["GET"])
@require_perm("settings", "read")
def get_allotment_template_info():
    db = get_db()
    path, is_custom, name, upd = _get_active_allotment_template(db)
    return jsonify({
        "has_template": bool(path),
        "is_custom": is_custom,
        "filename": name,
        "updated_at": upd,
    })


@app.route("/api/settings/allotment-template/download", methods=["GET"])
@require_perm("settings", "read")
def download_allotment_template():
    db = get_db()
    path, _, name, _ = _get_active_allotment_template(db)
    if not path or not os.path.exists(path):
        return jsonify({"error": "No allotment template found"}), 404
    dl_name = name if name.lower().endswith(".docx") else "allotment_template.docx"
    return send_file(path, as_attachment=True, download_name=dl_name)


@app.route("/api/settings/allotment-template", methods=["POST"])
@require_perm("settings", "write")
def upload_allotment_template():
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "No .docx file uploaded"}), 400
    orig_name = secure_filename(f.filename)
    if not orig_name.lower().endswith(".docx"):
        return jsonify({"error": "Only Word (.docx) template files are supported"}), 400
    custom_path = os.path.join(UPLOAD_DIR, "allotment_template_custom.docx")
    f.save(custom_path)
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db = get_db()
    db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('allotment_template_name', ?)", (orig_name,))
    db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('allotment_template_updated_at', ?)", (now_iso,))
    log_history(db, session["staff_name"], "Settings", "TEMPLATE", "Update", f"Uploaded new Allotment Form template: {orig_name}")
    db.commit()
    return jsonify({"ok": True, "filename": orig_name, "updated_at": now_iso, "is_custom": True})


@app.route("/api/settings/allotment-template", methods=["DELETE"])
@require_perm("settings", "write")
def remove_allotment_template():
    custom_path = os.path.join(UPLOAD_DIR, "allotment_template_custom.docx")
    removed = False
    if os.path.exists(custom_path):
        os.remove(custom_path)
        removed = True
    db = get_db()
    db.execute("DELETE FROM app_settings WHERE key IN ('allotment_template_name', 'allotment_template_updated_at')")
    log_history(db, session["staff_name"], "Settings", "TEMPLATE", "Delete", "Removed custom Allotment Form template (reverted to default)")
    db.commit()
    _, is_custom, name, upd = _get_active_allotment_template(db)
    return jsonify({"ok": True, "removed": removed, "filename": name, "is_custom": is_custom, "updated_at": upd})


# ── Maintenance / Service Log, Backup Manager, Notifications & My Assets ─────
@app.route("/api/maintenance", methods=["GET", "POST"])
@require_perm("assets", "read")
def maintenance_collection():
    db = get_db()
    if request.method == "GET":
        rows = [dict(r) for r in db.execute("SELECT * FROM maintenance_logs ORDER BY id DESC").fetchall()]
        return jsonify(rows)
    if not has_perm("assets", "write"):
        return jsonify({"error": "Permission denied"}), 403
    data = request.get_json(force=True)
    asset_db_id = _fmt_int(data.get("asset_db_id"), 0) or None
    asset_code = (data.get("asset_code") or "").strip()
    if asset_db_id and not asset_code:
        ar = db.execute("SELECT asset_id FROM assets WHERE id = ?", (asset_db_id,)).fetchone()
        if ar:
            asset_code = ar["asset_id"]
    if not asset_code:
        return jsonify({"error": "Asset ID is required"}), 400
    status = (data.get("status") or "In Service").strip()
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cur = db.execute(
        "INSERT INTO maintenance_logs (asset_db_id, asset_code, service_type, vendor, ticket_ref, sent_date, return_date, cost, status, notes, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            asset_db_id, asset_code, (data.get("service_type") or "Preventive").strip(),
            (data.get("vendor") or "").strip(), (data.get("ticket_ref") or "").strip(),
            (data.get("sent_date") or datetime.date.today().strftime("%Y-%m-%d")).strip(),
            (data.get("return_date") or "").strip(), (data.get("cost") or "").strip(),
            status, (data.get("notes") or "").strip(), session["staff_name"], now_iso,
        ),
    )
    if asset_db_id and status == "In Service":
        db.execute("UPDATE assets SET status = 'Under Repair', updated_at = ? WHERE id = ? AND status != 'Scrap'", (now_iso, asset_db_id))
    log_history(db, session["staff_name"], "Maintenance", asset_code, "Create", f"Logged {data.get('service_type') or 'Preventive'} service for {asset_code} ({status})")
    db.commit()
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@app.route("/api/maintenance/<int:mid>", methods=["PUT", "DELETE"])
@require_perm("assets", "write")
def maintenance_item(mid):
    db = get_db()
    row = db.execute("SELECT * FROM maintenance_logs WHERE id = ?", (mid,)).fetchone()
    if not row:
        return jsonify({"error": "Maintenance record not found"}), 404
    old = dict(row)
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if request.method == "DELETE":
        db.execute("DELETE FROM maintenance_logs WHERE id = ?", (mid,))
        log_history(db, session["staff_name"], "Maintenance", old["asset_code"], "Delete", f"Deleted maintenance log #{mid} for {old['asset_code']}")
        db.commit()
        return jsonify({"ok": True})
    data = request.get_json(force=True)
    new_status = (data.get("status") or old["status"]).strip()
    ret_date = (data.get("return_date") or old.get("return_date") or "").strip()
    if new_status == "Completed" and not ret_date:
        ret_date = datetime.date.today().strftime("%Y-%m-%d")
    db.execute(
        "UPDATE maintenance_logs SET service_type = ?, vendor = ?, ticket_ref = ?, sent_date = ?, return_date = ?, cost = ?, status = ?, notes = ? WHERE id = ?",
        (
            (data.get("service_type") or old["service_type"]).strip(),
            (data.get("vendor") if "vendor" in data else old["vendor"] or "").strip(),
            (data.get("ticket_ref") if "ticket_ref" in data else old["ticket_ref"] or "").strip(),
            (data.get("sent_date") or old["sent_date"] or "").strip(),
            ret_date,
            (data.get("cost") if "cost" in data else old["cost"] or "").strip(),
            new_status,
            (data.get("notes") if "notes" in data else old["notes"] or "").strip(),
            mid,
        ),
    )
    if old.get("asset_db_id") and new_status == "Completed":
        db.execute("UPDATE assets SET status = 'In Stock', condition = 'Good', updated_at = ? WHERE id = ? AND status = 'Under Repair'", (now_iso, old["asset_db_id"]))
    log_history(db, session["staff_name"], "Maintenance", old["asset_code"], "Update", f"Updated maintenance log for {old['asset_code']} -> {new_status}")
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/backups", methods=["GET", "POST"])
@require_admin
def backups_collection():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    if request.method == "GET":
        items = []
        for fn in sorted(os.listdir(BACKUP_DIR), reverse=True):
            if fn.lower().endswith(".db"):
                fp = os.path.join(BACKUP_DIR, fn)
                st = os.stat(fp)
                items.append({
                    "filename": fn,
                    "size_kb": round(st.st_size / 1024, 1),
                    "modified": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                })
        return jsonify(items)
    if not has_perm("settings", "write"):
        return jsonify({"error": "Permission denied"}), 403
    snap_name = f"inventory_{datetime.datetime.now().strftime('%Y-%m-%d_%H%M%S')}.db"
    snap_path = os.path.join(BACKUP_DIR, snap_name)
    src = sqlite3.connect(DB_PATH, timeout=15.0)
    dst = sqlite3.connect(snap_path)
    src.backup(dst)
    dst.close()
    src.close()
    db = get_db()
    log_history(db, session["staff_name"], "Settings", snap_name, "Backup", f"Created database snapshot {snap_name}")
    db.commit()
    return jsonify({"ok": True, "filename": snap_name}), 201


@app.route("/api/backups/download/<path:filename>", methods=["GET"])
@require_admin
def download_specific_backup(filename):
    safe_fn = secure_filename(filename)
    fp = os.path.join(BACKUP_DIR, safe_fn)
    if not safe_fn.endswith(".db") or not os.path.exists(fp):
        return jsonify({"error": "Backup file not found"}), 404
    return send_file(fp, as_attachment=True, download_name=safe_fn)


@app.route("/api/backups/restore", methods=["POST"])
@require_admin
def restore_backup():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    import tempfile
    tmp_path = None
    src_path = None
    label = ""
    if request.files.get("file"):
        f = request.files["file"]
        raw = f.read()
        if not raw.startswith(b"SQLite format 3\x00"):
            return jsonify({"error": "Invalid SQLite database file"}), 400
        fd, tmp_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        with open(tmp_path, "wb") as out:
            out.write(raw)
        src_path = tmp_path
        label = secure_filename(f.filename)
    else:
        data = request.get_json(silent=True) or {}
        fn = secure_filename(data.get("filename") or "")
        fp = os.path.join(BACKUP_DIR, fn)
        if not fn.endswith(".db") or not os.path.exists(fp):
            return jsonify({"error": "Snapshot not found"}), 404
        src_path = fp
        label = fn
    try:
        # Close request db before restoring and save safety snapshot first
        cur_db = g.pop("db", None)
        if cur_db is not None:
            cur_db.close()
        safety_name = f"pre_restore_{datetime.datetime.now().strftime('%Y-%m-%d_%H%M%S')}.db"
        s_conn = sqlite3.connect(DB_PATH, timeout=15.0)
        d_conn = sqlite3.connect(os.path.join(BACKUP_DIR, safety_name))
        s_conn.backup(d_conn)
        d_conn.close()
        s_conn.close()

        r_src = sqlite3.connect(src_path)
        r_dst = sqlite3.connect(DB_PATH, timeout=15.0)
        r_src.backup(r_dst)
        r_dst.close()
        r_src.close()
        init_db()
        db = get_db()
        log_history(db, session["staff_name"], "Settings", label, "Restore", f"Restored database from {label} (safety copy: {safety_name})")
        db.commit()
        return jsonify({"ok": True, "restored_from": label, "safety_backup": safety_name})
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


@app.route("/api/settings/notifications", methods=["GET", "POST"])
@require_admin
def notification_settings():
    db = get_db()
    keys = ["alert_smtp_host", "alert_smtp_port", "alert_smtp_user", "alert_smtp_pass", "alert_email_to", "alert_teams_webhook"]
    if request.method == "GET":
        d = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM app_settings").fetchall()}
        return jsonify({k: ("" if k == "alert_smtp_pass" and d.get(k) else d.get(k, "")) for k in keys} | {"has_smtp_pass": bool(d.get("alert_smtp_pass"))})
    if not has_perm("settings", "write"):
        return jsonify({"error": "Permission denied"}), 403
    data = request.get_json(force=True)
    for k in keys:
        if k == "alert_smtp_pass" and not (data.get(k) or "").strip():
            continue
        db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)", (k, str(data.get(k) or "").strip()))
    log_history(db, session["staff_name"], "Settings", "Notifications", "Update", "Updated Email / Microsoft Teams alert settings")
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/alerts/dispatch", methods=["POST"])
@require_admin
def dispatch_alerts():
    import smtplib
    import urllib.request
    from email.message import EmailMessage

    db = get_db()
    cfg = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM app_settings").fetchall()}
    alerts_resp = get_alerts().get_json()
    alerts = alerts_resp.get("alerts") or []
    summary_lines = [f"- [{a['severity'].upper()}] {a['type']}: {a['title']} ({a['detail']})" for a in alerts[:20]]
    body_text = f"IT Asset Portal Alert Digest ({len(alerts)} active alert(s)):\n\n" + ("\n".join(summary_lines) if summary_lines else "All systems healthy. No active alerts.")

    results = {"alert_count": len(alerts), "teams_sent": False, "email_sent": False, "errors": []}
    webhook = (cfg.get("alert_teams_webhook") or "").strip()
    if webhook:
        try:
            payload = json.dumps({"text": body_text.replace("\n", "\n\n")}).encode("utf-8")
            req = urllib.request.Request(webhook, data=payload, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status < 300:
                    results["teams_sent"] = True
        except Exception as exc:
            results["errors"].append(f"Teams: {exc}")

    smtp_host = (cfg.get("alert_smtp_host") or "").strip()
    email_to = (cfg.get("alert_email_to") or "").strip()
    if smtp_host and email_to:
        try:
            msg = EmailMessage()
            msg["Subject"] = f"IT Asset Portal Alert Digest ({len(alerts)} active)"
            msg["From"] = cfg.get("alert_smtp_user") or "it-assets@localhost"
            msg["To"] = email_to
            msg.set_content(body_text)
            port = _fmt_int(cfg.get("alert_smtp_port"), 587)
            with smtplib.SMTP(smtp_host, port, timeout=10) as s:
                s.ehlo()
                try:
                    s.starttls()
                except Exception:
                    pass
                if cfg.get("alert_smtp_user") and cfg.get("alert_smtp_pass"):
                    s.login(cfg["alert_smtp_user"], cfg["alert_smtp_pass"])
                s.send_message(msg)
            results["email_sent"] = True
        except Exception as exc:
            results["errors"].append(f"Email: {exc}")

    if not webhook and not (smtp_host and email_to):
        return jsonify({"error": "Configure a Microsoft Teams Webhook URL or SMTP Email settings first."}), 400
    log_history(db, session["staff_name"], "Settings", "AlertDispatch", "Notify", f"Dispatched {len(alerts)} alert(s) (Teams={results['teams_sent']}, Email={results['email_sent']})")
    db.commit()
    return jsonify(results)


@app.route("/api/my-assets", methods=["GET"])
@require_login
def get_my_assets():
    db = get_db()
    staff = (session.get("staff_name") or "").strip().lower()
    uname = (session.get("username") or "").strip().lower()
    matches = {x for x in (staff, uname) if x}
    all_assets = [_row_to_asset(r) for r in db.execute("SELECT * FROM assets WHERE status != 'Scrap' ORDER BY id DESC").fetchall()]
    my_it = [a for a in all_assets if (a.get("assigned_to") or "").strip().lower() in matches]
    my_acc = [
        dict(r) for r in db.execute(
            """
            SELECT su.*, si.storage_id, si.site, si.location, si.category, si.item_description
            FROM storage_units su
            JOIN storage_items si ON su.storage_item_id = si.id
            WHERE LOWER(TRIM(su.assigned_to)) IN ({})
            ORDER BY su.id DESC
            """.format(",".join("?" for _ in matches) or "''"),
            list(matches),
        ).fetchall()
    ] if matches else []
    return jsonify({"staff_name": session.get("staff_name"), "assets": my_it, "accessories": my_acc})


@app.route("/api/auth/signature", methods=["GET", "POST"])
@require_login
def my_signature():
    db = get_db()
    uname = session.get("username") or ""
    if request.method == "GET":
        row = db.execute("SELECT signature_b64 FROM users WHERE username = ?", (uname,)).fetchone()
        return jsonify({"signature_b64": row["signature_b64"] if row and row["signature_b64"] else ""})
    data = request.get_json(force=True)
    sig = (data.get("signature_b64") or "").strip()
    db.execute("UPDATE users SET signature_b64 = ? WHERE username = ?", (sig, uname))
    log_history(db, session["staff_name"], "Auth", uname, "SignatureUpdate", "Updated IT Representative digital signature")
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/assets/<int:item_id>/sign", methods=["POST"])
@require_login
def sign_asset_form(item_id):
    import hashlib
    db = get_db()
    row = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not row:
        return jsonify({"error": "Asset not found"}), 404
    a = dict(row)
    data = request.get_json(force=True)
    role = (data.get("role") or "employee").strip().lower()
    sig = (data.get("signature_b64") or "").strip()
    today_fmt = datetime.date.today().strftime("%d/%m/%Y")
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ip_addr = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
    if role == "it":
        if not has_perm("assets", "write"):
            return jsonify({"error": "Permission denied"}), 403
        if not sig:
            ur = db.execute("SELECT signature_b64 FROM users WHERE username = ?", (session.get("username", ""),)).fetchone()
            sig = ur["signature_b64"] if ur and ur["signature_b64"] else ""
        if not sig:
            return jsonify({"error": "No IT Representative signature saved. Draw or upload your signature first."}), 400
        sref = "ES-" + hashlib.sha256(f"it|{item_id}|{session['staff_name']}|{now_iso}".encode()).hexdigest()[:10].upper()
        db.execute("UPDATE assets SET it_signature_b64 = ?, it_signed_by = ?, it_signed_at = ?, it_sign_ip = ?, it_sign_ref = ? WHERE id = ?", (sig, session["staff_name"], today_fmt, ip_addr, sref, item_id))
        log_history(db, session["staff_name"], "IT Assets", a["asset_id"], "Sign", f"IT Rep e-Signed {a['asset_id']} (Ref: {sref}, IP: {ip_addr})")
    else:
        staff_l = (session.get("staff_name") or "").strip().lower()
        uname_l = (session.get("username") or "").strip().lower()
        is_assignee = (a.get("assigned_to") or "").strip().lower() in {staff_l, uname_l}
        if not (is_assignee or has_perm("assets", "write")):
            return jsonify({"error": "Permission denied"}), 403
        if not sig:
            return jsonify({"error": "Please draw your signature before saving"}), 400
        sref = "ES-" + hashlib.sha256(f"emp|{item_id}|{a.get('assigned_to')}|{now_iso}".encode()).hexdigest()[:10].upper()
        db.execute("UPDATE assets SET employee_signature_b64 = ?, employee_signed_at = ?, employee_sign_ip = ?, employee_sign_ref = ? WHERE id = ?", (sig, today_fmt, ip_addr, sref, item_id))
        log_history(db, session["staff_name"], "IT Assets", a["asset_id"], "Sign", f"Employee e-Signed {a['asset_id']} (Ref: {sref}, IP: {ip_addr})")
    db.commit()
    return jsonify({"ok": True, "signed_at": today_fmt, "sign_ref": sref, "ip": ip_addr})


@app.route("/api/assets/<int:item_id>/sign-link", methods=["POST"])
@require_perm("assets", "write")
def create_asset_sign_link(item_id):
    import secrets
    db = get_db()
    row = db.execute("SELECT id, asset_id, sign_token FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not row:
        return jsonify({"error": "Asset not found"}), 404
    tok = row["sign_token"] or secrets.token_urlsafe(20)
    if not row["sign_token"]:
        db.execute("UPDATE assets SET sign_token = ? WHERE id = ?", (tok, item_id))
        db.commit()
    return jsonify({"ok": True, "token": tok, "url": f"/sign-allotment/{tok}"})


@app.route("/sign-allotment/<token>/pdf", methods=["GET"])
def public_sign_allotment_pdf(token):
    db = get_db()
    row = db.execute("SELECT id FROM assets WHERE sign_token = ?", (token,)).fetchone()
    if not row:
        return "Invalid or expired signing link.", 404
    return _render_allotment_pdf_for_asset(row["id"])


@app.route("/sign-allotment/<token>", methods=["GET", "POST"])
def public_sign_allotment(token):
    import html as _html
    db = get_db()
    row = db.execute("SELECT * FROM assets WHERE sign_token = ?", (token,)).fetchone()
    if not row:
        return "Invalid or expired signing link.", 404
    a = dict(row)
    if request.method == "POST":
        import hashlib
        data = request.get_json(force=True)
        sig = (data.get("signature_b64") or "").strip()
        if not sig:
            return jsonify({"error": "Signature is required"}), 400
        today_fmt = datetime.date.today().strftime("%d/%m/%Y")
        now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ip_addr = request.headers.get("X-Forwarded-For", request.remote_addr or "").split(",")[0].strip()
        sref = "ES-" + hashlib.sha256(f"emp|{a['id']}|{a.get('assigned_to')}|{now_iso}".encode()).hexdigest()[:10].upper()
        db.execute("UPDATE assets SET employee_signature_b64 = ?, employee_signed_at = ?, employee_sign_ip = ?, employee_sign_ref = ? WHERE id = ?", (sig, today_fmt, ip_addr, sref, a["id"]))
        log_history(db, a.get("assigned_to") or "Employee", "IT Assets", a["asset_id"], "Sign", f"Employee e-Signed via link for {a['asset_id']} (Ref: {sref}, IP: {ip_addr})")
        db.commit()
        return jsonify({"ok": True, "signed_at": today_fmt, "sign_ref": sref})
    already = bool(a.get("employee_signature_b64"))
    emp_name_esc = _html.escape(a.get("assigned_to") or "Employee")
    aid_esc = _html.escape(a["asset_id"])
    dept_esc = _html.escape(a.get("department") or "—")
    dev_esc = _html.escape(((a.get("make_model") or "") + " " + (a.get("item_description") or "")).strip() or "—")
    ser_esc = _html.escape(a.get("serial_number") or "—")
    iss_esc = _html.escape(a.get("issued_date") or "—")
    tok_esc = _html.escape(token)
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>E-Sign IT Asset Allotment Form - {aid_esc}</title>
<style>
*{{box-sizing:border-box}}
body{{font-family:'Segoe UI',system-ui,sans-serif;background:#F1F5F9;margin:0;padding:20px;color:#0F172A}}
.wrap{{max-width:1040px;margin:0 auto;display:grid;grid-template-columns:1.25fr 1fr;gap:18px;align-items:start}}
@media(max-width:860px){{.wrap{{grid-template-columns:1fr}}}}
.card{{background:#fff;border:1px solid #E2E8F0;border-radius:14px;padding:20px;box-shadow:0 10px 28px rgba(15,23,42,.07)}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:8px;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;padding:10px 12px;font-size:12.5px;margin:10px 0 14px}}
iframe{{width:100%;height:560px;border:1px solid #CBD5E1;border-radius:10px;background:#fff}}
.tabs{{display:grid;grid-template-columns:1fr 1fr;gap:6px;background:#F1F5F9;padding:4px;border-radius:10px;margin-bottom:12px}}
.tab{{border:none;background:transparent;padding:8px;border-radius:7px;font-weight:700;font-size:12.5px;color:#64748B;cursor:pointer}}
.tab.active{{background:#fff;color:#0F172A;box-shadow:0 2px 6px rgba(15,23,42,.08)}}
.pills{{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}}
.pill{{padding:5px 10px;border-radius:999px;border:1px solid #E2E8F0;background:#fff;font-size:11.5px;font-weight:600;color:#64748B;cursor:pointer}}
.pill.active{{border-color:#2563EB;background:#EFF6FF;color:#1D4ED8}}
.inp{{width:100%;padding:9px 11px;border:1px solid #CBD5E1;border-radius:9px;font-size:13.5px;margin-bottom:10px}}
canvas{{border:1.5px dashed #94A3B8;border-radius:10px;width:100%;touch-action:none;background:#fff}}
#sig-pad{{height:150px;cursor:crosshair}}
#typed-canvas{{height:112px}}
.btn{{padding:9px 16px;border-radius:9px;border:1px solid #CBD5E1;font-weight:600;cursor:pointer;font-size:13px;background:#fff}}
.btn-p{{background:#2563EB;color:#fff;border-color:#2563EB}}
.hidden{{display:none}}
</style></head><body>
<div class="wrap">
  <div class="card">
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;">
      <div>
        <div style="font-weight:800;font-size:15px;">Live Allotment Form PDF — {aid_esc}</div>
        <div style="font-size:12px;color:#64748B;">Review the document before applying your e-signature.</div>
      </div>
      <a href="/sign-allotment/{tok_esc}/pdf" target="_blank" class="btn" style="text-decoration:none;">Open Full PDF</a>
    </div>
    <iframe id="pdf-frame" src="/sign-allotment/{tok_esc}/pdf#toolbar=0&view=FitH" title="Allotment Form PDF"></iframe>
  </div>
  <div class="card">
    <h2 style="margin:0 0 4px;font-size:18px;">E-Sign Asset Allotment</h2>
    <div style="font-size:12.5px;color:#64748B;">Verify details and apply your electronic signature onto the PDF.</div>
    <div class="grid">
      <div><strong>Employee:</strong> {emp_name_esc}</div>
      <div><strong>Department:</strong> {dept_esc}</div>
      <div><strong>Asset ID:</strong> {aid_esc}</div>
      <div><strong>Device:</strong> {dev_esc}</div>
      <div><strong>Serial No.:</strong> {ser_esc}</div>
      <div><strong>Issue Date:</strong> {iss_esc}</div>
    </div>
    {'<div id="signed-banner" style="padding:10px;background:#D1FAE5;color:#047857;border-radius:8px;font-size:12.5px;font-weight:600;margin-bottom:12px;">Signed on ' + _html.escape(a.get('employee_signed_at') or '') + ' (' + _html.escape(a.get('employee_sign_ref') or '') + '). You may update below if needed.</div>' if already else '<div id="signed-banner" class="hidden" style="padding:10px;background:#D1FAE5;color:#047857;border-radius:8px;font-size:12.5px;font-weight:600;margin-bottom:12px;"></div>'}
    <div class="tabs">
      <button type="button" class="tab active" id="tab-type" onclick="setTab('type')">Type E-Sign</button>
      <button type="button" class="tab" id="tab-draw" onclick="setTab('draw')">Draw Signature</button>
    </div>
    <div id="panel-type">
      <label style="font-size:12px;font-weight:700;display:block;margin-bottom:4px;">Full Name on Signature</label>
      <input class="inp" id="typed-name" type="text" value="{emp_name_esc}" oninput="renderTyped()" />
      <div class="pills">
        <button type="button" class="pill active" onclick="setStyle('script',this)">Classic Script</button>
        <button type="button" class="pill" onclick="setStyle('clean',this)">Executive Sans</button>
        <button type="button" class="pill" onclick="setStyle('stamp',this)">Verified Stamp</button>
      </div>
      <canvas id="typed-canvas" width="440" height="120"></canvas>
    </div>
    <div id="panel-draw" class="hidden">
      <canvas id="sig-pad" width="460" height="150"></canvas>
      <div style="margin-top:8px;"><button type="button" class="btn" onclick="clearPad()">Clear Pad</button></div>
    </div>
    <div style="display:flex;justify-content:flex-end;margin-top:14px;">
      <button type="button" class="btn btn-p" onclick="submitSig()">Apply E-Sign to PDF</button>
    </div>
    <div id="msg" style="margin-top:10px;font-size:12.5px;font-weight:600;"></div>
  </div>
</div>
<script>
let mode='type',style='script';
const tc=document.getElementById('typed-canvas'),tctx=tc.getContext('2d');
const c=document.getElementById('sig-pad'),ctx=c.getContext('2d');let draw=false,hasInk=false;
ctx.lineWidth=2.4;ctx.lineCap='round';ctx.strokeStyle='#0F172A';
function pos(e){{const r=c.getBoundingClientRect();const p=e.touches?e.touches[0]:e;return{{x:(p.clientX-r.left)*(c.width/r.width),y:(p.clientY-r.top)*(c.height/r.height)}};}}
c.onmousedown=c.ontouchstart=e=>{{e.preventDefault();draw=true;hasInk=true;const p=pos(e);ctx.beginPath();ctx.moveTo(p.x,p.y);}};
c.onmousemove=c.ontouchmove=e=>{{if(!draw)return;e.preventDefault();const p=pos(e);ctx.lineTo(p.x,p.y);ctx.stroke();}};
window.onmouseup=window.ontouchend=()=>{{draw=false;}};
function setTab(t){{mode=t;document.getElementById('tab-type').classList.toggle('active',t==='type');document.getElementById('tab-draw').classList.toggle('active',t==='draw');document.getElementById('panel-type').classList.toggle('hidden',t!=='type');document.getElementById('panel-draw').classList.toggle('hidden',t!=='draw');if(t==='type')renderTyped();}}
function setStyle(s,el){{style=s;document.querySelectorAll('.pill').forEach(p=>p.classList.remove('active'));el.classList.add('active');renderTyped();}}
function renderTyped(){{tctx.clearRect(0,0,tc.width,tc.height);const nm=(document.getElementById('typed-name').value||'').trim();if(!nm)return '';tctx.textAlign='center';tctx.textBaseline='middle';const cx=tc.width/2;if(style==='stamp'){{tctx.strokeStyle='#1D4ED8';tctx.lineWidth=2;tctx.strokeRect(18,12,tc.width-36,tc.height-24);tctx.fillStyle='#0F172A';let sz=26;tctx.font=`italic 700 ${{sz}}px Georgia,serif`;while(tctx.measureText(nm).width>tc.width-68&&sz>14){{sz-=2;tctx.font=`italic 700 ${{sz}}px Georgia,serif`;}}tctx.fillText(nm,cx,48);tctx.fillStyle='#2563EB';tctx.font='700 11px sans-serif';tctx.fillText('ELECTRONICALLY SIGNED | '+new Date().toLocaleDateString('en-GB'),cx,86);}}else if(style==='clean'){{tctx.fillStyle='#0F172A';let sz=32;tctx.font=`700 ${{sz}}px sans-serif`;while(tctx.measureText(nm).width>tc.width-40&&sz>16){{sz-=2;tctx.font=`700 ${{sz}}px sans-serif`;}}tctx.fillText(nm,cx,50);tctx.strokeStyle='#64748B';tctx.lineWidth=1.4;tctx.beginPath();tctx.moveTo(64,78);tctx.lineTo(tc.width-64,78);tctx.stroke();tctx.fillStyle='#475569';tctx.font='600 10.5px sans-serif';tctx.fillText('e-Signed '+new Date().toLocaleDateString('en-GB'),cx,95);}}else{{tctx.fillStyle='#0F172A';let sz=44;tctx.font=`italic 600 ${{sz}}px "Brush Script MT","Lucida Handwriting",Georgia,serif`;while(tctx.measureText(nm).width>tc.width-36&&sz>18){{sz-=2;tctx.font=`italic 600 ${{sz}}px "Brush Script MT","Lucida Handwriting",Georgia,serif`;}}tctx.fillText(nm,cx,52);tctx.strokeStyle='#1E293B';tctx.lineWidth=1.6;tctx.beginPath();tctx.moveTo(75,84);tctx.quadraticCurveTo(cx,77,tc.width-75,86);tctx.stroke();}}return tc.toDataURL('image/png');}}
renderTyped();
function showMsg(txt,ok){{const m=document.getElementById('msg');m.style.color=ok?'#047857':'#B91C1C';m.textContent=txt;}}
function clearPad(){{ctx.clearRect(0,0,c.width,c.height);hasInk=false;showMsg('',true);}}
async function submitSig(){{let b64='';if(mode==='type'){{b64=renderTyped();if(!b64)return showMsg('Please type your full name first.',false);}}else{{if(!hasInk)return showMsg('Please draw your signature first.',false);b64=c.toDataURL('image/png');}}
const r=await fetch(location.pathname,{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{signature_b64:b64}})}});
const d=await r.json();if(!r.ok)return showMsg(d.error||'Failed to save signature',false);
const bn=document.getElementById('signed-banner');bn.classList.remove('hidden');bn.textContent='E-Signed on '+d.signed_at+' ('+d.sign_ref+'). PDF updated on the left.';
document.getElementById('pdf-frame').src='/sign-allotment/{tok_esc}/pdf?t='+Date.now()+'#toolbar=0&view=FitH';
showMsg('E-Signature stamped onto Allotment PDF ('+d.sign_ref+').',true);}}
</script></body></html>"""


@app.route("/api/backups/download", methods=["GET"])
@require_admin
def download_db_backup():
    if not os.path.exists(DB_PATH):
        return jsonify({"error": "Database not found"}), 404
    return send_file(DB_PATH, as_attachment=True, download_name=f"inventory_backup_{datetime.date.today()}.db")


@app.route("/api/server/info", methods=["GET"])
@require_admin
def get_server_info():
    import platform
    db_size_kb = round(os.path.getsize(DB_PATH) / 1024, 1) if os.path.exists(DB_PATH) else 0
    bak_files = [f for f in os.listdir(BACKUP_DIR) if f.lower().endswith(".db")] if os.path.exists(BACKUP_DIR) else []
    return jsonify({
        "app_env": cfg.APP_ENV,
        "host": cfg.HOST,
        "port": cfg.PORT,
        "threads": cfg.THREADS,
        "debug": cfg.DEBUG,
        "db_path": DB_PATH,
        "db_size_kb": db_size_kb,
        "backup_dir": BACKUP_DIR,
        "backup_count": len(bak_files),
        "python_version": platform.python_version(),
        "server_time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    })


@app.route("/api/assets/template", methods=["GET"])
def download_bulk_template():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Bulk_Import_Template"
    ws.append(["Asset ID", "Category", "Item Description", "Make", "Model", "Serial Number", "Quantity", "Condition", "Status", "Site", "Location", "Storage ID", "Assigned To", "Ticket Ref", "Purchase Date", "Last Verified", "Verified By", "Remarks"])
    ws.append(["AST-BD-LPT-001", "Laptop", "Dell Latitude 5440", "Dell", "Latitude 5440", "SN123456", 1, "New", "In Stock", "Bidadi - Plant", "IT Store", "ST-01", "IT Storage", "INC001", "2026-11-27", "2026-11-27", "IT Admin", "Sample row"])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name="Bulk_Asset_Import_Template.xlsx")


@app.route("/api/assets/import", methods=["POST"])
@require_perm("assets", "write")
def bulk_import_assets():
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    f = request.files["file"]
    fname = (f.filename or "").lower()
    rows_to_add = []
    if fname.endswith(".csv"):
        for r in csv.DictReader(io.StringIO(f.read().decode("utf-8-sig", errors="replace"))):
            rows_to_add.append({k.strip().lower(): v for k, v in r.items() if k})
    elif fname.endswith(".xlsx"):
        wb = openpyxl.load_workbook(f, data_only=True)
        ws = wb.active
        headers = [str(c.value or "").strip().lower() for c in ws[1]]
        for row in ws.iter_rows(min_row=2, values_only=True):
            if any(row):
                rows_to_add.append({headers[i]: row[i] for i in range(min(len(headers), len(row))) if headers[i]})
    else:
        return jsonify({"error": "Please upload a .xlsx or .csv file"}), 400

    db = get_db()
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    imported = 0
    for r in rows_to_add:
        aid = _fmt_str(r.get("asset id") or r.get("asset_id"))
        if not aid:
            continue
        mk = _fmt_str(r.get("make"))
        md = _fmt_str(r.get("model"))
        mm = _fmt_str(r.get("make / model") or r.get("make_model"))
        if mk or md:
            mm = f"{mk} {md}".strip()
        elif mm:
            parts = mm.split(None, 1)
            mk, md = parts[0], (parts[1] if len(parts) > 1 else "")
        db.execute(
            """
            INSERT INTO assets (
                asset_id, category, item_description, make, model, make_model, serial_number,
                quantity, condition, status, site, location, storage_id, assigned_to,
                ticket_ref, purchase_date, last_verified, verified_by, remarks, created_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                aid, _fmt_str(r.get("category")), _fmt_str(r.get("item description") or r.get("item_description")),
                mk, md, mm, _fmt_str(r.get("serial number") or r.get("serial_number")),
                _fmt_int(r.get("quantity"), 1), _fmt_str(r.get("condition")) or "New", _fmt_str(r.get("status")) or "In Stock",
                _fmt_str(r.get("site")) or "Bidadi - Plant", _fmt_str(r.get("location")), _fmt_str(r.get("storage id") or r.get("storage_id")),
                _fmt_str(r.get("assigned to") or r.get("assigned_to")), _fmt_str(r.get("ticket ref") or r.get("ticket_ref") or r.get("ticket / reference")),
                _fmt_date(r.get("purchase date") or r.get("purchase_date")), _fmt_date(r.get("last verified") or r.get("last_verified")),
                _fmt_str(r.get("verified by") or r.get("verified_by")), _fmt_str(r.get("remarks")), session["username"], now_iso,
            ),
        )
        imported += 1

    log_history(db, session["staff_name"], "IT Assets", "BULK", "BulkImport", f"Bulk imported {imported} assets from {f.filename}")
    db.commit()
    return jsonify({"ok": True, "imported": imported})


# ── Storage CRUD + Ownership + Approval Integration ──────────────────────────
def _row_to_storage(r, interval_days=None):
    d = dict(r)
    mk = (d.get("make") or "").strip()
    md = (d.get("model") or "").strip()
    mm = (d.get("make_model") or "").strip()
    if not mk and not md and mm:
        parts = mm.split(None, 1)
        mk, md = parts[0], (parts[1] if len(parts) > 1 else "")
    d["make"] = mk
    d["model"] = md
    if not mm and (mk or md):
        d["make_model"] = f"{mk} {md}".strip()
    avail = max(0, (d.get("quantity") or 0) - (d.get("issued_allocated") or 0))
    d["available_stock"] = avail
    d["stock_status"] = "LOW" if avail < (d.get("minimum_stock") or 0) else "OK"
    iv = interval_days if interval_days is not None else get_audit_interval_days()
    d["verification"] = compute_verification(d.get("last_checked"), "Active", d.get("audit_pending", 0), iv)
    d["next_audit_due"] = ""
    if d.get("last_checked"):
        try:
            dt = datetime.datetime.strptime(d["last_checked"][:10], "%Y-%m-%d").date()
            d["next_audit_due"] = (dt + datetime.timedelta(days=iv)).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return d


def _sync_storage_units(db, storage_item_id, units, default_mm="", default_cond="New", issued_cnt=0, default_make="", default_model=""):
    if units is None:
        return
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    st_row = db.execute("SELECT asset_id FROM storage_items WHERE id = ?", (storage_item_id,)).fetchone()
    parent_aid = (st_row["asset_id"] if st_row and st_row["asset_id"] else f"ACC-{storage_item_id:03d}").strip()
    db.execute("DELETE FROM storage_units WHERE storage_item_id = ?", (storage_item_id,))
    serials = []
    for idx, u in enumerate(units):
        u_aid = (u.get("asset_id") or f"{parent_aid}-{idx+1:02d}").strip()
        sn = (u.get("serial_number") or "").strip()
        umk = (u.get("make") if "make" in u else default_make or "").strip()
        umd = (u.get("model") if "model" in u else default_model or "").strip()
        mm = (u.get("make_model") or f"{umk} {umd}".strip() or default_mm or "").strip()
        if not umk and not umd and mm:
            pts = mm.split(None, 1)
            umk, umd = pts[0], (pts[1] if len(pts) > 1 else "")
        cond = (u.get("condition") or default_cond or "New").strip()
        st = (u.get("status") or ("Issued" if idx < issued_cnt else "Available")).strip()
        ass = (u.get("assigned_to") or "").strip()
        if sn:
            serials.append(sn)
        db.execute(
            "INSERT INTO storage_units (storage_item_id, asset_id, serial_number, make, model, make_model, condition, status, assigned_to, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (storage_item_id, u_aid, sn, umk, umd, mm, cond, st, ass, now_iso),
        )
    if serials:
        db.execute("UPDATE storage_items SET serial_number = ? WHERE id = ?", (", ".join(serials), storage_item_id))


def _apply_create_storage(db, data, owner):
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    units = data.get("units")
    serial_str = data.get("serial_number", "")
    if isinstance(units, list):
        serials = [(u.get("serial_number") or "").strip() for u in units if (u.get("serial_number") or "").strip()]
        if serials:
            serial_str = ", ".join(serials)
    acc_asset_id = (data.get("asset_id") or "").strip()
    if not acc_asset_id:
        next_num = (db.execute("SELECT COALESCE(MAX(id), 0) FROM storage_items").fetchone()[0] or 0) + 1
        acc_asset_id = f"ACC-{next_num:03d}"
    mk = (data.get("make") or "").strip()
    md = (data.get("model") or "").strip()
    mm = (data.get("make_model") or f"{mk} {md}".strip()).strip()
    fields = ["storage_id", "site", "location", "asset_id", "make", "model", "make_model", "serial_number", "category", "item_description", "quantity", "issued_allocated", "minimum_stock", "condition", "cost", "last_checked", "checked_by", "remarks"]
    vals = [
        data.get("storage_id", ""), data.get("site") or "Bidadi - Plant", data.get("location", ""), acc_asset_id, mk, md, mm, serial_str,
        data.get("category", ""), data.get("item_description", ""),
        _fmt_int(data.get("quantity"), 0), _fmt_int(data.get("issued_allocated"), 0), _fmt_int(data.get("minimum_stock"), 1),
        data.get("condition", "New"), data.get("cost", ""), data.get("last_checked", ""), data.get("checked_by", ""), data.get("remarks", ""),
    ]
    cur = db.execute(f"INSERT INTO storage_items ({', '.join(fields)}, created_by, updated_at) VALUES ({', '.join(['?']*len(fields))}, ?, ?)", vals + [owner, now_iso])
    new_id = cur.lastrowid
    if isinstance(units, list):
        _sync_storage_units(db, new_id, units, mm, data.get("condition", "New"), _fmt_int(data.get("issued_allocated"), 0), mk, md)
    return new_id


def _apply_update_storage(db, item_id, data):
    old_d = dict(db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone())
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    units = data.get("units")
    serial_str = data.get("serial_number", old_d.get("serial_number", ""))
    if isinstance(units, list):
        serials = [(u.get("serial_number") or "").strip() for u in units if (u.get("serial_number") or "").strip()]
        serial_str = ", ".join(serials) if serials else serial_str
    mk = (data.get("make") if "make" in data else old_d.get("make", "")).strip()
    md = (data.get("model") if "model" in data else old_d.get("model", "")).strip()
    mm = (data.get("make_model") or f"{mk} {md}".strip() or old_d.get("make_model", "")).strip()
    fields = ["storage_id", "site", "location", "asset_id", "make", "model", "make_model", "serial_number", "category", "item_description", "quantity", "issued_allocated", "minimum_stock", "condition", "cost", "last_checked", "checked_by", "remarks"]
    vals = [
        data.get("storage_id", old_d["storage_id"]), data.get("site", old_d.get("site", "")), data.get("location", old_d["location"]), data.get("asset_id", old_d["asset_id"]), mk, md, mm, serial_str,
        data.get("category", old_d["category"]), data.get("item_description", old_d["item_description"]),
        _fmt_int(data.get("quantity"), old_d["quantity"]), _fmt_int(data.get("issued_allocated"), old_d["issued_allocated"]), _fmt_int(data.get("minimum_stock"), old_d["minimum_stock"]),
        data.get("condition", old_d["condition"]), data.get("cost", old_d.get("cost", "")), data.get("last_checked", old_d["last_checked"]), data.get("checked_by", old_d["checked_by"]), data.get("remarks", old_d["remarks"]),
    ]
    db.execute(f"UPDATE storage_items SET {', '.join(f'{f} = ?' for f in fields)}, audit_pending = 1, updated_at = ? WHERE id = ?", vals + [now_iso, item_id])
    if isinstance(units, list):
        _sync_storage_units(db, item_id, units, mm, data.get("condition", old_d["condition"]), _fmt_int(data.get("issued_allocated"), old_d["issued_allocated"]), mk, md)


@app.route("/api/storage/<int:item_id>/units", methods=["GET"])
@require_perm("storage", "read")
def get_storage_units(item_id):
    db = get_db()
    st = db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone()
    if not st:
        return jsonify({"error": "Accessory not found"}), 404
    s = _row_to_storage(st)
    units = [dict(r) for r in db.execute("SELECT * FROM storage_units WHERE storage_item_id = ? ORDER BY id", (item_id,)).fetchall()]
    total = max(0, _fmt_int(s.get("quantity"), 0))
    issued_cnt = max(0, _fmt_int(s.get("issued_allocated"), 0))
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    parent_aid = (s.get("asset_id") or f"ACC-{item_id:03d}").strip()
    changed = False
    for idx, u in enumerate(units):
        if not (u.get("asset_id") or "").strip():
            u_aid = f"{parent_aid}-{idx+1:02d}"
            u["asset_id"] = u_aid
            db.execute("UPDATE storage_units SET asset_id = ? WHERE id = ?", (u_aid, u["id"]))
            changed = True
    if len(units) < total:
        base_serials = [x.strip() for x in (s.get("serial_number") or "").split(",") if x.strip()]
        for idx in range(len(units), total):
            u_aid = f"{parent_aid}-{idx+1:02d}"
            sn = base_serials[idx] if idx < len(base_serials) else ""
            u_status = "Issued" if idx < issued_cnt else "Available"
            cur = db.execute(
                "INSERT INTO storage_units (storage_item_id, asset_id, serial_number, make, model, make_model, condition, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (item_id, u_aid, sn, s.get("make") or "", s.get("model") or "", s.get("make_model") or "", s.get("condition") or "New", u_status, now_iso),
            )
            units.append({
                "id": cur.lastrowid, "storage_item_id": item_id, "asset_id": u_aid, "serial_number": sn,
                "make": s.get("make") or "", "model": s.get("model") or "", "make_model": s.get("make_model") or "", "condition": s.get("condition") or "New",
                "status": u_status, "assigned_to": "", "created_at": now_iso,
            })
            changed = True
    if changed:
        db.commit()
    return jsonify({"item": s, "units": units})


@app.route("/api/storage/<int:item_id>/units", methods=["PUT"])
@require_perm("storage", "write")
def save_storage_units(item_id):
    data = request.get_json(force=True)
    db = get_db()
    for u in (data.get("units") or []):
        if u.get("id"):
            umk = (u.get("make") or "").strip()
            umd = (u.get("model") or "").strip()
            umm = (u.get("make_model") or f"{umk} {umd}".strip()).strip()
            if "asset_id" in u:
                db.execute(
                    "UPDATE storage_units SET asset_id = ?, serial_number = ?, make = ?, model = ?, make_model = ?, condition = ? WHERE id = ? AND storage_item_id = ?",
                    ((u.get("asset_id") or "").strip(), (u.get("serial_number") or "").strip(), umk, umd, umm, (u.get("condition") or "New").strip(), int(u["id"]), item_id),
                )
            else:
                db.execute(
                    "UPDATE storage_units SET serial_number = ?, make = ?, model = ?, make_model = ?, condition = ? WHERE id = ? AND storage_item_id = ?",
                    ((u.get("serial_number") or "").strip(), umk, umd, umm, (u.get("condition") or "New").strip(), int(u["id"]), item_id),
                )
    all_units = db.execute("SELECT serial_number FROM storage_units WHERE storage_item_id = ? ORDER BY id", (item_id,)).fetchall()
    serials = ", ".join((r["serial_number"] or "").strip() for r in all_units if (r["serial_number"] or "").strip())
    db.execute("UPDATE storage_items SET serial_number = ? WHERE id = ?", (serials, item_id))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/storage/<int:item_id>/units/<int:unit_id>/assign", methods=["POST"])
@require_perm("storage", "write")
def assign_storage_unit(item_id, unit_id):
    data = request.get_json(force=True)
    assigned_to = (data.get("assigned_to") or "").strip()
    if not assigned_to:
        return jsonify({"error": "Assigned To is required"}), 400
    db = get_db()
    unit = db.execute("SELECT * FROM storage_units WHERE id = ? AND storage_item_id = ?", (unit_id, item_id)).fetchone()
    if not unit:
        return jsonify({"error": "Unit not found"}), 404
    u = dict(unit)
    if u["status"] != "Available":
        return jsonify({"error": "This unit is already issued"}), 400
    db.execute("UPDATE storage_units SET status = 'Issued', assigned_to = ? WHERE id = ?", (assigned_to, unit_id))
    _apply_storage_assign(db, item_id, {**data, "quantity": 1, "serial_number": u.get("serial_number", ""), "make_model": u.get("make_model", ""), "unit_asset_id": u.get("asset_id") or "", "_unit_already_marked": True}, session["username"])
    log_history(db, session["staff_name"], "Accessories", f"{item_id}-U{unit_id}", "UnitAssign", f"Assigned unit (SN: {u.get('serial_number') or 'N/A'}) to {assigned_to}", u, data)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/storage/<int:item_id>/units", methods=["POST"])
@require_perm("storage", "write")
def add_storage_unit(item_id):
    db = get_db()
    st = db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone()
    if not st:
        return jsonify({"error": "Accessory not found"}), 404
    s = dict(st)
    data = request.get_json(silent=True) or {}
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    existing_cnt = db.execute("SELECT COUNT(*) FROM storage_units WHERE storage_item_id = ?", (item_id,)).fetchone()[0]
    parent_aid = (s.get("asset_id") or f"ACC-{item_id:03d}").strip()
    u_aid = (data.get("asset_id") or f"{parent_aid}-{existing_cnt + 1:02d}").strip()
    sn = (data.get("serial_number") or "").strip()
    mk = (data.get("make") or s.get("make") or "").strip()
    md = (data.get("model") or s.get("model") or "").strip()
    mm = (data.get("make_model") or f"{mk} {md}".strip() or s.get("make_model") or "").strip()
    cond = (data.get("condition") or s.get("condition") or "New").strip()
    cur = db.execute(
        "INSERT INTO storage_units (storage_item_id, asset_id, serial_number, make, model, make_model, condition, status, assigned_to, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'Available', '', ?)",
        (item_id, u_aid, sn, mk, md, mm, cond, now_iso),
    )
    new_qty = max(existing_cnt + 1, _fmt_int(s.get("quantity"), 0) + 1)
    db.execute("UPDATE storage_items SET quantity = ?, updated_at = ? WHERE id = ?", (new_qty, now_iso, item_id))
    log_history(db, session["staff_name"], "Accessories", s["storage_id"], "UnitAdd", f"Added unit {u_aid} to {s['storage_id']}")
    db.commit()
    return jsonify({"ok": True, "unit_id": cur.lastrowid, "asset_id": u_aid})


@app.route("/api/storage/<int:item_id>/units/<int:unit_id>", methods=["DELETE"])
@require_perm("storage", "write")
def delete_storage_unit(item_id, unit_id):
    db = get_db()
    st = db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone()
    unit = db.execute("SELECT * FROM storage_units WHERE id = ? AND storage_item_id = ?", (unit_id, item_id)).fetchone()
    if not st or not unit:
        return jsonify({"error": "Accessory unit not found"}), 404
    u = dict(unit)
    if u.get("status") != "Available":
        return jsonify({"error": "Return this unit before deleting it"}), 400
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("DELETE FROM storage_units WHERE id = ?", (unit_id,))
    new_qty = max(0, _fmt_int(st["quantity"], 1) - 1)
    db.execute("UPDATE storage_items SET quantity = ?, updated_at = ? WHERE id = ?", (new_qty, now_iso, item_id))
    log_history(db, session["staff_name"], "Accessories", st["storage_id"], "UnitDelete", f"Deleted unit {u.get('asset_id') or unit_id} from {st['storage_id']}", u, None)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/storage/<int:item_id>/units/<int:unit_id>/return", methods=["POST"])
@require_perm("storage", "write")
def return_storage_unit(item_id, unit_id):
    db = get_db()
    st = db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone()
    unit = db.execute("SELECT * FROM storage_units WHERE id = ? AND storage_item_id = ?", (unit_id, item_id)).fetchone()
    if not st or not unit:
        return jsonify({"error": "Accessory unit not found"}), 404
    u = dict(unit)
    if u.get("status") == "Available":
        return jsonify({"error": "Unit is already Available"}), 400
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    prev_emp = u.get("assigned_to") or ""
    db.execute("UPDATE storage_units SET status = 'Available', assigned_to = '' WHERE id = ?", (unit_id,))
    db.execute(
        "UPDATE storage_items SET issued_allocated = MAX(0, COALESCE(issued_allocated, 0) - 1), last_checked = ?, checked_by = ?, updated_at = ? WHERE id = ?",
        (today_str, session["staff_name"], now_iso, item_id),
    )
    sn = (u.get("serial_number") or "").strip()
    uaid = (u.get("asset_id") or "").strip()
    if sn:
        arow = db.execute("SELECT id FROM assets WHERE source_storage_id = ? AND serial_number = ? ORDER BY id DESC LIMIT 1", (item_id, sn)).fetchone()
    elif uaid:
        arow = db.execute("SELECT id FROM assets WHERE source_storage_id = ? AND asset_id = ? ORDER BY id DESC LIMIT 1", (item_id, uaid)).fetchone()
    else:
        arow = None
    if not arow:
        arow = db.execute("SELECT id FROM assets WHERE source_storage_id = ? AND assigned_to = ? ORDER BY id DESC LIMIT 1", (item_id, prev_emp)).fetchone()
    if arow:
        db.execute("DELETE FROM assets WHERE id = ?", (arow["id"],))
    log_history(db, session["staff_name"], "Accessories", st["storage_id"], "UnitReturn", f"Returned unit {uaid or unit_id} from {prev_emp or 'User'}", u, None)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/storage/<int:item_id>/units/<int:unit_id>/scrap", methods=["POST"])
@require_perm("storage", "write")
def scrap_storage_unit(item_id, unit_id):
    data = request.get_json(force=True)
    db = get_db()
    st = db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone()
    unit = db.execute("SELECT * FROM storage_units WHERE id = ? AND storage_item_id = ?", (unit_id, item_id)).fetchone()
    if not st or not unit:
        return jsonify({"error": "Accessory unit not found"}), 404
    s, u = dict(st), dict(unit)
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    db.execute("DELETE FROM storage_units WHERE id = ?", (unit_id,))
    new_qty = max(0, (s.get("quantity") or 0) - 1)
    if new_qty == 0:
        db.execute("DELETE FROM storage_items WHERE id = ?", (item_id,))
    else:
        db.execute("UPDATE storage_items SET quantity = ?, updated_at = ? WHERE id = ?", (new_qty, now_iso, item_id))
    scrap_aid = s.get("asset_id") or f"SCR-{s['storage_id']}-U{unit_id}"
    db.execute(
        """
        INSERT INTO assets (
            asset_id, category, item_description, make_model, serial_number, quantity, condition, status, site, location, storage_id,
            scrap_date, scrap_reason, approved_by, disposal_method, disposal_status, remarks, created_by, updated_at
        ) VALUES (?, ?, ?, ?, ?, 1, 'Scrap', 'Scrap', ?, ?, ?, ?, ?, ?, ?, 'Approved', ?, ?, ?)
        """,
        (
            scrap_aid, s.get("category", ""), s.get("item_description", ""), u.get("make_model") or s.get("make_model", ""),
            u.get("serial_number") or "", s.get("site") or "Bidadi - Plant", s.get("location", ""), s.get("storage_id", ""),
            today_str, data.get("scrap_reason", "Beyond repair"), session["staff_name"],
            data.get("disposal_method", "Recycle"), data.get("remarks", f"Scrapped unit from {s['storage_id']}"),
            s.get("created_by", "admin"), now_iso,
        ),
    )
    log_history(db, session["staff_name"], "Accessories", s["storage_id"], "MoveToScrap", f"Moved unit (SN: {u.get('serial_number') or 'N/A'}) from {s['storage_id']} to Scrap", u, data)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/storage", methods=["GET"])
@require_perm("storage", "read")
def list_storage():
    db = get_db()
    return jsonify([_row_to_storage(r) for r in db.execute("SELECT * FROM storage_items ORDER BY id DESC").fetchall()])


@app.route("/api/storage", methods=["POST"])
@require_perm("storage", "write")
def create_storage():
    data = request.get_json(force=True)
    data["checked_by"] = session["staff_name"]
    db = get_db()
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(db, "Storage", data.get("storage_id") or "NEW", "Create", f"Add storage item {data.get('item_description')}", data)
    nid = _apply_create_storage(db, data, session["username"])
    log_history(db, session["staff_name"], "Storage", data.get("storage_id"), "Create", f"Added storage item {data.get('item_description')}", None, data)
    db.commit()
    return jsonify({"ok": True, "id": nid})


@app.route("/api/storage/<int:item_id>", methods=["PUT"])
@require_perm("storage", "write")
def update_storage(item_id):
    data = request.get_json(force=True)
    db = get_db()
    old = db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Not found"}), 404
    old_d = dict(old)
    if not can_edit_record(old_d.get("created_by")):
        return jsonify({"error": "Ownership restriction: you can only edit records you created. Only Admin can edit all records."}), 403
    data["checked_by"] = session["staff_name"]
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(db, "Storage", item_id, "Update", f"Update storage {old_d['storage_id']} ({old_d['item_description']})", data, old_d)
    _apply_update_storage(db, item_id, data)
    log_history(db, session["staff_name"], "Storage", old_d["storage_id"], "Update", f"Updated storage {old_d['storage_id']}", old_d, data)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/storage/<int:item_id>", methods=["DELETE"])
@require_perm("storage", "delete")
def delete_storage(item_id):
    db = get_db()
    old = db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Not found"}), 404
    old_d = dict(old)
    if not can_edit_record(old_d.get("created_by")):
        return jsonify({"error": "Ownership restriction: only the creator or Admin can delete this record."}), 403
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(db, "Storage", item_id, "Delete", f"Delete storage item {old_d['item_description']}", {}, old_d)
    db.execute("DELETE FROM storage_items WHERE id = ?", (item_id,))
    log_history(db, session["staff_name"], "Storage", old_d["storage_id"], "Delete", f"Deleted storage item {old_d['item_description']}", old_d, None)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/storage/<int:item_id>/move-to-scrap", methods=["POST"])
@require_perm("storage", "write")
def move_storage_to_scrap(item_id):
    data = request.get_json(force=True)
    db = get_db()
    old = db.execute("SELECT * FROM storage_items WHERE id = ?", (item_id,)).fetchone()
    if not old:
        return jsonify({"error": "Storage item not found"}), 404
    old_d = dict(old)
    if (old_d.get("condition") or "").lower() not in ("faulty", "damaged", "poor"):
        return jsonify({"error": "Only Faulty / Damaged storage items can be moved to Scrap"}), 400
    qty = _fmt_int(data.get("quantity"), old_d["quantity"])
    if qty < 1 or qty > (old_d["quantity"] or 0):
        return jsonify({"error": f"Scrap quantity must be between 1 and {old_d['quantity']}"}), 400
    return queue_approval(
        db, "Storage", item_id, "MoveToScrap",
        f"Move {qty}x {old_d['item_description']} ({old_d['storage_id']}) to Scrap — {data.get('scrap_reason', 'Beyond repair')}",
        {**data, "quantity": qty}, old_d,
    )


# ── Asset Movement & Document Uploads ────────────────────────────────────────
@app.route("/api/movements", methods=["GET"])
@require_perm("movement", "read")
def list_movements():
    db = get_db()
    return jsonify([dict(r) for r in db.execute("SELECT * FROM asset_movements ORDER BY id DESC").fetchall()])


@app.route("/api/movements", methods=["POST"])
@require_perm("movement", "write")
def create_movement():
    source_type = (request.form.get("source_type") or "asset").strip().lower()
    asset_db_id = request.form.get("asset_db_id")
    storage_db_id = request.form.get("storage_db_id")
    qty = _fmt_int(request.form.get("quantity"), 1)
    to_location = (request.form.get("to_location") or "").strip()
    to_storage_id = (request.form.get("to_storage_id") or "").strip()
    dc_number = (request.form.get("dc_number") or "").strip()
    reason = (request.form.get("reason") or "").strip()
    movement_type = (request.form.get("movement_type") or "Non-Returnable").strip()
    movement_date = (request.form.get("movement_date") or datetime.date.today().strftime("%Y-%m-%d")).strip()
    items_raw = request.form.get("items_json")

    if not to_location:
        return jsonify({"error": "Destination (To Location) is required"}), 400

    db = get_db()
    try:
        doc_file = _save_upload(request.files.get("doc_file") or request.files.get("dc_file"))
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    pending = not is_admin() and not has_perm("approvals", "approve")
    mov_status = "Pending" if pending else "Completed"

    items_list = json.loads(items_raw) if items_raw else []
    if items_list:
        first = items_list[0]
        ref_id = f"DC-BATCH ({len(items_list)} items)" if len(items_list) > 1 else (first.get("asset_id") or "ITEM")
        desc = ", ".join(f"{it.get('quantity', 1)}x {it.get('item_description')}" for it in items_list[:3])
        if len(items_list) > 3:
            desc += f" (+{len(items_list) - 3} more)"
        from_loc = first.get("from_location") or ""
        from_sid = first.get("storage_id") or ""
        a_id_val = first.get("id") if first.get("source_type") == "asset" else None
        s_id_val = first.get("id") if first.get("source_type") == "storage" else None
        qty = sum(_fmt_int(it.get("quantity"), 1) for it in items_list)
        source_type = "batch"
    elif source_type == "storage":
        if not storage_db_id:
            return jsonify({"error": "Please select a Storage item"}), 400
        st = db.execute("SELECT * FROM storage_items WHERE id = ?", (int(storage_db_id),)).fetchone()
        if not st:
            return jsonify({"error": "Storage item not found"}), 404
        s = dict(st)
        avail = max(0, (s["quantity"] or 0) - (s["issued_allocated"] or 0))
        if qty < 1 or qty > avail:
            return jsonify({"error": f"Quantity must be between 1 and {avail} available"}), 400
        ref_id = s["storage_id"]
        desc = f"{qty}x {s['item_description'] or s['category']}"
        from_loc = s["location"] or ""
        from_sid = s["storage_id"]
        a_id_val = None
        s_id_val = s["id"]
        items_list = [{"source_type": "storage", "id": s["id"], "asset_id": s["storage_id"], "item_description": s["item_description"] or s["category"], "category": s["category"], "serial_number": "", "quantity": qty, "cost": s.get("cost", ""), "from_location": from_loc}]
    else:
        if not asset_db_id:
            return jsonify({"error": "Please select an Asset"}), 400
        asset = db.execute("SELECT * FROM assets WHERE id = ?", (int(asset_db_id),)).fetchone()
        if not asset:
            return jsonify({"error": "Asset not found"}), 404
        a = dict(asset)
        ref_id = a["asset_id"]
        desc = a["item_description"] or ""
        from_loc = a["location"] or ""
        from_sid = a["storage_id"] or ""
        a_id_val = a["id"]
        s_id_val = None
        qty = a.get("quantity") or 1
        items_list = [{"source_type": "asset", "id": a["id"], "asset_id": a["asset_id"], "item_description": f"{a.get('make_model') or ''} {a.get('item_description') or ''}".strip(), "category": a["category"], "serial_number": a["serial_number"] or "", "quantity": qty, "cost": a.get("cost", ""), "from_location": from_loc}]

    serial_joined = ", ".join(str(it.get("serial_number")).strip() for it in items_list if (it.get("serial_number") or "").strip())
    cur = db.execute(
        """
        INSERT INTO asset_movements (
            source_type, asset_db_id, storage_db_id, asset_id, item_description, serial_number, quantity,
            from_location, to_location, from_storage_id, to_storage_id, dc_number, reason,
            dc_file, email_file, moved_by, movement_date, movement_type, items_json, status, created_by, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            source_type, a_id_val, s_id_val, ref_id, desc, serial_joined, qty,
            from_loc, to_location, from_sid, to_storage_id, dc_number, reason,
            doc_file, session["staff_name"], movement_date, movement_type, json.dumps(items_list), mov_status, session["username"], now_iso,
        ),
    )
    mov_id = cur.lastrowid

    if pending:
        return queue_approval(
            db, "Asset Movement", mov_id, "AssetMove",
            f"Move {ref_id} ({desc}) from {from_loc or '—'} to {to_location} ({movement_type})",
            {"source_type": source_type, "quantity": qty, "to_location": to_location, "movement_type": movement_type, "items": items_list, "doc_file": doc_file},
            {"location": from_loc, "storage_id": from_sid},
        )

    _apply_asset_movement(db, mov_id)
    log_history(
        db, session["staff_name"], "Asset Movement", ref_id, "AssetMove",
        f"Moved {ref_id} ({desc}) from {from_loc or '—'} to {to_location} (DC: {dc_number or '—'})",
        {"location": from_loc, "storage_id": from_sid},
        {"location": to_location, "movement_type": movement_type, "items": items_list, "doc_file": doc_file},
    )
    db.commit()
    return jsonify({"ok": True, "id": mov_id})


@app.route("/api/movements/<int:mov_id>/review", methods=["POST"])
@require_perm("approvals", "approve")
def review_movement(mov_id):
    data = request.get_json(force=True)
    decision = data.get("decision")
    if decision not in ("Approved", "Rejected"):
        return jsonify({"error": "Invalid decision"}), 400
    db = get_db()
    mov = db.execute("SELECT * FROM asset_movements WHERE id = ?", (mov_id,)).fetchone()
    if not mov:
        return jsonify({"error": "Movement not found"}), 404
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if decision == "Approved":
        _apply_asset_movement(db, mov_id)
    else:
        db.execute("UPDATE asset_movements SET status = 'Rejected' WHERE id = ?", (mov_id,))
    db.execute(
        "UPDATE pending_approvals SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ? WHERE section = 'Asset Movement' AND record_id = ? AND status = 'Pending'",
        (decision, session["staff_name"], now_iso, data.get("note", ""), str(mov_id)),
    )
    log_history(db, session["staff_name"], "Asset Movement", mov["asset_id"], decision, f"{decision} movement #{mov_id} ({mov['asset_id']})")
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/uploads/<path:filename>", methods=["GET"])
@require_login
def get_uploaded_file(filename):
    safe = secure_filename(filename)
    full_path = os.path.join(UPLOAD_DIR, safe)
    if not os.path.exists(full_path):
        return jsonify({"error": "File not found"}), 404
    return send_file(full_path)


# ── Shift Handover ───────────────────────────────────────────────────────────
def _apply_create_handover(db, data, owner):
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    unverified_cnt = db.execute(
        "SELECT COUNT(*) FROM assets WHERE status != 'Scrap' AND (substr(COALESCE(last_verified, ''), 1, 10) != ? OR COALESCE(audit_pending, 0) = 1)",
        (today_str,),
    ).fetchone()[0]
    audit_status = "Pending Audit" if unverified_cnt > 0 else "Audited"
    if unverified_cnt > 0:
        db.execute("UPDATE assets SET audit_pending = 1 WHERE status != 'Scrap'")
        log_history(db, session.get("staff_name", owner), "Audit", "HANDOVER_TRIGGER", "AuditPending", f"Shift handover logged without completing Audit — {unverified_cnt} active IT assets marked Pending")

    fields = [
        "handover_date", "outgoing_shift", "outgoing_person", "incoming_shift", "incoming_person",
        "it_store_checked", "pedestals_checked", "inventory_updated", "open_tickets_reviewed",
        "missing_items", "damaged_items", "pending_actions", "key_notes",
    ]
    vals = [data.get(f, "") for f in fields]
    cur = db.execute(
        f"INSERT INTO shift_handovers ({', '.join(fields)}, audit_status, created_by, created_at) VALUES ({', '.join(['?']*len(fields))}, ?, ?, ?)",
        vals + [audit_status, owner, now_iso],
    )
    return cur.lastrowid


@app.route("/api/handovers", methods=["GET"])
@require_perm("handover", "read")
def list_handovers():
    db = get_db()
    rows = [dict(r) for r in db.execute("SELECT * FROM shift_handovers ORDER BY handover_date DESC, id DESC").fetchall()]
    for r in rows:
        done = sum(1 for k in ("it_store_checked", "pedestals_checked", "inventory_updated", "open_tickets_reviewed") if "Done" in (r.get(k) or ""))
        r["completion"] = f"{done}/4"
        r["completion_pct"] = round((done / 4) * 100)
    return jsonify(rows)


@app.route("/api/handovers", methods=["POST"])
@require_perm("handover", "write")
def create_handover():
    data = request.get_json(force=True)
    data["outgoing_person"] = session["staff_name"]
    db = get_db()
    if not is_admin() and not has_perm("approvals", "approve"):
        return queue_approval(db, "Shift Handover", data.get("handover_date"), "Create", f"Log handover {data.get('outgoing_shift')} to {data.get('incoming_shift')}", data)
    nid = _apply_create_handover(db, data, session["username"])
    log_history(db, session["staff_name"], "Shift Handover", data.get("handover_date"), "Create", f"Logged {data.get('outgoing_shift')} to {data.get('incoming_shift')} handover", None, data)
    db.commit()
    return jsonify({"ok": True, "id": nid})


@app.route("/api/handovers/<int:hid>", methods=["PUT"])
@require_perm("handover", "write")
def update_handover(hid):
    if not is_admin():
        return jsonify({"error": "Only Admin can edit Shift Handover entries"}), 403
    data = request.get_json(force=True)
    db = get_db()
    old = db.execute("SELECT * FROM shift_handovers WHERE id = ?", (hid,)).fetchone()
    if not old:
        return jsonify({"error": "Handover not found"}), 404
    old_d = dict(old)
    fields = [
        "handover_date", "outgoing_shift", "outgoing_person", "incoming_shift", "incoming_person",
        "it_store_checked", "pedestals_checked", "inventory_updated", "open_tickets_reviewed",
        "missing_items", "damaged_items", "pending_actions", "key_notes",
    ]
    vals = [data.get(f, old_d.get(f)) for f in fields]
    db.execute(f"UPDATE shift_handovers SET {', '.join(f'{f} = ?' for f in fields)} WHERE id = ?", vals + [hid])
    log_history(db, session["staff_name"], "Shift Handover", hid, "Update", f"Admin updated handover #{hid} ({old_d['handover_date']})", old_d, data)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/handovers/<int:hid>", methods=["DELETE"])
@require_perm("handover", "delete")
def delete_handover(hid):
    if not is_admin():
        return jsonify({"error": "Only Admin can delete Shift Handover entries"}), 403
    db = get_db()
    old = db.execute("SELECT * FROM shift_handovers WHERE id = ?", (hid,)).fetchone()
    if not old:
        return jsonify({"error": "Handover not found"}), 404
    old_d = dict(old)
    db.execute("DELETE FROM shift_handovers WHERE id = ?", (hid,))
    log_history(db, session["staff_name"], "Shift Handover", hid, "Delete", f"Admin deleted handover #{hid} ({old_d['handover_date']})", old_d, None)
    db.commit()
    return jsonify({"ok": True})


# ── History, Lists & Export ──────────────────────────────────────────────────
@app.route("/api/settings/asset-id-config", methods=["GET", "POST"])
@require_login
def asset_id_config_endpoint():
    db = get_db()
    row = db.execute("SELECT value FROM app_settings WHERE key = 'asset_id_config'").fetchone()
    cfg_data = json.loads(row["value"]) if row and row["value"] else {}
    if request.method == "GET":
        return jsonify(cfg_data)
    if not is_admin() and not has_perm("settings", "write"):
        return jsonify({"error": "Permission denied"}), 403
    data = request.get_json(force=True)
    new_cfg = {
        "prefix": (data.get("prefix") or "AST").strip().upper()[:12],
        "accessory_prefix": (data.get("accessory_prefix") or "ACC").strip().upper()[:12],
        "include_site": bool(data.get("include_site", True)),
        "include_category": bool(data.get("include_category", True)),
        "separator": (data.get("separator") or "-")[:2],
        "digits": max(2, min(6, _fmt_int(data.get("digits"), 3))),
        "site_codes": {str(k).strip(): str(v).strip().upper()[:8] for k, v in (data.get("site_codes") or {}).items() if str(k).strip()},
        "category_codes": {str(k).strip(): str(v).strip().upper()[:8] for k, v in (data.get("category_codes") or {}).items() if str(k).strip()},
    }
    db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('asset_id_config', ?)", (json.dumps(new_cfg),))
    log_history(db, session["staff_name"], "Settings", "AssetID", "Update", "Updated Asset ID generation rules", cfg_data, new_cfg)
    db.commit()
    return jsonify({"ok": True, "config": new_cfg})


@app.route("/api/settings/site-mappings", methods=["GET", "POST"])
@require_login
def site_mappings_endpoint():
    db = get_db()
    row = db.execute("SELECT value FROM app_settings WHERE key = 'site_mappings'").fetchone()
    mappings = json.loads(row["value"]) if row and row["value"] else {}
    if request.method == "GET":
        return jsonify(mappings)
    if not is_admin() and not has_perm("settings", "write"):
        return jsonify({"error": "Permission denied"}), 403
    data = request.get_json(force=True)
    cleaned = {}
    for site_name, obj in (data or {}).items():
        sname = str(site_name).strip()
        if not sname:
            continue
        locs = [str(x).strip() for x in (obj.get("locations") or []) if str(x).strip()]
        locks = [str(x).strip() for x in (obj.get("lockers") or []) if str(x).strip()]
        cleaned[sname] = {"locations": list(dict.fromkeys(locs)), "lockers": list(dict.fromkeys(locks))}
        db.execute("INSERT OR IGNORE INTO dropdown_lists (list_name, value) VALUES ('Site', ?)", (sname,))
        for l in cleaned[sname]["locations"]:
            db.execute("INSERT OR IGNORE INTO dropdown_lists (list_name, value) VALUES ('Location', ?)", (l,))
        for lk in cleaned[sname]["lockers"]:
            db.execute("INSERT OR IGNORE INTO dropdown_lists (list_name, value) VALUES ('Storage ID', ?)", (lk,))
    db.execute("INSERT OR REPLACE INTO app_settings (key, value) VALUES ('site_mappings', ?)", (json.dumps(cleaned),))
    log_history(db, session["staff_name"], "Settings", "SiteMappings", "Update", "Updated Site -> Location & Locker mappings", mappings, cleaned)
    db.commit()
    return jsonify({"ok": True, "mappings": cleaned})


@app.route("/api/lists", methods=["GET"])
@require_login
def get_lists():
    db = get_db()
    rows = db.execute("SELECT id, list_name, value FROM dropdown_lists ORDER BY list_name, id").fetchall()
    grouped = {}
    for r in rows:
        grouped.setdefault(r["list_name"], []).append({"id": r["id"], "value": r["value"]})
    return jsonify(grouped)


@app.route("/api/lists", methods=["POST"])
@require_perm("settings", "write")
def add_list_item():
    data = request.get_json(force=True)
    lname = (data.get("list_name") or "").strip()
    val = (data.get("value") or "").strip()
    if not lname or not val:
        return jsonify({"error": "List name and value required"}), 400
    db = get_db()
    db.execute("INSERT OR IGNORE INTO dropdown_lists (list_name, value) VALUES (?, ?)", (lname, val))
    log_history(db, session["staff_name"], "Lists", lname, "Create", f"Added '{val}' to {lname}")
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/lists/<int:item_id>", methods=["DELETE"])
@require_perm("settings", "delete")
def delete_list_item(item_id):
    db = get_db()
    row = db.execute("SELECT * FROM dropdown_lists WHERE id = ?", (item_id,)).fetchone()
    if not row:
        return jsonify({"error": "Not found"}), 404
    db.execute("DELETE FROM dropdown_lists WHERE id = ?", (item_id,))
    log_history(db, session["staff_name"], "Lists", row["list_name"], "Delete", f"Removed '{row['value']}' from {row['list_name']}")
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/history", methods=["GET"])
@require_perm("history", "read")
def get_history():
    db = get_db()
    section = (request.args.get("section") or "").strip()
    action = (request.args.get("action") or "").strip()
    q = (request.args.get("q") or "").strip()

    where, params = [], []
    if section:
        where.append("section = ?")
        params.append(section)
    if action:
        where.append("action = ?")
        params.append(action)
    if q:
        where.append("(summary LIKE ? OR record_id LIKE ? OR staff_name LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%", f"%{q}%"])

    limit = max(1, min(500, _fmt_int(request.args.get("limit"), 10)))
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    logs = [dict(r) for r in db.execute(f"SELECT * FROM history_logs {clause} ORDER BY id DESC LIMIT ?", params + [limit]).fetchall()]
    sessions = [dict(r) for r in db.execute("SELECT * FROM user_sessions ORDER BY login_time DESC LIMIT 150").fetchall()]
    return jsonify({"logs": logs, "sessions": sessions})


@app.route("/api/history/export", methods=["GET"])
@require_perm("history", "read")
def export_history_excel():
    db = get_db()
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Audit Logs"
    ws1.append(["ID", "Timestamp", "Staff Name", "Section", "Record ID", "Action", "Summary", "Session ID"])
    for l in db.execute("SELECT id, timestamp, staff_name, section, record_id, action, summary, session_id FROM history_logs ORDER BY id DESC").fetchall():
        ws1.append(list(l))
    ws2 = wb.create_sheet("User Sessions")
    ws2.append(["Session ID", "Staff Name", "Role", "Login Time", "Last Seen", "Logout Time", "Duration (s)", "Actions", "IP", "Device"])
    for s in db.execute("SELECT id, staff_name, role, login_time, last_seen, logout_time, duration_seconds, actions_count, ip_address, device_info FROM user_sessions ORDER BY login_time DESC").fetchall():
        ws2.append(list(s))
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"Audit_History_{datetime.date.today()}.xlsx")


@app.route("/api/export/excel", methods=["GET"])
@require_login
def export_excel():
    db = get_db()
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "IT Assets"
    ws1.append(["Asset ID", "Category", "Item Description", "Make", "Model", "Serial Number", "Quantity", "Condition", "Status", "Site", "Location", "Storage ID", "Assigned To", "Ticket Ref", "Purchase Date", "Last Verified", "Verified By", "Verification", "Listed In", "Remarks"])
    for a in db.execute("SELECT * FROM assets ORDER BY id").fetchall():
        ar = _row_to_asset(a)
        ws1.append([ar["asset_id"], ar["category"], ar["item_description"], ar["make"], ar["model"], ar["serial_number"], ar["quantity"], ar["condition"], ar["status"], ar.get("site", ""), ar["location"], ar["storage_id"], ar["assigned_to"], ar["ticket_ref"], ar["purchase_date"], ar["last_verified"], ar["verified_by"], ar["verification"], ar["listed_in"], ar["remarks"]])

    ws2 = wb.create_sheet("Storage")
    ws2.append(["Storage ID", "Location", "Asset ID", "Category", "Item Description", "Quantity", "Issued", "Available", "Minimum", "Status", "Condition", "Last Checked", "Checked By"])
    for s in db.execute("SELECT * FROM storage_items ORDER BY id").fetchall():
        avail = max(0, (s["quantity"] or 0) - (s["issued_allocated"] or 0))
        ws2.append([s["storage_id"], s["location"], s["asset_id"], s["category"], s["item_description"], s["quantity"], s["issued_allocated"], avail, s["minimum_stock"], "LOW" if avail < (s["minimum_stock"] or 0) else "OK", s["condition"], s["last_checked"], s["checked_by"]])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"IT_Inventory_Export_{datetime.date.today()}.xlsx")


@app.route("/api/scrap/<int:item_id>/dispose", methods=["POST"])
@require_perm("scrap", "write")
def dispose_scrap_asset(item_id):
    db = get_db()
    row = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not row:
        return jsonify({"error": "Scrap asset not found"}), 404
    old_d = dict(row)
    if old_d.get("status") != "Scrap":
        return jsonify({"error": "Only scrapped assets can be disposed"}), 400
    data = request.get_json(force=True) or {}
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    method = (data.get("disposal_method") or old_d.get("disposal_method") or "E-Waste Recycled").strip()
    status_val = (data.get("disposal_status") or ("Disposed - Sold" if method == "Sold" else "Disposed - E-Waste Certified")).strip()
    disposal_date = (data.get("disposal_date") or today_str).strip()
    buyer = (data.get("disposal_buyer") or "").strip()
    sale_value = (data.get("disposal_sale_value") or "").strip()
    invoice_ref = (data.get("disposal_invoice_ref") or "").strip()
    cert_no = (data.get("ewaste_cert_no") or "").strip()
    recycler_auth = (data.get("ewaste_recycler_auth") or "").strip()
    ewaste_norm = (data.get("ewaste_norm") or "E-Waste (Management) Rules, 2022 (CPCB Form-6)").strip()
    weight_kg = (data.get("ewaste_weight_kg") or "").strip()
    remarks = (data.get("remarks") if data.get("remarks") is not None else old_d.get("remarks") or "").strip()

    db.execute(
        """
        UPDATE assets SET
            disposal_method = ?, disposal_status = ?, disposal_date = ?,
            disposal_buyer = ?, disposal_sale_value = ?, disposal_invoice_ref = ?,
            ewaste_cert_no = ?, ewaste_recycler_auth = ?, ewaste_norm = ?,
            ewaste_weight_kg = ?, remarks = ?, updated_at = ?
        WHERE id = ?
        """,
        (method, status_val, disposal_date, buyer, sale_value, invoice_ref, cert_no, recycler_auth, ewaste_norm, weight_kg, remarks, now_iso, item_id),
    )
    log_history(
        db,
        session["staff_name"],
        "Scrap Register",
        old_d["asset_id"],
        "DisposeAsset",
        f"Updated disposal for {old_d['asset_id']}: {method} ({status_val})" + (f" | Buyer/Recycler: {buyer}" if buyer else ""),
        old_d,
        data,
    )
    db.commit()
    return jsonify({"ok": True, "id": item_id, "disposal_status": status_val})


@app.route("/api/scrap/<int:item_id>/ewaste-cert", methods=["POST"])
@require_perm("scrap", "write")
def upload_ewaste_cert(item_id):
    db = get_db()
    row = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not row:
        return jsonify({"error": "Scrap asset not found"}), 404
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify({"error": "Certificate file is required"}), 400
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in {".pdf", ".png", ".jpg", ".jpeg", ".webp"}:
        return jsonify({"error": "Allowed formats: PDF, PNG, JPG, WEBP"}), 400
    safe_name = f"ewaste_{item_id}_{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}_{secure_filename(f.filename)}"
    f.save(os.path.join(EWASTE_CERT_DIR, safe_name))
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.execute("UPDATE assets SET ewaste_cert_file = ?, updated_at = ? WHERE id = ?", (safe_name, now_iso, item_id))
    log_history(db, session["staff_name"], "Scrap Register", row["asset_id"], "UploadEWasteCert", f"Uploaded E-Waste/Disposal certificate {safe_name}")
    db.commit()
    return jsonify({"ok": True, "filename": safe_name})


@app.route("/api/scrap/<int:item_id>/ewaste-cert/download", methods=["GET"])
@require_perm("scrap", "read")
def download_ewaste_cert(item_id):
    db = get_db()
    row = db.execute("SELECT ewaste_cert_file FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not row or not row["ewaste_cert_file"]:
        return jsonify({"error": "No uploaded certificate found"}), 404
    path = os.path.join(EWASTE_CERT_DIR, os.path.basename(row["ewaste_cert_file"]))
    if not os.path.exists(path):
        return jsonify({"error": "Certificate file missing on disk"}), 404
    return send_file(path, as_attachment=False)


@app.route("/scrap-ewaste-certificate/<int:item_id>", methods=["GET"])
@require_perm("scrap", "read")
def render_scrap_ewaste_certificate(item_id):
    db = get_db()
    row = db.execute("SELECT * FROM assets WHERE id = ?", (item_id,)).fetchone()
    if not row:
        return "Scrap asset not found", 404
    a = dict(row)
    brand = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM app_settings").fetchall()}
    bname = html.escape(brand.get("brand_name") or "IT Inventory Portal")
    bcolor = html.escape(brand.get("brand_color") or "#0F172A")
    cert_no = html.escape(a.get("ewaste_cert_no") or f"EW-{a.get('asset_id') or item_id}-{datetime.date.today().strftime('%Y%m%d')}")
    norm = html.escape(a.get("ewaste_norm") or "E-Waste (Management) Rules, 2022 (CPCB / SPCB Form-6 Manifest)")
    buyer = html.escape(a.get("disposal_buyer") or "Authorized E-Waste Recycler / Buyer")
    auth_no = html.escape(a.get("ewaste_recycler_auth") or "Pending CPCB/SPCB Authorization Ref")
    disp_date = html.escape(a.get("disposal_date") or a.get("scrap_date") or datetime.date.today().strftime("%Y-%m-%d"))
    method = html.escape(a.get("disposal_method") or "E-Waste Recycled")
    status_val = html.escape(a.get("disposal_status") or "Disposed - E-Waste Certified")
    inv_ref = html.escape(a.get("disposal_invoice_ref") or "—")
    sale_val = html.escape(a.get("disposal_sale_value") or "—")
    weight_kg = html.escape(a.get("ewaste_weight_kg") or "—")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>E-Waste Disposal Certificate — {cert_no}</title>
<style>
  body {{ font-family: 'Segoe UI', Arial, sans-serif; margin: 0; padding: 28px; color: #0F172A; background: #F1F5F9; }}
  .sheet {{ max-width: 860px; margin: 0 auto; background: #fff; border: 2px solid #0F172A; padding: 30px 36px; border-radius: 6px; }}
  .hdr {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 3px solid {bcolor}; padding-bottom: 14px; margin-bottom: 18px; }}
  .hdr h1 {{ margin: 0; font-size: 20px; color: {bcolor}; text-transform: uppercase; letter-spacing: .5px; }}
  .sub {{ font-size: 12px; color: #475569; margin-top: 4px; }}
  .badge {{ display: inline-block; padding: 4px 10px; border-radius: 4px; font-size: 11px; font-weight: 700; background: #ECFDF5; color: #047857; border: 1px solid #A7F3D0; }}
  table {{ width: 100%; border-collapse: collapse; margin: 14px 0; font-size: 13px; }}
  th, td {{ border: 1px solid #CBD5E1; padding: 8px 10px; text-align: left; }}
  th {{ background: #F8FAFC; width: 28%; color: #334155; }}
  .decl {{ background: #F8FAFC; border: 1px solid #CBD5E1; border-left: 4px solid #047857; padding: 12px 14px; font-size: 12.5px; line-height: 1.55; margin: 16px 0; }}
  .signs {{ display: grid; grid-template-columns: 1fr 1fr; gap: 36px; margin-top: 38px; }}
  .sig-box {{ border-top: 1px solid #475569; padding-top: 8px; font-size: 12px; color: #334155; }}
  .no-print {{ text-align: right; max-width: 860px; margin: 0 auto 12px; }}
  .btn {{ padding: 8px 16px; border: none; border-radius: 6px; background: {bcolor}; color: #fff; cursor: pointer; font-weight: 600; }}
  @media print {{ body {{ background: #fff; padding: 0; }} .no-print {{ display: none; }} .sheet {{ border: 1px solid #000; }} }}
</style></head><body>
<div class="no-print"><button class="btn" onclick="window.print()">Print / Save PDF</button></div>
<div class="sheet">
  <div class="hdr">
    <div>
      <h1>Certificate of E-Waste Disposal &amp; Recycling</h1>
      <div class="sub"><strong>{bname}</strong> &bull; Issued under <strong>{norm}</strong></div>
    </div>
    <div style="text-align:right;">
      <div class="badge">GOVT. NORMS COMPLIANT</div>
      <div class="sub" style="margin-top:6px;"><strong>Cert No:</strong> {cert_no}<br><strong>Date:</strong> {disp_date}</div>
    </div>
  </div>
  <table>
    <tr><th>Asset / Scrap ID</th><td><strong>{html.escape(a.get('asset_id') or '')}</strong></td><th>Category</th><td>{html.escape(a.get('category') or '')}</td></tr>
    <tr><th>Item Description</th><td>{html.escape(a.get('item_description') or '')}</td><th>Make / Model</th><td>{html.escape(a.get('make_model') or '—')}</td></tr>
    <tr><th>Serial Number</th><td>{html.escape(a.get('serial_number') or '—')}</td><th>Quantity / Weight</th><td>{a.get('quantity') or 1} Unit(s) &bull; {weight_kg} kg</td></tr>
    <tr><th>Scrap Date &amp; Reason</th><td>{html.escape(a.get('scrap_date') or '—')} ({html.escape(a.get('scrap_reason') or '—')})</td><th>Scrap Approved By</th><td>{html.escape(a.get('approved_by') or '—')}</td></tr>
  </table>
  <table>
    <tr><th>Disposal Method</th><td><strong>{method}</strong></td><th>Disposal Status</th><td><strong>{status_val}</strong></td></tr>
    <tr><th>Buyer / Authorized Recycler</th><td><strong>{buyer}</strong></td><th>CPCB / SPCB Auth No.</th><td>{auth_no}</td></tr>
    <tr><th>Invoice / Form-6 Manifest Ref</th><td>{inv_ref}</td><th>Sale / Scrap Value</th><td>{sale_val}</td></tr>
    <tr><th>Applicable Govt. Norm</th><td colspan="3">{norm}</td></tr>
  </table>
  <div class="decl">
    <strong>Compliance Declaration (E-Waste Management Rules, 2022 / CPCB &amp; SPCB Guidelines):</strong><br>
    This is to certify that the above-mentioned end-of-life IT equipment / electronic waste has been decommissioned, cleared of organizational data, and handed over for environmentally sound dismantling/recycling or authorized disposal in accordance with the <strong>{norm}</strong>. Channelization records are maintained for statutory audit and Form-2 / Form-6 reporting.
  </div>
  <div class="signs">
    <div class="sig-box"><strong>Authorized Signatory (Generator / IT Dept)</strong><br>{bname}<br>Date: {disp_date}</div>
    <div class="sig-box"><strong>Authorized Signatory (Recycler / Buyer)</strong><br>{buyer}<br>Auth Ref: {auth_no}</div>
  </div>
</div></body></html>"""


@app.route("/api/health", methods=["GET"])
def health_check():
    db = get_db()
    db.execute("SELECT 1").fetchone()
    return jsonify({"status": "ok", "env": cfg.APP_ENV, "db": "connected"})


@app.errorhandler(404)
def handle_404(err):
    if request.path.startswith("/api/"):
        return jsonify({"error": "Endpoint not found"}), 404
    return "Not found", 404


@app.errorhandler(Exception)
def handle_unexpected_error(err):
    app.logger.exception("Unhandled error on %s: %s", request.path, err)
    if request.path.startswith("/api/"):
        return jsonify({"error": "Internal server error"}), 500
    return "An unexpected error occurred. Please try again.", 500


from itam.routes_enterprise import ent_bp
app.register_blueprint(ent_bp)

init_db()

if __name__ == "__main__":
    print(f"[{cfg.APP_ENV.upper()}] Starting IT Asset Management on http://{cfg.HOST}:{cfg.PORT} (debug={cfg.DEBUG})")
    app.run(host=cfg.HOST, port=cfg.PORT, debug=cfg.DEBUG, threaded=True)
