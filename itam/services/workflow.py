"""Strict State-Machine Engine, Optimistic Locking, Segregation of Duties, Reassignments & Returns."""
import datetime
import hashlib
import json
import sqlite3
import time
import uuid

from flask import request

from config import get_config
from itam.security import get_vault, record_security_event
from itam.services.audit import AuditService, NotificationService, utc_now_str
from itam.services.documents import DocumentService


STATES = {
    "DRAFT",
    "ALLOCATED",
    "PENDING_MANAGER_APPROVAL",
    "MANAGER_APPROVED",
    "PENDING_IT_APPROVAL",
    "IT_APPROVED",
    "IT_REJECTED",
    "CORRECTION_REQUIRED",
    "PENDING_EMPLOYEE_ACKNOWLEDGEMENT",
    "EMPLOYEE_ACCEPTED",
    "EMPLOYEE_REJECTED",
    "FINALIZED",
    "CANCELLED",
    "REVOKED",
    "REASSIGNED",
}

ALLOWED_TRANSITIONS = {
    "DRAFT": {"ALLOCATED", "CANCELLED"},
    "ALLOCATED": {"PENDING_MANAGER_APPROVAL", "PENDING_IT_APPROVAL", "CANCELLED"},
    "PENDING_MANAGER_APPROVAL": {"MANAGER_APPROVED", "CORRECTION_REQUIRED", "CANCELLED"},
    "MANAGER_APPROVED": {"PENDING_IT_APPROVAL", "CANCELLED"},
    "PENDING_IT_APPROVAL": {"IT_APPROVED", "IT_REJECTED", "CORRECTION_REQUIRED"},
    "IT_APPROVED": {"PENDING_EMPLOYEE_ACKNOWLEDGEMENT"},
    "IT_REJECTED": {"CORRECTION_REQUIRED", "CANCELLED"},
    "CORRECTION_REQUIRED": {"ALLOCATED", "CANCELLED"},
    "PENDING_EMPLOYEE_ACKNOWLEDGEMENT": {"EMPLOYEE_ACCEPTED", "EMPLOYEE_REJECTED"},
    "EMPLOYEE_ACCEPTED": {"FINALIZED"},
    "EMPLOYEE_REJECTED": {"CORRECTION_REQUIRED", "CANCELLED"},
    "FINALIZED": {"REVOKED", "REASSIGNED"},
    "CANCELLED": set(),
    "REVOKED": set(),
    "REASSIGNED": set(),
}


