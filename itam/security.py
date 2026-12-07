"""Security primitives: separated loggers, vault encryption, upload sanitization, CSRF, rate limiting, RBAC."""
import base64
import datetime
import hashlib
import hmac
import io
import json
import logging
import os
import secrets
import threading
import time
import uuid
from functools import wraps

from cryptography.fernet import Fernet, InvalidToken
from flask import g, jsonify, request, session
from PIL import Image

from config import get_config

# ── Separated Logging Channels ──────────────────────────────────────────────
def _setup_logger(name, level=logging.INFO):
    lg = logging.getLogger(name)
    if not lg.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(asctime)s [%(name)s] %(levelname)s: %(message)s"))
        lg.addHandler(h)
    lg.setLevel(level)
    return lg


app_logger = _setup_logger("itam.app")
security_logger = _setup_logger("itam.security")
audit_logger = _setup_logger("itam.audit")


# ── Private Vault & At-Rest Signature Encryption ──────────────────────────────
class VaultStorage:
    """Private filesystem vault storing encrypted single-use signatures, immutable PDFs, and sanitized photos."""

    def __init__(self, root_dir, vault_key="", secret_fallback=""):
        self.root_dir = os.path.abspath(root_dir)
        self.docs_dir = os.path.join(self.root_dir, "documents")
        self.sigs_dir = os.path.join(self.root_dir, "signatures")
        self.photos_dir = os.path.join(self.root_dir, "photos")
        self.exports_dir = os.path.join(self.root_dir, "audit_exports")
        for d in (self.root_dir, self.docs_dir, self.sigs_dir, self.photos_dir, self.exports_dir):
            os.makedirs(d, exist_ok=True)
        self._fernet = self._build_fernet(vault_key, secret_fallback)

    @staticmethod
    def _build_fernet(vault_key, secret_fallback):
        raw = (vault_key or "").strip()
        if raw:
            try:
                return Fernet(raw.encode("utf-8"))
            except Exception:
                digest = hashlib.sha256(raw.encode("utf-8")).digest()
                return Fernet(base64.urlsafe_b64encode(digest))
        digest = hashlib.sha256(f"itam-vault::{secret_fallback}".encode("utf-8")).digest()
        return Fernet(base64.urlsafe_b64encode(digest))

    def save_encrypted_signature(self, alloc_uid, approval_uid, data_uri_or_b64):
        """Validate PNG/JPEG signature image, strip metadata, encrypt at rest, and return relative vault ref."""
        png_bytes = decode_and_validate_png(data_uri_or_b64)
        enc = self._fernet.encrypt(png_bytes)
        safe_name = f"{alloc_uid}_{approval_uid}_{uuid.uuid4().hex[:8]}.sig.enc"
        rel_path = os.path.join("signatures", safe_name)
        abs_path = os.path.join(self.root_dir, rel_path)
        with open(abs_path, "wb") as f:
            f.write(enc)
        try:
            os.chmod(abs_path, 0o600)
        except OSError:
            pass
        return rel_path

    def load_encrypted_signature(self, rel_path):
        """Decrypt transaction-bound signature PNG bytes from private vault."""
        if not rel_path:
            return None
        abs_path = self.resolve_safe(rel_path)
        if not abs_path or not os.path.exists(abs_path):
            return None
        with open(abs_path, "rb") as f:
            token = f.read()
        try:
            return self._fernet.decrypt(token)
        except InvalidToken:
            security_logger.error("Vault decryption failed for signature ref %s", rel_path)
            return None

    def write_immutable_pdf(self, doc_uid, version_label, pdf_bytes):
        """Write finalized PDF into YYYY/MM vault path and mark read-only (never overwrite existing final version)."""
        now = datetime.datetime.now(datetime.timezone.utc)
        sub = os.path.join("documents", now.strftime("%Y"), now.strftime("%m"))
        os.makedirs(os.path.join(self.root_dir, sub), exist_ok=True)
        fname = f"{doc_uid}_v{version_label}.pdf"
        rel_path = os.path.join(sub, fname)
        abs_path = os.path.join(self.root_dir, rel_path)
        if os.path.exists(abs_path):
            raise FileExistsError(f"Immutable PDF already exists at {rel_path}")
        with open(abs_path, "wb") as f:
            f.write(pdf_bytes)
        try:
            os.chmod(abs_path, 0o444)
        except OSError:
            pass
        return rel_path

    def save_sanitized_photo(self, alloc_uid, raw_bytes, max_bytes=8 * 1024 * 1024):
        """Validate image magic bytes, strip EXIF by re-encoding via Pillow, save with UUID filename."""
        if not raw_bytes or len(raw_bytes) > max_bytes:
            raise ValueError("Evidence photo exceeds maximum size (8 MB) or is empty")
        try:
            img = Image.open(io.BytesIO(raw_bytes))
            img.verify()
            img = Image.open(io.BytesIO(raw_bytes))
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            elif img.mode == "RGBA":
                bg = Image.new("RGB", img.size, (255, 255, 255))
                bg.paste(img, mask=img.split()[3])
                img = bg
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=88, optimize=True)
            clean_bytes = out.getvalue()
        except Exception as exc:
            raise ValueError(f"Invalid image upload: {exc}") from exc

        sub = os.path.join("photos", alloc_uid)
        os.makedirs(os.path.join(self.root_dir, sub), exist_ok=True)
        fname = f"{uuid.uuid4().hex}.jpg"
        rel_path = os.path.join(sub, fname)
        abs_path = os.path.join(self.root_dir, rel_path)
        with open(abs_path, "wb") as f:
            f.write(clean_bytes)
        return rel_path, hashlib.sha256(clean_bytes).hexdigest(), len(clean_bytes)

    def resolve_safe(self, rel_path):
        """Prevent path traversal outside vault root."""
        if not rel_path:
            return None
        cand = os.path.abspath(os.path.join(self.root_dir, rel_path))
        if not cand.startswith(self.root_dir + os.sep):
            return None
        return cand


