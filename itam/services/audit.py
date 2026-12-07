"""Immutable hash-chained Audit Logging and minimal-PII Notifications."""
import datetime
import hashlib
import json
import smtplib
import uuid
from email.message import EmailMessage

from flask import request

from config import get_config
from itam.security import audit_logger, client_ip


def utc_now_str():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def display_local_ts():
    """Return formatted local date, time, and configured corporate timezone label."""
    cfg = get_config()
    now = datetime.datetime.now()
    return now.strftime("%d-%b-%Y"), now.strftime("%H:%M:%S"), cfg.TIMEZONE_LABEL


def _compute_entry_hash(prev_hash, payload_tuple):
    raw = "|".join(str(x if x is not None else "") for x in (prev_hash, *payload_tuple))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class AuditService:
    """Append-only cryptographic hash-chained audit trail."""

    @staticmethod
    def _next_audit_uid(db):
        yr = datetime.datetime.now(datetime.timezone.utc).year
        row = db.execute("SELECT COALESCE(MAX(id), 0) AS mx FROM audit_logs").fetchone()
        seq = (row["mx"] if row else 0) + 1
        return f"AUD-{yr}-{seq:07d}"

    @staticmethod
    def record(
        db,
        event_type,
        actor,
        *,
        asset_id=None,
        asset_code="",
        serial_number="",
        allocation_id=None,
        alloc_uid="",
        approval_uid="",
        document_uid="",
        result="SUCCESS",
        details=None,
    ):
        cfg = get_config()
        occurred_at_utc = utc_now_str()
        audit_uid = AuditService._next_audit_uid(db)

        prev_row = db.execute("SELECT entry_hash FROM audit_logs ORDER BY id DESC LIMIT 1").fetchone()
        prev_hash = prev_row["entry_hash"] if prev_row else ("0" * 64)

        actor = actor or {}
        actor_uid = actor.get("user_id")
        actor_emp_id = actor.get("employee_id") or ""
        actor_name = actor.get("full_name") or actor.get("username") or "System"
        actor_role = actor.get("primary_role_display") or ",".join(actor.get("role_keys") or []) or "System"
        auth_method = actor.get("auth_method") or "System"
        session_ref = actor.get("session_id") or ""

        try:
            ip = client_ip()
            ua = (request.headers.get("User-Agent") or "")[:240]
        except RuntimeError:
            ip = "internal"
            ua = "worker"

        details_json = json.dumps(details or {}, sort_keys=True, default=str)
        tz_lbl = cfg.TIMEZONE_LABEL
        entry_hash = _compute_entry_hash(
            prev_hash,
            (
                audit_uid,
                event_type,
                actor_uid,
                actor_emp_id,
                actor_name,
                actor_role,
                asset_code,
                serial_number,
                alloc_uid,
                approval_uid,
                document_uid,
                occurred_at_utc,
                tz_lbl,
                ip,
                auth_method,
                result,
                details_json,
            ),
        )

        db.execute(
            """
            INSERT INTO audit_logs (
                audit_uid, event_type, actor_user_id, actor_employee_id, actor_name, actor_role,
                asset_id, asset_code, serial_number, allocation_id, alloc_uid, approval_uid, document_uid,
                occurred_at_utc, timezone, ip_address, user_agent, auth_method, session_ref,
                result, details_json, prev_entry_hash, entry_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit_uid, event_type, actor_uid, actor_emp_id, actor_name, actor_role,
                asset_id, asset_code or "", serial_number or "", allocation_id, alloc_uid or "",
                approval_uid or "", document_uid or "", occurred_at_utc, tz_lbl, ip, ua,
                auth_method, session_ref, result, details_json, prev_hash, entry_hash,
            ),
        )
        audit_logger.info(
            "audit_uid=%s event=%s actor=%s alloc=%s approval=%s result=%s",
            audit_uid, event_type, actor_name, alloc_uid, approval_uid, result,
        )
        return audit_uid

    @staticmethod
    def verify_chain(db):
        """Recompute entire audit hash chain to verify zero out-of-band tampering."""
        rows = db.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()
        expected_prev = "0" * 64
        for r in rows:
            if r["prev_entry_hash"] != expected_prev:
                return False, len(rows), f"Chain break at {r['audit_uid']}: prev_entry_hash mismatch"
            recomputed = _compute_entry_hash(
                expected_prev,
                (
                    r["audit_uid"],
                    r["event_type"],
                    r["actor_user_id"],
                    r["actor_employee_id"],
                    r["actor_name"],
                    r["actor_role"],
                    r["asset_code"],
                    r["serial_number"],
                    r["alloc_uid"],
                    r["approval_uid"],
                    r["document_uid"],
                    r["occurred_at_utc"],
                    r["timezone"],
                    r["ip_address"],
                    r["auth_method"],
                    r["result"],
                    r["details_json"],
                ),
            )
            if recomputed != r["entry_hash"]:
                return False, len(rows), f"Digest mismatch at {r['audit_uid']}: record modified"
            expected_prev = r["entry_hash"]
        return True, len(rows), "OK"


class NotificationService:
    """In-app notifications + minimal-PII email dispatch without sensitive payloads."""

    @staticmethod
    def notify(db, recipient_user_id, event_type, title, message, allocation_id=None, action_url=""):
        if not recipient_user_id:
            return None
        now_utc = utc_now_str()
        notif_uuid = str(uuid.uuid4())
        db.execute(
            """
            INSERT INTO notifications (
                notif_uuid, recipient_user_id, allocation_id, event_type,
                title, message, action_url, channel, delivery_status, is_read, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'in_app', 'UNREAD', 0, ?)
            """,
            (notif_uuid, recipient_user_id, allocation_id, event_type, title, message, action_url, now_utc),
        )
        # Optional SMTP email with zero sensitive details (only action prompt + URL)
        NotificationService._try_email(db, recipient_user_id, title, message, action_url)
        return notif_uuid

    @staticmethod
    def _try_email(db, recipient_user_id, title, message, action_url):
        try:
            u = db.execute("SELECT email FROM users WHERE id = ?", (recipient_user_id,)).fetchone()
            if not u or not u["email"] or "@" not in u["email"]:
                return
            cfg_rows = {
                r["key"]: r["value"]
                for r in db.execute(
                    "SELECT key, value FROM app_settings WHERE key IN ('smtp_host','smtp_port','smtp_user','smtp_pass','smtp_from','notif_enabled')"
                ).fetchall()
            }
            if cfg_rows.get("notif_enabled") != "1" or not cfg_rows.get("smtp_host"):
                return
            msg = EmailMessage()
            msg["Subject"] = f"[IT Asset Portal] {title}"
            msg["From"] = cfg_rows.get("smtp_from") or cfg_rows.get("smtp_user") or "noreply@it-asset.local"
            msg["To"] = u["email"]
            body = f"{message}\n\n"
            if action_url:
                body += f"Open portal to review: {action_url}\n"
            msg.set_content(body)
            port = int(cfg_rows.get("smtp_port") or 587)
            with smtplib.SMTP(cfg_rows["smtp_host"], port, timeout=5) as srv:
                srv.ehlo()
                try:
                    srv.starttls()
                except Exception:
                    pass
                if cfg_rows.get("smtp_user"):
                    srv.login(cfg_rows["smtp_user"], cfg_rows.get("smtp_pass") or "")
                srv.send_message(msg)
        except Exception:
            # Never fail an atomic workflow DB commit due to external mail server errors
            pass