class WorkflowError(Exception):
    def __init__(self, message, status_code=400, code="workflow_error"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def _bump_minor_version(ver):
    try:
        maj, min_v = [int(x) for x in str(ver).split(".", 1)]
        return f"{maj}.{min_v + 1}"
    except Exception:
        return "1.1"


def _ua_device():
    try:
        ua = (request.headers.get("User-Agent") or "").lower()
        ip = request.headers.get("X-Forwarded-For", request.remote_addr or "127.0.0.1").split(",")[0].strip()
    except RuntimeError:
        ua, ip = "worker", "internal"
    br = "Edge" if "edg" in ua else ("Chrome" if "chrome" in ua else ("Firefox" if "firefox" in ua else "Client"))
    return ip, br


def _require_step_up_if_enabled(actor):
    cfg = get_config()
    if not cfg.STEP_UP_MFA:
        return
    if not actor.get("mfa_verified"):
        raise WorkflowError("Step-up MFA verification is required for this high-risk action", 403, "step_up_mfa_required")
    auth_ts = int(actor.get("auth_time") or 0)
    if auth_ts and (time.time() - auth_ts) > cfg.STEP_UP_MAX_AGE_SEC:
        raise WorkflowError("Fresh MFA authentication required (step-up window expired)", 403, "step_up_expired")


def _next_uid(db, prefix, table):
    yr = datetime.datetime.now(datetime.timezone.utc).year
    row = db.execute(f"SELECT COALESCE(MAX(id), 0) AS mx FROM {table}").fetchone()
    seq = (row["mx"] if row else 0) + 1
    return f"{prefix}-{yr}-{seq:06d}"


class AllocationWorkflowEngine:
    """Atomic, transaction-safe workflow engine with optimistic locking and RBAC enforcement."""

    @staticmethod
    def _assert_transition(cur_status, next_status):
        if next_status not in ALLOWED_TRANSITIONS.get(cur_status, set()):
            raise WorkflowError(f"Invalid workflow transition: {cur_status} -> {next_status}", 409, "invalid_transition")

    @staticmethod
    def _lock_update_status(db, alloc_id, from_status, to_status, expected_version, actor_username, extra_sets=None):
        now_utc = utc_now_str()
        sets = ["status = ?", "lock_version = lock_version + 1", "updated_at = ?", "updated_by = ?"]
        vals = [to_status, now_utc, actor_username]
        if extra_sets:
            for k, v in extra_sets.items():
                sets.append(f"{k} = ?")
                vals.append(v)
        vals.extend([alloc_id, from_status, int(expected_version)])
        cur = db.execute(
            f"UPDATE allocation_transactions SET {', '.join(sets)} WHERE id = ? AND status = ? AND lock_version = ? AND deleted_at IS NULL",
            vals,
        )
        if cur.rowcount == 0:
            raise WorkflowError(
                "Stale or concurrent modification detected — allocation was updated by another user. Refresh and retry.",
                409,
                "concurrent_conflict",
            )

    @staticmethod
    def _resolve_allocation(db, alloc_identifier):
        row = db.execute(
            "SELECT * FROM allocation_transactions WHERE (alloc_uid = ? OR alloc_uuid = ?) AND deleted_at IS NULL",
            (alloc_identifier, alloc_identifier),
        ).fetchone()
        if not row:
            raise WorkflowError("Allocation transaction not found", 404, "not_found")
        return dict(row)

    @staticmethod
    def create_allocation(db, actor, payload, submit_immediately=False):
        asset_ident = (payload.get("asset_uuid") or payload.get("asset_id") or "").strip()
        emp_ident = (payload.get("employee_user_uuid") or payload.get("employee_username") or "").strip()
        if not asset_ident or not emp_ident:
            raise WorkflowError("Both asset and target employee are required", 400)

        asset = db.execute(
            "SELECT * FROM assets WHERE (asset_uuid = ? OR asset_id = ?) AND deleted_at IS NULL",
            (asset_ident, asset_ident),
        ).fetchone()
        if not asset:
            raise WorkflowError("Asset not found", 404)
        asset_d = dict(asset)
        if asset_d["status"] in ("Scrap", "Retired"):
            raise WorkflowError(f"Asset {asset_d['asset_id']} cannot be allocated (status: {asset_d['status']})", 409)

        emp = db.execute(
            "SELECT * FROM users WHERE (user_uuid = ? OR username = ? OR employee_id = ?) AND is_active = 1 AND deleted_at IS NULL",
            (emp_ident, emp_ident, emp_ident),
        ).fetchone()
        if not emp:
            raise WorkflowError("Assigned employee account not found or inactive", 404)
        emp_d = dict(emp)

        cfg = get_config()
        now_utc = utc_now_str()
        alloc_uid = _next_uid(db, "AAF", "allocation_transactions")
        alloc_uuid = str(uuid.uuid4())
        mgr_req = 1 if (payload.get("manager_approval_required") or cfg.MANAGER_APPROVAL_REQUIRED) else 0
        alloc_type = (payload.get("allocation_type") or "Permanent").strip()
        alloc_date = (payload.get("allocation_date") or datetime.date.today().strftime("%Y-%m-%d")).strip()[:10]
        exp_return = (payload.get("expected_return_date") or "").strip()[:10]
        condition_grade = (payload.get("condition_grade") or "GOOD").strip().upper()
        if condition_grade not in ("NEW", "GOOD", "USED", "DAMAGED"):
            raise WorkflowError("Condition must be NEW, GOOD, USED, or DAMAGED", 400)

        try:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute(
                """
                INSERT INTO allocation_transactions (
                    alloc_uid, alloc_uuid, asset_id, asset_code, asset_serial,
                    employee_user_id, employee_id_snapshot, employee_name_snapshot,
                    employee_email_snapshot, department_snapshot, cost_center, manager_user_id,
                    initiated_by_user_id, allocation_type, manager_approval_required,
                    status, current_doc_version, lock_version, allocation_date, expected_return_date,
                    remarks, created_at, updated_at, created_by, updated_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ALLOCATED', '1.0', 1, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    alloc_uid, alloc_uuid, asset_d["id"], asset_d["asset_id"], asset_d.get("serial_number") or "",
                    emp_d["id"], emp_d.get("employee_id") or f"EMP-{emp_d['id']:05d}", emp_d["full_name"],
                    emp_d.get("email") or "", emp_d.get("department") or "Corporate",
                    (payload.get("cost_center") or asset_d.get("cost_center") or "").strip(),
                    emp_d.get("manager_user_id"), actor["user_id"], alloc_type, mgr_req,
                    alloc_date, exp_return, (payload.get("remarks") or "").strip(),
                    now_utc, now_utc, actor["username"], actor["username"],
                ),
            )
            alloc_id = cur.lastrowid

            # Record handover condition
            db.execute(
                """
                INSERT INTO asset_condition_records (
                    condition_uuid, asset_id, allocation_id, stage, condition_grade, notes,
                    recorded_by_user_id, recorded_at_utc
                ) VALUES (?, ?, ?, 'HANDOVER', ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), asset_d["id"], alloc_id, condition_grade, (payload.get("condition_notes") or "").strip(), actor["user_id"], now_utc),
            )

            # Record checklist accessories
            checklist = payload.get("accessories") or []
            if isinstance(checklist, list):
                for item in checklist:
                    if isinstance(item, dict):
                        nm = (item.get("item_name") or "").strip()
                        if nm:
                            db.execute(
                                "INSERT INTO asset_accessories (allocation_id, doc_version, item_name, is_included, serial_or_qty, notes, created_at) VALUES (?, '1.0', ?, ?, ?, ?, ?)",
                                (alloc_id, nm, 1 if item.get("is_included", True) else 0, str(item.get("serial_or_qty") or "1"), (item.get("notes") or "").strip(), now_utc),
                            )

            AuditService.record(
                db,
                "ASSET_ALLOCATED",
                actor,
                asset_id=asset_d["id"],
                asset_code=asset_d["asset_id"],
                serial_number=asset_d.get("serial_number") or "",
                allocation_id=alloc_id,
                alloc_uid=alloc_uid,
                details={"employee_id": emp_d.get("employee_id"), "employee_name": emp_d["full_name"], "condition": condition_grade},
            )

            out_status = "ALLOCATED"
            if submit_immediately:
                out_status = AllocationWorkflowEngine._submit_locked(db, alloc_id, actor)

            db.commit()
        except sqlite3.IntegrityError as exc:
            db.rollback()
            raise WorkflowError(f"Asset {asset_d['asset_id']} already has an active/finalized allocation.", 409, "duplicate_allocation") from exc
        except Exception:
            db.rollback()
            raise

        return {"alloc_uid": alloc_uid, "alloc_uuid": alloc_uuid, "status": out_status, "lock_version": 2 if submit_immediately else 1}

    @staticmethod
    def _submit_locked(db, alloc_id, actor):
        alloc = dict(db.execute("SELECT * FROM allocation_transactions WHERE id = ?", (alloc_id,)).fetchone())
        next_state = "PENDING_MANAGER_APPROVAL" if alloc["manager_approval_required"] else "PENDING_IT_APPROVAL"
        stage = "MANAGER" if alloc["manager_approval_required"] else "IT_ENGINEERING"
        role_req = "MANAGER_APPROVER" if alloc["manager_approval_required"] else "IT_ENGINEERING"
        AllocationWorkflowEngine._assert_transition(alloc["status"], next_state)
        AllocationWorkflowEngine._lock_update_status(db, alloc_id, alloc["status"], next_state, alloc["lock_version"], actor["username"])
        now_utc = utc_now_str()
        db.execute(
            """
            INSERT OR IGNORE INTO approval_requests (request_uuid, allocation_id, doc_version, stage, assigned_role_key, status, created_at, updated_at, created_by)
            VALUES (?, ?, ?, ?, ?, 'PENDING', ?, ?, ?)
            """,
            (str(uuid.uuid4()), alloc_id, alloc["current_doc_version"], stage, role_req, now_utc, now_utc, actor["username"]),
        )
        AuditService.record(
            db,
            "APPROVAL_STARTED",
            actor,
            asset_id=alloc["asset_id"],
            asset_code=alloc["asset_code"],
            serial_number=alloc["asset_serial"],
            allocation_id=alloc_id,
            alloc_uid=alloc["alloc_uid"],
            details={"stage": stage, "doc_version": alloc["current_doc_version"]},
        )
        return next_state

    @staticmethod
    def submit_for_approval(db, alloc_identifier, actor, expected_version):
        alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_identifier)
        if expected_version is None or int(expected_version) != alloc["lock_version"]:
            raise WorkflowError("Stale version: allocation modified concurrently", 409, "concurrent_conflict")
        try:
            db.execute("BEGIN IMMEDIATE")
            new_st = AllocationWorkflowEngine._submit_locked(db, alloc["id"], actor)
            db.commit()
            return {"alloc_uid": alloc["alloc_uid"], "status": new_st, "lock_version": alloc["lock_version"] + 1}
        except Exception:
            db.rollback()
            raise

    @staticmethod
    def approve_it(db, alloc_identifier, actor, payload, base_url=""):
        alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_identifier)
        cfg = get_config()
        if not payload.get("confirm_checklist"):
            raise WorkflowError("Explicit confirmation checklist acknowledgement is required", 400)
        if not cfg.ALLOW_SELF_APPROVAL and actor["user_id"] == alloc["initiated_by_user_id"]:
            record_security_event(db, "SOD_VIOLATION", f"Self-approval attempted by {actor['username']} on {alloc['alloc_uid']}", actor["username"])
            db.commit()
            raise WorkflowError("Segregation of Duties violation: initiator cannot approve their own allocation", 403, "sod_violation")
        if actor["user_id"] == alloc["employee_user_id"] and not cfg.ALLOW_SELF_APPROVAL:
            raise WorkflowError("Segregation of Duties: recipient employee cannot perform IT Engineering approval", 403, "sod_violation")

        _require_step_up_if_enabled(actor)

        stage = "IT_ENGINEERING"
        if alloc["status"] == "PENDING_MANAGER_APPROVAL":
            if "approval.manager.decide" not in actor["perm_keys"] and "SYSTEM_ADMIN" not in actor["role_keys"]:
                raise WorkflowError("Requires Manager / Approver permission for this stage", 403)
            stage = "MANAGER"
        elif alloc["status"] != "PENDING_IT_APPROVAL":
            raise WorkflowError(f"Allocation is in status '{alloc['status']}' and cannot be approved", 409, "invalid_state")
        else:
            if "approval.it.decide" not in actor["perm_keys"]:
                raise WorkflowError("Requires IT Engineering approval permission", 403)

        expected_ver = payload.get("expected_version")
        if expected_ver is None:
            raise WorkflowError("expected_version is required for concurrency protection", 400)

        req_row = db.execute(
            "SELECT * FROM approval_requests WHERE allocation_id = ? AND doc_version = ? AND stage = ? AND status = 'PENDING'",
            (alloc["id"], alloc["current_doc_version"], stage),
        ).fetchone()
        if not req_row:
            raise WorkflowError("No active pending approval request found for this stage", 409)

        approval_uid = _next_uid(db, "APR", "approval_actions")
        now_utc = utc_now_str()
        ip, dev = _ua_device()
        vault_sig_ref = ""
        opt_sig = (payload.get("optional_signature_b64") or "").strip()
        if opt_sig:
            vault_sig_ref = get_vault().save_encrypted_signature(alloc["alloc_uid"], approval_uid, opt_sig)

        try:
            db.execute("BEGIN IMMEDIATE")
            if stage == "MANAGER":
                AllocationWorkflowEngine._lock_update_status(db, alloc["id"], "PENDING_MANAGER_APPROVAL", "MANAGER_APPROVED", expected_ver, actor["username"])
                AllocationWorkflowEngine._lock_update_status(db, alloc["id"], "MANAGER_APPROVED", "PENDING_IT_APPROVAL", int(expected_ver) + 1, actor["username"])
                db.execute("UPDATE approval_requests SET status = 'APPROVED', updated_at = ? WHERE id = ?", (now_utc, req_row["id"]))
                db.execute(
                    "INSERT INTO approval_requests (request_uuid, allocation_id, doc_version, stage, assigned_role_key, status, created_at, updated_at, created_by) VALUES (?, ?, ?, 'IT_ENGINEERING', 'IT_ENGINEERING', 'PENDING', ?, ?, ?)",
                    (str(uuid.uuid4()), alloc["id"], alloc["current_doc_version"], now_utc, now_utc, actor["username"]),
                )
                final_status = "PENDING_IT_APPROVAL"
                ev_type = "MANAGER_APPROVED"
            else:
                AllocationWorkflowEngine._lock_update_status(db, alloc["id"], "PENDING_IT_APPROVAL", "IT_APPROVED", expected_ver, actor["username"])
                AllocationWorkflowEngine._lock_update_status(db, alloc["id"], "IT_APPROVED", "PENDING_EMPLOYEE_ACKNOWLEDGEMENT", int(expected_ver) + 1, actor["username"])
                db.execute("UPDATE approval_requests SET status = 'APPROVED', updated_at = ? WHERE id = ?", (now_utc, req_row["id"]))
                final_status = "PENDING_EMPLOYEE_ACKNOWLEDGEMENT"
                ev_type = "IT_APPROVED"

            db.execute(
                """
                INSERT INTO approval_actions (
                    approval_uid, approval_uuid, approval_request_id, allocation_id, doc_version,
                    actor_user_id, employee_id, actor_name, corporate_email, actor_role, department,
                    action_type, decision_status, comments, auth_method, session_ref, ip_address,
                    device_info, timezone, occurred_at_utc, optional_sig_vault_ref, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'APPROVE', 'APPROVED', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    approval_uid, str(uuid.uuid4()), req_row["id"], alloc["id"], alloc["current_doc_version"],
                    actor["user_id"], actor["employee_id"], actor["full_name"], actor["email"],
                    actor["primary_role_display"], actor["department"], (payload.get("comments") or "").strip(),
                    actor["auth_method"], actor["session_id"], ip, dev, cfg.TIMEZONE_LABEL,
                    now_utc, vault_sig_ref, now_utc,
                ),
            )

            AuditService.record(
                db,
                ev_type,
                actor,
                asset_id=alloc["asset_id"],
                asset_code=alloc["asset_code"],
                serial_number=alloc["asset_serial"],
                allocation_id=alloc["id"],
                alloc_uid=alloc["alloc_uid"],
                approval_uid=approval_uid,
                details={"doc_version": alloc["current_doc_version"], "stage": stage, "comments": payload.get("comments") or ""},
            )

            if final_status == "PENDING_EMPLOYEE_ACKNOWLEDGEMENT":
                NotificationService.notify(
                    db,
                    alloc["employee_user_id"],
                    "EMPLOYEE_NOTIFIED",
                    f"Action Required: Asset Allotment {alloc['alloc_uid']}",
                    f"IT Engineering approved asset {alloc['asset_code']}. Please review asset details & accessories in My Assets to accept or reject.",
                    allocation_id=alloc["id"],
                    action_url=f"{base_url}/#my-assets" if base_url else "/#my-assets",
                )
                AuditService.record(
                    db,
                    "EMPLOYEE_NOTIFIED",
                    actor,
                    asset_id=alloc["asset_id"],
                    asset_code=alloc["asset_code"],
                    serial_number=alloc["asset_serial"],
                    allocation_id=alloc["id"],
                    alloc_uid=alloc["alloc_uid"],
                    approval_uid=approval_uid,
                    details={"recipient_employee_id": alloc["employee_id_snapshot"]},
                )

            db.commit()
            return {"alloc_uid": alloc["alloc_uid"], "approval_uid": approval_uid, "status": final_status, "lock_version": int(expected_ver) + 2}
        except Exception:
            db.rollback()
            raise

    @staticmethod
    def reject_it_or_request_correction(db, alloc_identifier, actor, payload, mode="REJECT"):
        alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_identifier)
        if alloc["status"] not in ("PENDING_IT_APPROVAL", "PENDING_MANAGER_APPROVAL"):
            raise WorkflowError(f"Cannot {mode.lower()} allocation in status '{alloc['status']}'", 409)
        expected_ver = payload.get("expected_version")
        if expected_ver is None:
            raise WorkflowError("expected_version is required", 400)
        reason = (payload.get("reason") or "").strip()
        comments = (payload.get("comments") or "").strip()
        if not reason:
            raise WorkflowError(f"{mode.title()} reason is mandatory", 400)

        stage = "MANAGER" if alloc["status"] == "PENDING_MANAGER_APPROVAL" else "IT_ENGINEERING"
        req_row = db.execute(
            "SELECT * FROM approval_requests WHERE allocation_id = ? AND doc_version = ? AND stage = ? AND status = 'PENDING'",
            (alloc["id"], alloc["current_doc_version"], stage),
        ).fetchone()
        if not req_row:
            raise WorkflowError("Pending approval request not found", 409)

        next_status = "CORRECTION_REQUIRED" if mode == "CORRECTION" else "IT_REJECTED"
        ev_type = "CORRECTION_REQUESTED" if mode == "CORRECTION" else "IT_REJECTED"
        approval_uid = _next_uid(db, "APR", "approval_actions")
        now_utc = utc_now_str()
        ip, dev = _ua_device()
        cfg = get_config()

        try:
            db.execute("BEGIN IMMEDIATE")
            AllocationWorkflowEngine._lock_update_status(db, alloc["id"], alloc["status"], next_status, expected_ver, actor["username"])
            db.execute("UPDATE approval_requests SET status = ?, updated_at = ? WHERE id = ?", (next_status, now_utc, req_row["id"]))
            db.execute(
                """
                INSERT INTO approval_actions (
                    approval_uid, approval_uuid, approval_request_id, allocation_id, doc_version,
                    actor_user_id, employee_id, actor_name, corporate_email, actor_role, department,
                    action_type, decision_status, reason_code, comments, auth_method, session_ref,
                    ip_address, device_info, timezone, occurred_at_utc, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    approval_uid, str(uuid.uuid4()), req_row["id"], alloc["id"], alloc["current_doc_version"],
                    actor["user_id"], actor["employee_id"], actor["full_name"], actor["email"],
                    actor["primary_role_display"], actor["department"],
                    mode, next_status, reason, comments,
                    actor["auth_method"], actor["session_id"], ip, dev, cfg.TIMEZONE_LABEL, now_utc, now_utc,
                ),
            )
            AuditService.record(
                db,
                ev_type,
                actor,
                asset_id=alloc["asset_id"],
                asset_code=alloc["asset_code"],
                serial_number=alloc["asset_serial"],
                allocation_id=alloc["id"],
                alloc_uid=alloc["alloc_uid"],
                approval_uid=approval_uid,
                details={"reason": reason, "comments": comments, "doc_version": alloc["current_doc_version"]},
            )
            NotificationService.notify(
                db,
                alloc["initiated_by_user_id"],
                ev_type,
                f"Allocation {alloc['alloc_uid']} {next_status.replace('_', ' ')}",
                f"Reason: {reason}",
                allocation_id=alloc["id"],
                action_url="/#allocations",
            )
            db.commit()
            return {"alloc_uid": alloc["alloc_uid"], "approval_uid": approval_uid, "status": next_status, "lock_version": int(expected_ver) + 1}
        except Exception:
            db.rollback()
            raise

    @staticmethod
    def create_corrected_version(db, alloc_identifier, actor, payload):
        """Preserve previous version & rejections untouched; create new minor version (1.0 -> 1.1)."""
        alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_identifier)
        if alloc["status"] not in ("CORRECTION_REQUIRED", "IT_REJECTED", "EMPLOYEE_REJECTED"):
            raise WorkflowError(f"Cannot create corrected version from status '{alloc['status']}'", 409)
        expected_ver = payload.get("expected_version")
        if expected_ver is None:
            raise WorkflowError("expected_version is required", 400)
        reason = (payload.get("reason") or "").strip()
        if not reason:
            raise WorkflowError("Correction reason is required", 400)

        old_ver = alloc["current_doc_version"]
        new_ver = _bump_minor_version(old_ver)
        now_utc = utc_now_str()

        updates = {}
        diff_entries = []
        if "serial_number" in payload and payload["serial_number"] != alloc["asset_serial"]:
            diff_entries.append(("serial_number", alloc["asset_serial"], payload["serial_number"]))
            updates["asset_serial"] = payload["serial_number"].strip()
        if "expected_return_date" in payload and payload["expected_return_date"] != alloc["expected_return_date"]:
            diff_entries.append(("expected_return_date", alloc["expected_return_date"], payload["expected_return_date"]))
            updates["expected_return_date"] = payload["expected_return_date"].strip()[:10]
        if "remarks" in payload and payload["remarks"] != alloc["remarks"]:
            diff_entries.append(("remarks", alloc["remarks"], payload["remarks"]))
            updates["remarks"] = payload["remarks"].strip()
        if not diff_entries:
            diff_entries.append(("document_version", old_ver, new_ver))
        updates["current_doc_version"] = new_ver

        try:
            db.execute("BEGIN IMMEDIATE")
            if "serial_number" in payload:
                db.execute("UPDATE assets SET serial_number = ?, updated_at = ? WHERE id = ?", (payload["serial_number"].strip(), now_utc, alloc["asset_id"]))
            AllocationWorkflowEngine._lock_update_status(db, alloc["id"], alloc["status"], "ALLOCATED", expected_ver, actor["username"], extra_sets=updates)
            for fname, ov, nv in diff_entries:
                db.execute(
                    """
                    INSERT INTO allocation_version_history (
                        version_uuid, allocation_id, version_label, change_type,
                        changed_by_user_id, changed_by_name, field_name, old_value, new_value, reason, created_at
                    ) VALUES (?, ?, ?, 'CORRECTION', ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (str(uuid.uuid4()), alloc["id"], new_ver, actor["user_id"], actor["full_name"], fname, str(ov), str(nv), reason, now_utc),
                )
            # Carry forward or replace accessories for the new version
            accessories = payload.get("accessories")
            if isinstance(accessories, list):
                for item in accessories:
                    if isinstance(item, dict) and (item.get("item_name") or "").strip():
                        db.execute(
                            "INSERT INTO asset_accessories (allocation_id, doc_version, item_name, is_included, serial_or_qty, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (alloc["id"], new_ver, item["item_name"].strip(), 1 if item.get("is_included", True) else 0, str(item.get("serial_or_qty") or "1"), (item.get("notes") or "").strip(), now_utc),
                        )
            else:
                db.execute(
                    "INSERT INTO asset_accessories (allocation_id, doc_version, item_name, is_included, serial_or_qty, notes, created_at) SELECT allocation_id, ?, item_name, is_included, serial_or_qty, notes, ? FROM asset_accessories WHERE allocation_id = ? AND doc_version = ?",
                    (new_ver, now_utc, alloc["id"], old_ver),
                )

            new_lv = int(expected_ver) + 1
            if payload.get("submit_immediately"):
                AllocationWorkflowEngine._submit_locked(db, alloc["id"], actor)
                final_st = "PENDING_MANAGER_APPROVAL" if alloc["manager_approval_required"] else "PENDING_IT_APPROVAL"
                new_lv += 1
            else:
                final_st = "ALLOCATED"

            AuditService.record(
                db,
                "ASSET_UPDATED",
                actor,
                asset_id=alloc["asset_id"],
                asset_code=alloc["asset_code"],
                serial_number=updates.get("asset_serial", alloc["asset_serial"]),
                allocation_id=alloc["id"],
                alloc_uid=alloc["alloc_uid"],
                details={"old_version": old_ver, "new_version": new_ver, "reason": reason},
            )
            db.commit()
            return {"alloc_uid": alloc["alloc_uid"], "version": new_ver, "status": final_st, "lock_version": new_lv}
        except Exception:
            db.rollback()
            raise

    @staticmethod
    def employee_acknowledge(db, alloc_identifier, actor, payload, base_url=""):
        alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_identifier)
        if actor["user_id"] != alloc["employee_user_id"]:
            record_security_event(db, "IDOR_ACK_ATTEMPT", f"User {actor['username']} tried to ack allocation {alloc['alloc_uid']} belonging to user_id={alloc['employee_user_id']}", actor["username"])
            db.commit()
            raise WorkflowError("Forbidden: only the assigned authenticated employee may acknowledge this allocation", 403, "ownership_denied")

        if alloc["status"] != "PENDING_EMPLOYEE_ACKNOWLEDGEMENT":
            raise WorkflowError(f"Allocation is in status '{alloc['status']}', not awaiting employee acknowledgement", 409)

        decision = (payload.get("decision") or "").strip().upper()
        if decision not in ("ACCEPTED", "REJECTED"):
            raise WorkflowError("Decision must be ACCEPTED or REJECTED", 400)
        expected_ver = payload.get("expected_version")
        if expected_ver is None:
            raise WorkflowError("expected_version is required", 400)

        reason = (payload.get("reason") or "").strip()
        comments = (payload.get("comments") or "").strip()
        if decision == "ACCEPTED" and not payload.get("terms_accepted"):
            raise WorkflowError("You must confirm acceptance of IT Asset terms & conditions", 400)
        if decision == "REJECTED" and not reason:
            raise WorkflowError("Rejection reason is mandatory when rejecting an asset", 400)

        _require_step_up_if_enabled(actor)

        ack_uid = _next_uid(db, "ACK", "employee_acknowledgements")
        now_utc = utc_now_str()
        ip, dev = _ua_device()
        cfg = get_config()
        vault_sig_ref = ""
        opt_sig = (payload.get("optional_signature_b64") or "").strip()
        if decision == "ACCEPTED" and opt_sig:
            vault_sig_ref = get_vault().save_encrypted_signature(alloc["alloc_uid"], ack_uid, opt_sig)

        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """
                INSERT INTO employee_acknowledgements (
                    ack_uid, ack_uuid, allocation_id, doc_version, employee_user_id, employee_id,
                    employee_name, corporate_email, department, decision, reason_code, comments,
                    terms_accepted, auth_method, session_ref, ip_address, device_info, timezone,
                    occurred_at_utc, optional_sig_vault_ref, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ack_uid, str(uuid.uuid4()), alloc["id"], alloc["current_doc_version"],
                    actor["user_id"], actor["employee_id"], actor["full_name"], actor["email"],
                    actor["department"], decision, reason, comments, 1 if payload.get("terms_accepted") else 0,
                    actor["auth_method"], actor["session_id"], ip, dev, cfg.TIMEZONE_LABEL,
                    now_utc, vault_sig_ref, now_utc,
                ),
            )

            if decision == "REJECTED":
                AllocationWorkflowEngine._lock_update_status(db, alloc["id"], "PENDING_EMPLOYEE_ACKNOWLEDGEMENT", "EMPLOYEE_REJECTED", expected_ver, actor["username"])
                AuditService.record(
                    db,
                    "EMPLOYEE_REJECTED",
                    actor,
                    asset_id=alloc["asset_id"],
                    asset_code=alloc["asset_code"],
                    serial_number=alloc["asset_serial"],
                    allocation_id=alloc["id"],
                    alloc_uid=alloc["alloc_uid"],
                    approval_uid=ack_uid,
                    details={"reason": reason, "comments": comments},
                )
                NotificationService.notify(
                    db,
                    alloc["initiated_by_user_id"],
                    "EMPLOYEE_REJECTED",
                    f"Employee Rejected Allocation {alloc['alloc_uid']}",
                    f"{actor['full_name']} rejected asset {alloc['asset_code']}. Reason: {reason}",
                    allocation_id=alloc["id"],
                    action_url="/#allocations",
                )
                db.commit()
                return {"alloc_uid": alloc["alloc_uid"], "ack_uid": ack_uid, "status": "EMPLOYEE_REJECTED", "lock_version": int(expected_ver) + 1}

            # ACCEPTED -> EMPLOYEE_ACCEPTED -> FINALIZED + Final PDF + SHA-256 + QR + Assignment Ledger
            AllocationWorkflowEngine._lock_update_status(db, alloc["id"], "PENDING_EMPLOYEE_ACKNOWLEDGEMENT", "EMPLOYEE_ACCEPTED", expected_ver, actor["username"])
            AuditService.record(
                db,
                "EMPLOYEE_ACCEPTED",
                actor,
                asset_id=alloc["asset_id"],
                asset_code=alloc["asset_code"],
                serial_number=alloc["asset_serial"],
                allocation_id=alloc["id"],
                alloc_uid=alloc["alloc_uid"],
                approval_uid=ack_uid,
                details={"doc_version": alloc["current_doc_version"]},
            )

            doc_info = DocumentService.generate_and_finalize_document(db, alloc["id"], actor, is_final=True, base_url=base_url)

            AllocationWorkflowEngine._lock_update_status(
                db,
                alloc["id"],
                "EMPLOYEE_ACCEPTED",
                "FINALIZED",
                int(expected_ver) + 1,
                actor["username"],
                extra_sets={"finalized_at_utc": now_utc},
            )

            # Update permanent asset assignment ledger & snapshot without deleting past assignments
            db.execute("UPDATE asset_assignments SET is_current = 0, assigned_to = ? WHERE asset_id = ? AND is_current = 1", (alloc["allocation_date"], alloc["asset_id"]))
            db.execute(
                """
                INSERT INTO asset_assignments (assignment_uuid, asset_id, allocation_id, employee_user_id, employee_name, assigned_from, is_current, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (str(uuid.uuid4()), alloc["asset_id"], alloc["id"], alloc["employee_user_id"], alloc["employee_name_snapshot"], alloc["allocation_date"], now_utc, now_utc),
            )
            db.execute(
                """
                UPDATE assets SET
                    status = CASE WHEN ? IN ('Standby', 'Temporary', 'Replacement') THEN ? ELSE 'In Use' END,
                    assigned_to = ?,
                    assigned_user_id = ?,
                    department = ?,
                    issued_date = ?,
                    expected_return = ?,
                    current_allocation_id = ?,
                    lock_version = COALESCE(lock_version, 1) + 1,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    alloc["allocation_type"], alloc["allocation_type"],
                    alloc["employee_name_snapshot"], alloc["employee_user_id"], alloc["department_snapshot"],
                    alloc["allocation_date"], alloc["expected_return_date"], alloc["id"], now_utc, alloc["asset_id"],
                ),
            )

            NotificationService.notify(
                db,
                alloc["initiated_by_user_id"],
                "FINALIZED",
                f"Allocation Finalized: {alloc['alloc_uid']}",
                f"{actor['full_name']} acknowledged asset {alloc['asset_code']}. Final PDF & SHA-256 locked.",
                allocation_id=alloc["id"],
                action_url="/#allocations",
            )
            NotificationService.notify(
                db,
                alloc["employee_user_id"],
                "FINALIZED",
                f"Allotment Form Ready: {alloc['alloc_uid']}",
                f"Your signed Asset Allotment Form ({doc_info['doc_uid']} v{doc_info['version_label']}) is finalized and available to download.",
                allocation_id=alloc["id"],
                action_url="/#my-assets",
            )

            db.commit()
            return {
                "alloc_uid": alloc["alloc_uid"],
                "ack_uid": ack_uid,
                "status": "FINALIZED",
                "lock_version": int(expected_ver) + 2,
                "document": doc_info,
            }
        except sqlite3.IntegrityError as exc:
            db.rollback()
            raise WorkflowError("Duplicate acknowledgement rejected", 409, "duplicate_ack") from exc
        except Exception:
            db.rollback()
            raise

    @staticmethod
    def reassign_finalized_allocation(db, alloc_identifier, actor, payload):
        """Close Assignment #1 as REASSIGNED (preserving PDF/ack permanently) and open Assignment #2."""
        old_alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_identifier)
        if old_alloc["status"] != "FINALIZED":
            raise WorkflowError("Only a FINALIZED allocation can be reassigned", 409)
        expected_ver = payload.get("expected_version")
        if expected_ver is None:
            raise WorkflowError("expected_version is required", 400)
        new_emp_ident = (payload.get("new_employee_user_uuid") or payload.get("employee_user_uuid") or "").strip()
        reason = (payload.get("reason") or "Asset reassignment").strip()
        if not new_emp_ident:
            raise WorkflowError("Target new employee is required", 400)

        new_emp = db.execute(
            "SELECT * FROM users WHERE (user_uuid = ? OR username = ? OR employee_id = ?) AND is_active = 1 AND deleted_at IS NULL",
            (new_emp_ident, new_emp_ident, new_emp_ident),
        ).fetchone()
        if not new_emp:
            raise WorkflowError("Target employee account not found", 404)
        new_emp_d = dict(new_emp)
        if new_emp_d["id"] == old_alloc["employee_user_id"]:
            raise WorkflowError("Cannot reassign to the exact same employee; choose another employee", 400)

        _require_step_up_if_enabled(actor)
        now_utc = utc_now_str()
        new_uid = _next_uid(db, "AAF", "allocation_transactions")
        new_uuid = str(uuid.uuid4())
        today_iso = datetime.date.today().strftime("%Y-%m-%d")

        try:
            db.execute("BEGIN IMMEDIATE")
            AllocationWorkflowEngine._lock_update_status(
                db, old_alloc["id"], "FINALIZED", "REASSIGNED", expected_ver, actor["username"],
                extra_sets={"reassigned_at_utc": now_utc},
            )
            db.execute(
                "UPDATE asset_assignments SET is_current = 0, assigned_to = ?, updated_at = ? WHERE allocation_id = ?",
                (today_iso, now_utc, old_alloc["id"]),
            )
            cur = db.execute(
                """
                INSERT INTO allocation_transactions (
                    alloc_uid, alloc_uuid, asset_id, asset_code, asset_serial,
                    employee_user_id, employee_id_snapshot, employee_name_snapshot,
                    employee_email_snapshot, department_snapshot, cost_center, manager_user_id,
                    initiated_by_user_id, allocation_type, manager_approval_required,
                    status, current_doc_version, lock_version, allocation_date, expected_return_date,
                    remarks, created_at, updated_at, created_by, updated_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ALLOCATED', '1.0', 1, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_uid, new_uuid, old_alloc["asset_id"], old_alloc["asset_code"], old_alloc["asset_serial"],
                    new_emp_d["id"], new_emp_d.get("employee_id") or f"EMP-{new_emp_d['id']:05d}", new_emp_d["full_name"],
                    new_emp_d.get("email") or "", new_emp_d.get("department") or "Corporate", old_alloc.get("cost_center") or "",
                    new_emp_d.get("manager_user_id"), actor["user_id"], payload.get("allocation_type") or old_alloc["allocation_type"],
                    old_alloc["manager_approval_required"], today_iso, (payload.get("expected_return_date") or "").strip()[:10],
                    reason, now_utc, now_utc, actor["username"], actor["username"],
                ),
            )
            new_alloc_id = cur.lastrowid

            db.execute(
                """
                INSERT INTO asset_reassignments (reassignment_uuid, asset_id, from_allocation_id, to_allocation_id, reason, reassigned_by_user_id, created_at_utc)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), old_alloc["asset_id"], old_alloc["id"], new_alloc_id, reason, actor["user_id"], now_utc),
            )
            AuditService.record(
                db,
                "ASSET_REASSIGNED",
                actor,
                asset_id=old_alloc["asset_id"],
                asset_code=old_alloc["asset_code"],
                serial_number=old_alloc["asset_serial"],
                allocation_id=old_alloc["id"],
                alloc_uid=old_alloc["alloc_uid"],
                details={"from_employee": old_alloc["employee_name_snapshot"], "to_employee": new_emp_d["full_name"], "new_alloc_uid": new_uid, "reason": reason},
            )
            if payload.get("submit_immediately"):
                AllocationWorkflowEngine._submit_locked(db, new_alloc_id, actor)
            db.commit()
            return {"closed_alloc_uid": old_alloc["alloc_uid"], "new_alloc_uid": new_uid, "new_alloc_uuid": new_uuid}
        except Exception:
            db.rollback()
            raise

    @staticmethod
    def return_and_revoke(db, alloc_identifier, actor, payload):
        """Record physical IT return inspection, revoke active allocation, and set asset AVAILABLE / REPAIR / RETIRED."""
        alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_identifier)
        if alloc["status"] != "FINALIZED":
            raise WorkflowError("Only a FINALIZED allocation can complete return/revocation", 409)
        expected_ver = payload.get("expected_version")
        if expected_ver is None:
            raise WorkflowError("expected_version is required", 400)
        _require_step_up_if_enabled(actor)

        ret_cond = (payload.get("condition_grade") or "GOOD").strip().upper()
        if ret_cond not in ("NEW", "GOOD", "USED", "DAMAGED"):
            raise WorkflowError("Return condition must be NEW, GOOD, USED, or DAMAGED", 400)
        target_status = (payload.get("target_asset_status") or "AVAILABLE").strip().upper()
        status_map = {"AVAILABLE": "In Stock", "REPAIR": "Under Repair", "RETIRED": "Scrap"}
        if target_status not in status_map:
            raise WorkflowError("target_asset_status must be AVAILABLE, REPAIR, or RETIRED", 400)

        now_utc = utc_now_str()
        today_iso = (payload.get("return_date") or datetime.date.today().strftime("%Y-%m-%d")).strip()[:10]
        missing_acc = (payload.get("missing_accessories") or "").strip()
        damage_notes = (payload.get("damage_notes") or "").strip()
        comments = (payload.get("comments") or "").strip()

        try:
            db.execute("BEGIN IMMEDIATE")
            AllocationWorkflowEngine._lock_update_status(
                db, alloc["id"], "FINALIZED", "REVOKED", expected_ver, actor["username"],
                extra_sets={"revoked_at_utc": now_utc},
            )
            db.execute(
                "UPDATE asset_assignments SET is_current = 0, assigned_to = ?, updated_at = ? WHERE allocation_id = ?",
                (today_iso, now_utc, alloc["id"]),
            )
            db.execute(
                """
                INSERT INTO asset_condition_records (
                    condition_uuid, asset_id, allocation_id, stage, condition_grade,
                    notes, missing_items, damage_notes, recorded_by_user_id, recorded_at_utc
                ) VALUES (?, ?, ?, 'RETURN', ?, ?, ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), alloc["asset_id"], alloc["id"], ret_cond, comments, missing_acc, damage_notes, actor["user_id"], now_utc),
            )
            db.execute(
                """
                UPDATE assets SET
                    status = ?, condition = ?, assigned_to = '', assigned_user_id = NULL,
                    current_allocation_id = NULL, issued_date = '', expected_return = '',
                    lock_version = COALESCE(lock_version, 1) + 1, updated_at = ?
                WHERE id = ?
                """,
                (status_map[target_status], ret_cond.title(), now_utc, alloc["asset_id"]),
            )
            # Mark document version REVOKED status only in verification token check / document status while keeping PDF immutable
            db.execute("UPDATE documents SET status = 'REVOKED', updated_at = ? WHERE allocation_id = ?", (now_utc, alloc["id"]))

            AuditService.record(
                db,
                "ASSET_RETURNED",
                actor,
                asset_id=alloc["asset_id"],
                asset_code=alloc["asset_code"],
                serial_number=alloc["asset_serial"],
                allocation_id=alloc["id"],
                alloc_uid=alloc["alloc_uid"],
                details={"return_date": today_iso, "condition": ret_cond, "missing_accessories": missing_acc, "damage_notes": damage_notes, "new_asset_status": status_map[target_status]},
            )
            AuditService.record(
                db,
                "ASSET_REVOKED",
                actor,
                asset_id=alloc["asset_id"],
                asset_code=alloc["asset_code"],
                serial_number=alloc["asset_serial"],
                allocation_id=alloc["id"],
                alloc_uid=alloc["alloc_uid"],
                details={"reason": comments or "Returned by employee"},
            )
            db.commit()
            return {"alloc_uid": alloc["alloc_uid"], "status": "REVOKED", "asset_status": status_map[target_status]}
        except Exception:
            db.rollback()
            raise


def run_idempotent(db, actor, endpoint, fn):
    """Honor Idempotency-Key header on state-changing routes to prevent duplicate submission on retry."""
    key = (request.headers.get("Idempotency-Key") or "").strip()[:120]
    if not key:
        return fn()
    existing = db.execute(
        "SELECT response_status, response_json FROM idempotency_keys WHERE idem_key = ? AND user_id = ? AND endpoint = ?",
        (key, actor["user_id"], endpoint),
    ).fetchone()
    if existing:
        return json.loads(existing["response_json"]), existing["response_status"]
    res_data, status_code = fn()
    if status_code in (200, 201):
        try:
            db.execute(
                "INSERT OR IGNORE INTO idempotency_keys (idem_key, user_id, endpoint, response_status, response_json, created_at_utc) VALUES (?, ?, ?, ?, ?, ?)",
                (key, actor["user_id"], endpoint, status_code, json.dumps(res_data, default=str), utc_now_str()),
            )
            db.commit()
        except Exception:
            pass
    return res_data, status_code