def decode_and_validate_png(b64_str, max_bytes=2 * 1024 * 1024):
    """Decode base64 data URI, validate image content with Pillow, normalize to clean PNG bytes."""
    raw = (b64_str or "").strip()
    if "," in raw and raw.lower().startswith("data:image/"):
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw, validate=True)
    except Exception as exc:
        raise ValueError("Malformed base64 signature payload") from exc
    if not data or len(data) > max_bytes:
        raise ValueError("Signature image exceeds 2 MB limit or is empty")
    try:
        img = Image.open(io.BytesIO(data))
        img.verify()
        img = Image.open(io.BytesIO(data)).convert("RGBA")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception as exc:
        raise ValueError("Signature payload is not a valid PNG/JPEG image") from exc


def get_vault():
    cfg = get_config()
    vdir = os.environ.get("IT_VAULT_DIR", cfg.VAULT_DIR)
    vkey = os.environ.get("IT_VAULT_KEY", cfg.VAULT_KEY)
    return VaultStorage(vdir, vault_key=vkey, secret_fallback=cfg.SECRET_KEY)


# ── Sliding-Window Rate Limiter ───────────────────────────────────────────────
class RateLimiter:
    def __init__(self):
        self._lock = threading.Lock()
        self._buckets = {}

    def allow(self, key, limit, window_seconds):
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            entries = [ts for ts in self._buckets.get(key, []) if ts >= cutoff]
            if len(entries) >= limit:
                self._buckets[key] = entries
                return False
            entries.append(now)
            self._buckets[key] = entries
            return True


rate_limiter = RateLimiter()


def client_ip():
    fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return fwd or request.remote_addr or "127.0.0.1"


# ── Security Logging Helper ───────────────────────────────────────────────────
def record_security_event(db, event_type, detail, actor_identifier="", outcome="DENIED"):
    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    ip = client_ip()
    ua = (request.headers.get("User-Agent") or "")[:240]
    security_logger.warning("%s outcome=%s actor=%s ip=%s detail=%s", event_type, outcome, actor_identifier, ip, detail)
    try:
        db.execute(
            """
            INSERT INTO security_logs (occurred_at_utc, event_type, actor_identifier, ip_address, user_agent, outcome, detail)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (now_utc, event_type, actor_identifier or "", ip, ua, outcome, detail),
        )
    except Exception:
        pass


# ── CSRF Protection & Identity Derivation ─────────────────────────────────────
def ensure_csrf_token():
    tok = session.get("csrf_token")
    if not tok:
        tok = secrets.token_urlsafe(32)
        session["csrf_token"] = tok
    return tok


def verify_csrf_if_session():
    """Verify X-CSRF-Token on authenticated session mutations when browser cookie is active."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return True
    if not session.get("user_id"):
        return True
    expected = session.get("csrf_token")
    if not expected:
        return True
    provided = request.headers.get("X-CSRF-Token", "")
    return bool(provided) and hmac.compare_digest(expected, provided)


def get_actor_context(db):
    """Resolve authoritative identity and permissions solely from server session + DB (never request JSON)."""
    uid = session.get("user_id")
    if not uid:
        return None
    row = db.execute(
        """
        SELECT id, user_uuid, username, login_id, email, full_name, employee_id,
               department, job_title, manager_user_id, role, entra_oid, auth_provider, is_active, deleted_at
        FROM users WHERE id = ?
        """,
        (uid,),
    ).fetchone()
    if not row or not row["is_active"] or row["deleted_at"]:
        return None

    role_rows = db.execute(
        """
        SELECT r.id, r.role_key, r.display_name
        FROM user_roles ur
        JOIN roles r ON r.id = ur.role_id
        WHERE ur.user_id = ?
        """,
        (row["id"],),
    ).fetchall()
    role_keys = [r["role_key"] for r in role_rows]
    # Fallback compatibility with legacy users.role column
    legacy_role = (row["role"] or "").strip()
    if not role_keys and legacy_role:
        mapped = _map_legacy_role_key(legacy_role)
        role_keys = [mapped]

    perm_rows = db.execute(
        """
        SELECT DISTINCT p.perm_key
        FROM user_roles ur
        JOIN role_permissions_v2 rp ON rp.role_id = ur.role_id
        JOIN permissions p ON p.id = rp.permission_id
        WHERE ur.user_id = ?
        """,
        (row["id"],),
    ).fetchall()
    perm_keys = {p["perm_key"] for p in perm_rows}
    if not perm_keys and "SYSTEM_ADMIN" in role_keys:
        perm_keys = {p["perm_key"] for p in db.execute("SELECT perm_key FROM permissions").fetchall()}

    return {
        "user_id": row["id"],
        "user_uuid": row["user_uuid"],
        "username": row["username"],
        "employee_id": row["employee_id"] or f"EMP-{row['id']:05d}",
        "full_name": row["full_name"],
        "email": row["email"] or f"{row['username']}@company.local",
        "department": row["department"] or "IT Operations",
        "job_title": row["job_title"] or "",
        "manager_user_id": row["manager_user_id"],
        "legacy_role": legacy_role,
        "role_keys": role_keys,
        "primary_role_display": (role_rows[0]["display_name"] if role_rows else legacy_role),
        "perm_keys": perm_keys,
        "auth_method": session.get("auth_method") or (
            "Corporate SSO" if (row["auth_provider"] or "").lower() == "entra" else "Local Session"
        ),
        "mfa_verified": bool(session.get("mfa_verified", False)),
        "auth_time": int(session.get("auth_time") or 0),
        "session_id": session.get("session_id") or "",
    }


def _map_legacy_role_key(role_name):
    m = {
        "Admin": "SYSTEM_ADMIN",
        "System Administrator": "SYSTEM_ADMIN",
        "IT Asset Administrator": "IT_ASSET_ADMIN",
        "IT Engineering": "IT_ENGINEERING",
        "Manager / Approver": "MANAGER_APPROVER",
        "Auditor / Read Only": "AUDITOR",
        "Auditor": "AUDITOR",
        "Employee": "EMPLOYEE",
        "User": "IT_ASSET_ADMIN",
        "Viewer": "AUDITOR",
    }
    return m.get(role_name, "EMPLOYEE")


def require_enterprise_perm(perm_key):
    """Decorator enforcing session auth, CSRF on mutations, and server-side enterprise permission."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            from itam.db_access import get_db_conn
            db = get_db_conn()
            actor = get_actor_context(db)
            if not actor:
                return jsonify({"error": "Authentication required"}), 401
            if not verify_csrf_if_session():
                record_security_event(db, "CSRF_FAILED", f"Missing/invalid CSRF token on {request.path}", actor["username"])
                db.commit()
                return jsonify({"error": "CSRF validation failed"}), 403
            if perm_key not in actor["perm_keys"] and "SYSTEM_ADMIN" not in actor["role_keys"]:
                record_security_event(db, "RBAC_DENIED", f"Missing permission {perm_key} on {request.path}", actor["username"])
                db.commit()
                return jsonify({"error": f"Permission denied: requires {perm_key}"}), 403
            g.actor = actor
            return fn(*args, **kwargs)
        return wrapper
    return decorator
