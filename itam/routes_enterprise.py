"""Enterprise Flask Blueprint: /api/v1/* workflow, RBAC, audit, documents, SHA-256, OIDC & /verify/<token>."""
import csv
import datetime
import hashlib
import hmac
import html as _html
import io
import json
import os
import uuid

import openpyxl
from flask import Blueprint, Response, g, jsonify, redirect, request, session
from fpdf import FPDF

from config import get_config
from itam.db_access import get_db_conn
from itam.security import (
    client_ip,
    ensure_csrf_token,
    get_actor_context,
    get_vault,
    rate_limiter,
    record_security_event,
    require_enterprise_perm,
    verify_csrf_if_session,
)
from itam.services.audit import AuditService, display_local_ts, utc_now_str
from itam.services.documents import DocumentService, _pdf_safe
from itam.services.oidc import EntraOIDCService
from itam.services.workflow import AllocationWorkflowEngine, WorkflowError, run_idempotent

ent_bp = Blueprint("enterprise", __name__)


def _csv_safe(val):
    """Neutralize spreadsheet CSV formula injection (=, +, -, @, tab, CR)."""
    s = str(val if val is not None else "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _can_view_allocation(actor, alloc_row):
    """Enforce IDOR/BOLA: Employees only see their own allocations; Managers see dept or own; Admins/Engineers/Auditors see all."""
    rkeys = set(actor.get("role_keys") or [])
    if rkeys & {"SYSTEM_ADMIN", "IT_ASSET_ADMIN", "IT_ENGINEERING", "AUDITOR"}:
        return True
    if alloc_row["employee_user_id"] == actor["user_id"]:
        return True
    if "MANAGER_APPROVER" in rkeys:
        if alloc_row["manager_user_id"] == actor["user_id"]:
            return True
        if actor.get("department") and (alloc_row["department_snapshot"] or "").lower() == actor["department"].lower():
            return True
    return False


def _base_url():
    cfg = get_config()
    return cfg.PUBLIC_BASE_URL or request.host_url.rstrip("/")


@ent_bp.errorhandler(WorkflowError)
def handle_wf_err(exc):
    return jsonify({"error": exc.message, "code": exc.code}), exc.status_code


# ── Enterprise Auth & Microsoft Entra ID SSO ─────────────────────────────────
@ent_bp.route("/api/v1/auth/me", methods=["GET"])
def v1_auth_me():
    db = get_db_conn()
    actor = get_actor_context(db)
    cfg = get_config()
    oidc = EntraOIDCService(cfg)
    if not actor:
        return jsonify({
            "authenticated": False,
            "auth_mode": cfg.AUTH_MODE,
            "oidc_configured": oidc.is_configured(),
        })
    return jsonify({
        "authenticated": True,
        "auth_mode": cfg.AUTH_MODE,
        "oidc_configured": oidc.is_configured(),
        "csrf_token": ensure_csrf_token(),
        "user": {
            "user_uuid": actor["user_uuid"],
            "username": actor["username"],
            "employee_id": actor["employee_id"],
            "full_name": actor["full_name"],
            "email": actor["email"],
            "department": actor["department"],
            "role_keys": actor["role_keys"],
            "primary_role": actor["primary_role_display"],
            "permissions": sorted(actor["perm_keys"]),
            "auth_method": actor["auth_method"],
            "mfa_verified": actor["mfa_verified"],
        },
    })


@ent_bp.route("/api/v1/auth/sso/login", methods=["GET"])
def v1_sso_login():
    cfg = get_config()
    oidc = EntraOIDCService(cfg)
    if not oidc.is_configured():
        return jsonify({"error": "Microsoft Entra ID OIDC is not configured on this server"}), 503
    redirect_uri = cfg.ENTRA_REDIRECT_URI or f"{_base_url()}/api/v1/auth/sso/callback"
    max_age = 0 if request.args.get("step_up") == "1" else None
    req_data = oidc.build_authorize_request(redirect_uri=redirect_uri, max_age=max_age)
    session["oidc_state"] = req_data["state"]
    session["oidc_nonce"] = req_data["nonce"]
    session["oidc_verifier"] = req_data["code_verifier"]
    return redirect(req_data["authorize_url"])


@ent_bp.route("/api/v1/auth/sso/callback", methods=["GET"])
def v1_sso_callback():
    db = get_db_conn()
    cfg = get_config()
    oidc = EntraOIDCService(cfg)
    state_param = request.args.get("state", "")
    code = request.args.get("code", "")
    err = request.args.get("error", "")
    if err:
        record_security_event(db, "OIDC_ERROR", f"Entra callback error: {err}")
        db.commit()
        return jsonify({"error": f"SSO authentication failed: {err}"}), 401
    if not state_param or state_param != session.pop("oidc_state", ""):
        record_security_event(db, "OIDC_STATE_MISMATCH", "Invalid or expired OIDC state parameter")
        db.commit()
        return jsonify({"error": "Invalid SSO state parameter"}), 400
    verifier = session.pop("oidc_verifier", "")
    nonce = session.pop("oidc_nonce", "")
    if not code or not verifier or not nonce:
        return jsonify({"error": "Missing authorization code or PKCE session context"}), 400

    redirect_uri = cfg.ENTRA_REDIRECT_URI or f"{_base_url()}/api/v1/auth/sso/callback"
    try:
        claims = oidc.exchange_and_verify_code(code, redirect_uri, verifier, nonce)
        user_d, mfa_ok = oidc.sync_user_from_claims(db, claims)
    except Exception as exc:
        record_security_event(db, "OIDC_VALIDATION_FAILED", str(exc))
        db.commit()
        return jsonify({"error": "Failed to verify corporate SSO token"}), 401

    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sid = str(uuid.uuid4())[:12]
    session.permanent = True
    session["user_id"] = user_d["id"]
    session["username"] = user_d["username"]
    session["staff_name"] = user_d["full_name"]
    session["role"] = user_d["role"]
    session["session_id"] = sid
    session["login_time"] = now_iso
    session["auth_method"] = "Corporate SSO"
    session["mfa_verified"] = mfa_ok
    session["auth_time"] = int(claims.get("auth_time") or datetime.datetime.now(datetime.timezone.utc).timestamp())
    ensure_csrf_token()

    actor = get_actor_context(db)
    AuditService.record(db, "LOGIN", actor, details={"provider": "entra_oidc", "mfa_verified": mfa_ok})
    db.commit()
    return redirect("/")


# ── Directory Lookups for Allocation Wizard ──────────────────────────────────
@ent_bp.route("/api/v1/directory/employees", methods=["GET"])
@require_enterprise_perm("allocation.read")
def v1_directory_employees():
    db = get_db_conn()
    rows = db.execute(
        """
        SELECT user_uuid, username, employee_id, full_name, email, department, job_title
        FROM users WHERE is_active = 1 AND deleted_at IS NULL
        ORDER BY full_name
        """
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@ent_bp.route("/api/v1/directory/assets", methods=["GET"])
@require_enterprise_perm("asset.read")
def v1_directory_assets():
    db = get_db_conn()
    rows = db.execute(
        """
        SELECT a.asset_uuid, a.asset_id, a.category, a.make, a.model, a.make_model, a.serial_number,
               a.service_tag, a.hostname, a.mac_address, a.imei, a.cost_center, a.site, a.location,
               a.condition, a.status, a.purchase_date, a.warranty_end, a.assigned_to,
               (SELECT alloc_uid FROM allocation_transactions al
                WHERE al.asset_id = a.id AND al.status IN ('DRAFT','ALLOCATED','PENDING_MANAGER_APPROVAL','MANAGER_APPROVED','PENDING_IT_APPROVAL','IT_APPROVED','CORRECTION_REQUIRED','PENDING_EMPLOYEE_ACKNOWLEDGEMENT','EMPLOYEE_ACCEPTED','FINALIZED')
                  AND al.deleted_at IS NULL LIMIT 1) AS active_alloc_uid
        FROM assets a WHERE a.deleted_at IS NULL AND a.status NOT IN ('Scrap', 'Retired')
        ORDER BY a.id DESC
        """
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@ent_bp.route("/api/v1/assets", methods=["POST"])
@require_enterprise_perm("asset.create")
def v1_create_asset():
    db = get_db_conn()
    data = request.get_json(force=True)
    asset_code = (data.get("asset_id") or "").strip()
    if not asset_code:
        return jsonify({"error": "asset_id is required"}), 400
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    asset_uuid = str(uuid.uuid4())
    make = (data.get("make") or "").strip()
    model = (data.get("model") or "").strip()
    make_model = f"{make} {model}".strip() or (data.get("make_model") or "").strip()
    cur = db.execute(
        """
        INSERT INTO assets (
            asset_uuid, asset_id, category, item_description, make, model, make_model,
            serial_number, service_tag, hostname, mac_address, imei, cost_center,
            condition, status, site, location, purchase_date, warranty_end, accessories,
            remarks, created_by, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'In Stock', ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            asset_uuid, asset_code, (data.get("category") or "Laptop").strip(),
            (data.get("item_description") or make_model).strip(), make, model, make_model,
            (data.get("serial_number") or "").strip(), (data.get("service_tag") or "").strip(),
            (data.get("hostname") or "").strip(), (data.get("mac_address") or "").strip(),
            (data.get("imei") or "").strip(), (data.get("cost_center") or "").strip(),
            (data.get("condition") or "New").strip(), (data.get("site") or "Bidadi - Plant").strip(),
            (data.get("location") or "IT Store").strip(), (data.get("purchase_date") or "").strip(),
            (data.get("warranty_end") or "").strip(), (data.get("accessories") or "").strip(),
            (data.get("remarks") or "").strip(), g.actor["username"], now_iso,
        ),
    )
    aid = cur.lastrowid
    AuditService.record(
        db, "ASSET_CREATED", g.actor, asset_id=aid, asset_code=asset_code,
        serial_number=(data.get("serial_number") or "").strip(),
        details={"category": data.get("category") or "Laptop", "asset_uuid": asset_uuid},
    )
    db.commit()
    return jsonify({"ok": True, "asset_uuid": asset_uuid, "asset_id": asset_code}), 201


@ent_bp.route("/api/v1/assets/<asset_ident>/lifecycle", methods=["GET"])
@require_enterprise_perm("asset.read")
def v1_asset_lifecycle(asset_ident):
    db = get_db_conn()
    asset = db.execute(
        "SELECT * FROM assets WHERE (asset_uuid = ? OR asset_id = ?) AND deleted_at IS NULL",
        (asset_ident, asset_ident),
    ).fetchone()
    if not asset:
        return jsonify({"error": "Asset not found"}), 404
    a = dict(asset)
    allocs = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM allocation_transactions WHERE asset_id = ? AND deleted_at IS NULL ORDER BY id DESC",
            (a["id"],),
        ).fetchall()
    ]
    assignments = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM asset_assignments WHERE asset_id = ? ORDER BY id DESC",
            (a["id"],),
        ).fetchall()
    ]
    conditions = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM asset_condition_records WHERE asset_id = ? ORDER BY id DESC",
            (a["id"],),
        ).fetchall()
    ]
    maint = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM maintenance_logs WHERE asset_db_id = ? OR asset_code = ? ORDER BY id DESC",
            (a["id"], a["asset_id"]),
        ).fetchall()
    ]
    audits = [
        dict(r)
        for r in db.execute(
            "SELECT * FROM audit_logs WHERE asset_id = ? OR asset_code = ? ORDER BY id DESC LIMIT 100",
            (a["id"], a["asset_id"]),
        ).fetchall()
    ]
    return jsonify({
        "asset": {
            "asset_uuid": a["asset_uuid"],
            "asset_id": a["asset_id"],
            "category": a["category"],
            "make": a.get("make"),
            "model": a.get("model") or a.get("make_model"),
            "serial_number": a.get("serial_number"),
            "status": a.get("status"),
            "condition": a.get("condition"),
            "purchase_date": a.get("purchase_date"),
            "warranty_end": a.get("warranty_end"),
        },
        "allocations": allocs,
        "assignments": assignments,
        "conditions": conditions,
        "maintenance": maint,
        "audit_logs": audits,
    })


# ── Allocation Workflow Endpoints ────────────────────────────────────────────
@ent_bp.route("/api/v1/allocations", methods=["GET"])
def v1_list_allocations():
    db = get_db_conn()
    actor = get_actor_context(db)
    if not actor:
        return jsonify({"error": "Authentication required"}), 401
    if not ({"allocation.read", "ack.own.read", "approval.it.review"} & actor["perm_keys"] or "SYSTEM_ADMIN" in actor["role_keys"]):
        return jsonify({"error": "Permission denied"}), 403

    rkeys = set(actor["role_keys"])
    where = ["a.deleted_at IS NULL"]
    params = []
    if not (rkeys & {"SYSTEM_ADMIN", "IT_ASSET_ADMIN", "IT_ENGINEERING", "AUDITOR"}):
        if "MANAGER_APPROVER" in rkeys:
            where.append("(a.employee_user_id = ? OR a.manager_user_id = ? OR lower(a.department_snapshot) = lower(?))")
            params.extend([actor["user_id"], actor["user_id"], actor.get("department") or ""])
        else:
            where.append("a.employee_user_id = ?")
            params.append(actor["user_id"])

    if request.args.get("status"):
        where.append("a.status = ?")
        params.append(request.args["status"].strip())
    if request.args.get("department"):
        where.append("lower(a.department_snapshot) = lower(?)")
        params.append(request.args["department"].strip())
    if request.args.get("q"):
        q = f"%{request.args['q'].strip().lower()}%"
        where.append("(lower(a.alloc_uid) LIKE ? OR lower(a.asset_code) LIKE ? OR lower(a.asset_serial) LIKE ? OR lower(a.employee_name_snapshot) LIKE ?)")
        params.extend([q, q, q, q])

    rows = db.execute(
        f"""
        SELECT a.alloc_uid, a.alloc_uuid, a.asset_code, a.asset_serial, a.employee_id_snapshot,
               a.employee_name_snapshot, a.department_snapshot, a.allocation_type, a.manager_approval_required,
               a.status, a.current_doc_version, a.lock_version, a.allocation_date, a.expected_return_date,
               a.finalized_at_utc, a.created_at, a.created_by,
               ast.asset_uuid, ast.category, ast.make, ast.model, ast.make_model, ast.site, ast.location,
               (SELECT doc_uid FROM documents d WHERE d.allocation_id = a.id LIMIT 1) AS doc_uid,
               (SELECT approval_uid FROM approval_actions aa WHERE aa.allocation_id = a.id AND aa.doc_version = a.current_doc_version ORDER BY aa.id DESC LIMIT 1) AS latest_approval_uid,
               (SELECT ack_uid FROM employee_acknowledgements ea WHERE ea.allocation_id = a.id AND ea.doc_version = a.current_doc_version ORDER BY ea.id DESC LIMIT 1) AS latest_ack_uid
        FROM allocation_transactions a
        JOIN assets ast ON ast.id = a.asset_id
        WHERE {' AND '.join(where)}
        ORDER BY a.id DESC
        LIMIT 300
        """,
        params,
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@ent_bp.route("/api/v1/allocations", methods=["POST"])
@require_enterprise_perm("allocation.create")
def v1_create_allocation():
    db = get_db_conn()
    payload = request.get_json(force=True)
    submit_now = bool(payload.get("submit_immediately"))
    if submit_now and "allocation.initiate" not in g.actor["perm_keys"] and "SYSTEM_ADMIN" not in g.actor["role_keys"]:
        return jsonify({"error": "Missing permission allocation.initiate"}), 403
    res, code = run_idempotent(
        db,
        g.actor,
        "POST:/api/v1/allocations",
        lambda: (AllocationWorkflowEngine.create_allocation(db, g.actor, payload, submit_immediately=submit_now), 201),
    )
    return jsonify(res), code


@ent_bp.route("/api/v1/allocations/<alloc_ident>", methods=["GET"])
def v1_get_allocation_detail(alloc_ident):
    db = get_db_conn()
    actor = get_actor_context(db)
    if not actor:
        return jsonify({"error": "Authentication required"}), 401
    row = db.execute(
        "SELECT * FROM allocation_transactions WHERE (alloc_uid = ? OR alloc_uuid = ?) AND deleted_at IS NULL",
        (alloc_ident, alloc_ident),
    ).fetchone()
    if not row:
        return jsonify({"error": "Allocation not found"}), 404
    if not _can_view_allocation(actor, row):
        record_security_event(db, "IDOR_ALLOCATION_READ", f"Blocked unauthorized read of {row['alloc_uid']} by {actor['username']}", actor["username"])
        db.commit()
        return jsonify({"error": "Forbidden: you do not have access to this allocation"}), 403

    a = dict(row)
    asset = dict(db.execute("SELECT * FROM assets WHERE id = ?", (a["asset_id"],)).fetchone())
    accessories = [
        dict(r)
        for r in db.execute(
            "SELECT item_name, is_included, serial_or_qty, notes FROM asset_accessories WHERE allocation_id = ? AND doc_version = ? ORDER BY id",
            (a["id"], a["current_doc_version"]),
        ).fetchall()
    ]
    conditions = [
        dict(r)
        for r in db.execute(
            "SELECT stage, condition_grade, notes, missing_items, damage_notes, recorded_at_utc FROM asset_condition_records WHERE allocation_id = ? ORDER BY id DESC",
            (a["id"],),
        ).fetchall()
    ]
    approvals = [
        {
            "approval_uid": r["approval_uid"],
            "doc_version": r["doc_version"],
            "actor_name": r["actor_name"],
            "employee_id": r["employee_id"],
            "actor_role": r["actor_role"],
            "action_type": r["action_type"],
            "decision_status": r["decision_status"],
            "reason_code": r["reason_code"],
            "comments": r["comments"],
            "auth_method": r["auth_method"],
            "timezone": r["timezone"],
            "occurred_at_utc": r["occurred_at_utc"],
            "has_visual_sig": bool(r["optional_sig_vault_ref"]),
        }
        for r in db.execute("SELECT * FROM approval_actions WHERE allocation_id = ? ORDER BY id DESC", (a["id"],)).fetchall()
    ]
    acks = [
        {
            "ack_uid": r["ack_uid"],
            "doc_version": r["doc_version"],
            "employee_name": r["employee_name"],
            "employee_id": r["employee_id"],
            "decision": r["decision"],
            "reason_code": r["reason_code"],
            "comments": r["comments"],
            "auth_method": r["auth_method"],
            "timezone": r["timezone"],
            "occurred_at_utc": r["occurred_at_utc"],
            "has_visual_sig": bool(r["optional_sig_vault_ref"]),
        }
        for r in db.execute("SELECT * FROM employee_acknowledgements WHERE allocation_id = ? ORDER BY id DESC", (a["id"],)).fetchall()
    ]
    versions = [
        dict(r)
        for r in db.execute(
            "SELECT version_label, change_type, changed_by_name, field_name, old_value, new_value, reason, created_at FROM allocation_version_history WHERE allocation_id = ? ORDER BY id DESC",
            (a["id"],),
        ).fetchall()
    ]
    photos = [
        dict(r)
        for r in db.execute(
            "SELECT file_uuid, photo_category, sha256_hex, size_bytes, uploaded_at_utc FROM handover_evidence_files WHERE allocation_id = ? ORDER BY id DESC",
            (a["id"],),
        ).fetchall()
    ]
    comments = [
        dict(r)
        for r in db.execute(
            "SELECT comment_uuid, author_name, author_role, stage, body, created_at_utc FROM comments WHERE allocation_id = ? ORDER BY id DESC",
            (a["id"],),
        ).fetchall()
    ]
    doc = db.execute("SELECT doc_uid, current_version, status FROM documents WHERE allocation_id = ?", (a["id"],)).fetchone()
    doc_versions = []
    if doc:
        doc_versions = [
            dict(r)
            for r in db.execute(
                """
                SELECT dv.version_label, dv.doc_status, dv.generated_at_utc, dv.timezone, dv.it_approval_uid, dv.emp_ack_uid,
                       dh.sha256_hex, dh.file_size_bytes
                FROM document_versions dv
                JOIN documents d ON d.id = dv.document_id
                LEFT JOIN document_hashes dh ON dh.document_version_id = dv.id
                WHERE d.allocation_id = ? ORDER BY dv.id DESC
                """,
                (a["id"],),
            ).fetchall()
        ]
    prev_assignments = [
        dict(r)
        for r in db.execute(
            "SELECT employee_name, assigned_from, assigned_to, is_current FROM asset_assignments WHERE asset_id = ? ORDER BY id DESC",
            (a["asset_id"],),
        ).fetchall()
    ]

    return jsonify({
        "allocation": {
            "alloc_uid": a["alloc_uid"],
            "alloc_uuid": a["alloc_uuid"],
            "status": a["status"],
            "current_doc_version": a["current_doc_version"],
            "lock_version": a["lock_version"],
            "allocation_type": a["allocation_type"],
            "allocation_date": a["allocation_date"],
            "expected_return_date": a["expected_return_date"],
            "employee_id": a["employee_id_snapshot"],
            "employee_name": a["employee_name_snapshot"],
            "department": a["department_snapshot"],
            "cost_center": a["cost_center"],
            "remarks": a["remarks"],
            "terms_version": a["terms_version"],
            "is_own_employee": a["employee_user_id"] == actor["user_id"],
            "created_by": a["created_by"],
            "created_at": a["created_at"],
            "finalized_at_utc": a["finalized_at_utc"],
        },
        "asset": {
            "asset_uuid": asset["asset_uuid"],
            "asset_id": asset["asset_id"],
            "category": asset["category"],
            "make": asset.get("make") or "",
            "model": asset.get("model") or asset.get("make_model") or "",
            "serial_number": asset.get("serial_number") or "",
            "service_tag": asset.get("service_tag") or "",
            "hostname": asset.get("hostname") or "",
            "site": asset.get("site") or "",
            "location": asset.get("location") or "",
            "warranty_end": asset.get("warranty_end") or "",
        },
        "accessories": accessories,
        "conditions": conditions,
        "approvals": approvals,
        "acknowledgements": acks,
        "version_history": versions,
        "photos": photos,
        "comments": comments,
        "document": dict(doc) if doc else None,
        "document_versions": doc_versions,
        "previous_assignments": prev_assignments,
    })


@ent_bp.route("/api/v1/allocations/<alloc_ident>/submit", methods=["POST"])
@require_enterprise_perm("allocation.initiate")
def v1_submit_allocation(alloc_ident):
    db = get_db_conn()
    payload = request.get_json(force=True)
    res, code = run_idempotent(
        db,
        g.actor,
        f"POST:/api/v1/allocations/{alloc_ident}/submit",
        lambda: (AllocationWorkflowEngine.submit_for_approval(db, alloc_ident, g.actor, payload.get("expected_version")), 200),
    )
    return jsonify(res), code


@ent_bp.route("/api/v1/allocations/<alloc_ident>/approve", methods=["POST"])
def v1_approve_allocation(alloc_ident):
    db = get_db_conn()
    actor = get_actor_context(db)
    if not actor:
        return jsonify({"error": "Authentication required"}), 401
    if not verify_csrf_if_session():
        return jsonify({"error": "CSRF validation failed"}), 403
    if not ({"approval.it.decide", "approval.manager.decide"} & actor["perm_keys"]):
        record_security_event(db, "RBAC_DENIED", f"Unauthorized approve attempt on {alloc_ident}", actor["username"])
        db.commit()
        return jsonify({"error": "Permission denied: requires approval role"}), 403
    if not rate_limiter.allow(f"approve:{actor['user_id']}", 30, 60):
        return jsonify({"error": "Rate limit exceeded"}), 429

    payload = request.get_json(force=True)
    res, code = run_idempotent(
        db,
        actor,
        f"POST:/api/v1/allocations/{alloc_ident}/approve",
        lambda: (AllocationWorkflowEngine.approve_it(db, alloc_ident, actor, payload, base_url=_base_url()), 200),
    )
    return jsonify(res), code


@ent_bp.route("/api/v1/allocations/<alloc_ident>/reject", methods=["POST"])
@require_enterprise_perm("approval.it.decide")
def v1_reject_allocation(alloc_ident):
    db = get_db_conn()
    payload = request.get_json(force=True)
    res = AllocationWorkflowEngine.reject_it_or_request_correction(db, alloc_ident, g.actor, payload, mode="REJECT")
    return jsonify(res)


@ent_bp.route("/api/v1/allocations/<alloc_ident>/request-correction", methods=["POST"])
@require_enterprise_perm("approval.it.decide")
def v1_request_correction(alloc_ident):
    db = get_db_conn()
    payload = request.get_json(force=True)
    res = AllocationWorkflowEngine.reject_it_or_request_correction(db, alloc_ident, g.actor, payload, mode="CORRECTION")
    return jsonify(res)


@ent_bp.route("/api/v1/allocations/<alloc_ident>/new-version", methods=["POST"])
@require_enterprise_perm("allocation.create")
def v1_new_version(alloc_ident):
    db = get_db_conn()
    payload = request.get_json(force=True)
    res = AllocationWorkflowEngine.create_corrected_version(db, alloc_ident, g.actor, payload)
    return jsonify(res)


@ent_bp.route("/api/v1/allocations/<alloc_ident>/view", methods=["POST"])
def v1_employee_viewed(alloc_ident):
    db = get_db_conn()
    actor = get_actor_context(db)
    if not actor:
        return jsonify({"error": "Authentication required"}), 401
    if not verify_csrf_if_session():
        return jsonify({"error": "CSRF validation failed"}), 403
    alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_ident)
    if alloc["employee_user_id"] != actor["user_id"]:
        return jsonify({"error": "Forbidden"}), 403
    AuditService.record(
        db, "EMPLOYEE_VIEWED", actor,
        asset_id=alloc["asset_id"], asset_code=alloc["asset_code"], serial_number=alloc["asset_serial"],
        allocation_id=alloc["id"], alloc_uid=alloc["alloc_uid"],
    )
    db.commit()
    return jsonify({"ok": True})


@ent_bp.route("/api/v1/allocations/<alloc_ident>/acknowledge", methods=["POST"])
def v1_employee_acknowledge(alloc_ident):
    db = get_db_conn()
    actor = get_actor_context(db)
    if not actor:
        return jsonify({"error": "Authentication required"}), 401
    if not verify_csrf_if_session():
        return jsonify({"error": "CSRF validation failed"}), 403
    if not ({"ack.own.decide"} & actor["perm_keys"] or "EMPLOYEE" in actor["role_keys"]):
        record_security_event(db, "RBAC_DENIED", f"Missing ack.own.decide for {actor['username']}", actor["username"])
        db.commit()
        return jsonify({"error": "Permission denied"}), 403

    payload = request.get_json(force=True)
    res, code = run_idempotent(
        db,
        actor,
        f"POST:/api/v1/allocations/{alloc_ident}/acknowledge",
        lambda: (AllocationWorkflowEngine.employee_acknowledge(db, alloc_ident, actor, payload, base_url=_base_url()), 200),
    )
    return jsonify(res), code


@ent_bp.route("/api/v1/allocations/<alloc_ident>/reassign", methods=["POST"])
@require_enterprise_perm("allocation.reassign")
def v1_reassign_allocation(alloc_ident):
    db = get_db_conn()
    payload = request.get_json(force=True)
    return jsonify(AllocationWorkflowEngine.reassign_finalized_allocation(db, alloc_ident, g.actor, payload))


@ent_bp.route("/api/v1/allocations/<alloc_ident>/return", methods=["POST"])
@require_enterprise_perm("asset.return")
def v1_return_allocation(alloc_ident):
    db = get_db_conn()
    payload = request.get_json(force=True)
    return jsonify(AllocationWorkflowEngine.return_and_revoke(db, alloc_ident, g.actor, payload))


@ent_bp.route("/api/v1/allocations/<alloc_ident>/photos", methods=["POST"])
@require_enterprise_perm("allocation.create")
def v1_upload_handover_photo(alloc_ident):
    db = get_db_conn()
    alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_ident)
    f = request.files.get("file")
    if not f:
        return jsonify({"error": "Photo file is required"}), 400
    category = (request.form.get("category") or "front").strip().lower()
    if category not in ("front", "back", "serial", "accessories", "return"):
        category = "front"
    try:
        rel_path, sha_hex, sz = get_vault().save_sanitized_photo(alloc["alloc_uid"], f.read())
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    f_uuid = str(uuid.uuid4())
    now_utc = utc_now_str()
    db.execute(
        """
        INSERT INTO handover_evidence_files (file_uuid, allocation_id, photo_category, vault_rel_path, sha256_hex, size_bytes, uploaded_by_user_id, uploaded_at_utc)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (f_uuid, alloc["id"], category, rel_path, sha_hex, sz, g.actor["user_id"], now_utc),
    )
    AuditService.record(
        db, "ASSET_UPDATED", g.actor, asset_id=alloc["asset_id"], asset_code=alloc["asset_code"],
        serial_number=alloc["asset_serial"], allocation_id=alloc["id"], alloc_uid=alloc["alloc_uid"],
        details={"photo_category": category, "photo_sha256": sha_hex},
    )
    db.commit()
    return jsonify({"ok": True, "file_uuid": f_uuid, "category": category, "sha256_hex": sha_hex}), 201


@ent_bp.route("/api/v1/allocations/<alloc_ident>/photos/<file_uuid>", methods=["GET"])
def v1_get_handover_photo(alloc_ident, file_uuid):
    db = get_db_conn()
    actor = get_actor_context(db)
    if not actor:
        return jsonify({"error": "Authentication required"}), 401
    alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_ident)
    if not _can_view_allocation(actor, alloc):
        return jsonify({"error": "Forbidden"}), 403
    row = db.execute(
        "SELECT vault_rel_path FROM handover_evidence_files WHERE file_uuid = ? AND allocation_id = ?",
        (file_uuid, alloc["id"]),
    ).fetchone()
    if not row:
        return jsonify({"error": "Photo not found"}), 404
    abs_p = get_vault().resolve_safe(row["vault_rel_path"])
    if not abs_p or not os.path.exists(abs_p):
        return jsonify({"error": "Photo missing from vault"}), 404
    with open(abs_p, "rb") as pf:
        data = pf.read()
    return Response(data, mimetype="image/jpeg", headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@ent_bp.route("/api/v1/allocations/<alloc_ident>/comments", methods=["POST"])
def v1_add_comment(alloc_ident):
    db = get_db_conn()
    actor = get_actor_context(db)
    if not actor:
        return jsonify({"error": "Authentication required"}), 401
    if not verify_csrf_if_session():
        return jsonify({"error": "CSRF validation failed"}), 403
    alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_ident)
    if not _can_view_allocation(actor, alloc):
        return jsonify({"error": "Forbidden"}), 403
    data = request.get_json(force=True)
    body = (data.get("body") or "").strip()
    if not body:
        return jsonify({"error": "Comment body is required"}), 400
    now_utc = utc_now_str()
    c_uuid = str(uuid.uuid4())
    db.execute(
        "INSERT INTO comments (comment_uuid, allocation_id, author_user_id, author_name, author_role, stage, body, created_at_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (c_uuid, alloc["id"], actor["user_id"], actor["full_name"], actor["primary_role_display"], alloc["status"], body, now_utc),
    )
    db.commit()
    return jsonify({"ok": True, "comment_uuid": c_uuid}), 201


@ent_bp.route("/api/v1/allocations/<alloc_ident>/audit", methods=["GET"])
def v1_allocation_audit(alloc_ident):
    db = get_db_conn()
    actor = get_actor_context(db)
    if not actor:
        return jsonify({"error": "Authentication required"}), 401
    alloc = AllocationWorkflowEngine._resolve_allocation(db, alloc_ident)
    if not _can_view_allocation(actor, alloc):
        return jsonify({"error": "Forbidden"}), 403
    rows = db.execute("SELECT * FROM audit_logs WHERE allocation_id = ? ORDER BY id DESC", (alloc["id"],)).fetchall()
    return jsonify([dict(r) for r in rows])


# ── Documents, SHA-256 Verification & Public QR Verification ──────────────────
@ent_bp.route("/api/v1/documents/<doc_uid>/download", methods=["GET"])
def v1_download_document(doc_uid):
    db = get_db_conn()
    actor = get_actor_context(db)
    if not actor:
        return jsonify({"error": "Authentication required"}), 401
    alloc = db.execute("SELECT * FROM allocation_transactions WHERE alloc_uid = ? AND deleted_at IS NULL", (doc_uid,)).fetchone()
    if not alloc:
        return jsonify({"error": "Document not found"}), 404
    if not _can_view_allocation(actor, alloc):
        record_security_event(db, "IDOR_DOC_DOWNLOAD", f"Blocked document download {doc_uid} by {actor['username']}", actor["username"])
        db.commit()
        return jsonify({"error": "Forbidden"}), 403

    ver = request.args.get("version")
    doc_row = db.execute("SELECT * FROM documents WHERE doc_uid = ?", (doc_uid,)).fetchone()
    if not doc_row or request.args.get("preview") == "1":
        # Watermarked non-final draft preview
        res = DocumentService.generate_and_finalize_document(db, alloc["id"], actor, is_final=False, base_url=_base_url())
        return Response(
            res["pdf_bytes"],
            mimetype="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{doc_uid}_DRAFT_PREVIEW.pdf"', "X-Content-Type-Options": "nosniff"},
        )

    q = "SELECT dv.*, dh.sha256_hex FROM document_versions dv LEFT JOIN document_hashes dh ON dh.document_version_id = dv.id WHERE dv.document_id = ?"
    params = [doc_row["id"]]
    if ver:
        q += " AND dv.version_label = ?"
        params.append(ver)
    else:
        q += " ORDER BY dv.id DESC LIMIT 1"
    dv = db.execute(q, params).fetchone()
    if not dv:
        return jsonify({"error": "Document version not found"}), 404

    abs_pdf = get_vault().resolve_safe(dv["vault_rel_path"])
    if not abs_p_exists(abs_pdf):
        return jsonify({"error": "Finalized PDF missing from vault"}), 404
    with open(abs_pdf, "rb") as f:
        pdf_bytes = f.read()

    AuditService.record(
        db, "DOCUMENT_DOWNLOADED", actor,
        asset_id=alloc["asset_id"], asset_code=alloc["asset_code"], serial_number=alloc["asset_serial"],
        allocation_id=alloc["id"], alloc_uid=alloc["alloc_uid"], document_uid=doc_uid,
        details={"version": dv["version_label"], "sha256": dv["sha256_hex"]},
    )
    db.commit()
    disp = "attachment" if request.args.get("download") == "1" else "inline"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'{disp}; filename="{doc_uid}_v{dv["version_label"]}.pdf"',
            "X-Content-Type-Options": "nosniff",
            "X-Document-SHA256": dv["sha256_hex"] or "",
        },
    )


def abs_p_exists(p):
    return bool(p and os.path.exists(p))


@ent_bp.route("/api/v1/documents/<doc_uid>/verify-file", methods=["POST"])
@require_enterprise_perm("document.verify")
def v1_verify_uploaded_document(doc_uid):
    db = get_db_conn()
    f = request.files.get("file")
    if not f:
        return jsonify({"error": "PDF file is required"}), 400
    data = f.read()
    if len(data) > 20 * 1024 * 1024:
        return jsonify({"error": "File too large"}), 400
    res = DocumentService.verify_uploaded_file(db, doc_uid, data, g.actor, version_label=request.form.get("version"))
    if not res:
        return jsonify({"error": "Document or version not found"}), 404
    db.commit()
    return jsonify(res)


@ent_bp.route("/verify/<token>", methods=["GET"])
def public_verify_document(token):
    """Minimized unauthenticated public QR verification endpoint (zero PII, live SHA-256 check)."""
    ip = client_ip()
    if not rate_limiter.allow(f"verify:{ip}", 30, 60):
        return jsonify({"error": "Too many verification requests"}), 429

    db = get_db_conn()
    tok_hash = hashlib.sha256((token or "").encode("utf-8")).hexdigest()
    row = db.execute(
        """
        SELECT vt.id AS vt_id, vt.is_active AS tok_active, vt.expires_at_utc,
               dv.version_label, dv.doc_status, dv.vault_rel_path, dv.generated_at_utc, dv.timezone,
               dv.it_approval_uid, dv.emp_ack_uid,
               dh.sha256_hex,
               d.doc_uid, d.status AS doc_master_status,
               a.id AS alloc_id, a.alloc_uid, a.asset_id, a.asset_code, a.asset_serial, a.status AS alloc_status
        FROM verification_tokens vt
        JOIN document_versions dv ON dv.id = vt.document_version_id
        JOIN documents d ON d.id = dv.document_id
        JOIN allocation_transactions a ON a.id = d.allocation_id
        LEFT JOIN document_hashes dh ON dh.document_version_id = dv.id
        WHERE vt.token_hash = ?
        """,
        (tok_hash,),
    ).fetchone()
    if not row:
        return (
            "<!doctype html><html><body style='font-family:sans-serif;padding:40px;background:#F8FAFC;'>"
            "<div style='max-width:520px;margin:0 auto;background:#fff;padding:24px;border-radius:12px;border:1px solid #FECACA;'>"
            "<h2 style='color:#B91C1C;margin-top:0;'>DOCUMENT VERIFICATION: INVALID</h2>"
            "<p>No finalized document matched this verification token.</p></div></body></html>"
        ), 404

    now_utc = utc_now_str()
    abs_pdf = get_vault().resolve_safe(row["vault_rel_path"])
    hash_status = "MISMATCH"
    if abs_p_exists(abs_pdf) and row["sha256_hex"]:
        with open(abs_pdf, "rb") as pf:
            live_hash = hashlib.sha256(pf.read()).hexdigest()
        if hmac.compare_digest(live_hash, row["sha256_hex"]):
            hash_status = "MATCHED"

    overall_valid = (
        bool(row["tok_active"])
        and row["doc_status"] == "FINAL"
        and row["doc_master_status"] == "FINAL"
        and row["alloc_status"] == "FINALIZED"
        and hash_status == "MATCHED"
    )
    overall_lbl = "VALID" if overall_valid else ("REVOKED" if row["alloc_status"] == "REVOKED" or row["doc_master_status"] == "REVOKED" else "INVALID / SUPERSEDED")

    db.execute(
        "UPDATE verification_tokens SET last_verified_at_utc = ?, verify_count = COALESCE(verify_count, 0) + 1 WHERE id = ?",
        (now_utc, row["vt_id"]),
    )
    AuditService.record(
        db,
        "DOCUMENT_VERIFIED",
        {"full_name": "Public QR Verifier", "auth_method": "Verification Token"},
        asset_id=row["asset_id"],
        asset_code=row["asset_code"],
        serial_number=row["asset_serial"],
        allocation_id=row["alloc_id"],
        alloc_uid=row["alloc_uid"],
        document_uid=row["doc_uid"],
        result="SUCCESS" if overall_valid else overall_lbl,
        details={"method": "qr_token", "hash_status": hash_status, "version": row["version_label"]},
    )
    db.commit()

    sha_fp = f"{(row['sha256_hex'] or '')[:12]}...{(row['sha256_hex'] or '')[-8:]}" if row["sha256_hex"] else "—"
    payload = {
        "document_id": row["doc_uid"],
        "status": overall_lbl,
        "asset": row["asset_code"],
        "allocation_status": row["alloc_status"],
        "it_approval": "VALID" if row["it_approval_uid"] else "MISSING",
        "employee_acknowledgement": "VALID" if row["emp_ack_uid"] else "MISSING",
        "document_hash": hash_status,
        "sha256_fingerprint": sha_fp,
        "created": row["generated_at_utc"][:10],
        "version": row["version_label"],
    }
    if request.args.get("format") == "json" or "application/json" in request.headers.get("Accept", ""):
        return jsonify(payload)

    badge_bg = "#D1FAE5" if overall_valid else "#FEE2E2"
    badge_fg = "#047857" if overall_valid else "#B91C1C"
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Document Verification — {_html.escape(row['doc_uid'])}</title></head>
<body style="font-family:'Segoe UI',system-ui,sans-serif;background:#F1F5F9;margin:0;padding:30px;color:#0F172A;">
<div style="max-width:560px;margin:0 auto;background:#fff;border:1px solid #E2E8F0;border-radius:16px;padding:26px;box-shadow:0 12px 32px rgba(15,23,42,.08);">
  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;">
    <h2 style="margin:0;font-size:18px;">DOCUMENT VERIFICATION</h2>
    <span style="padding:5px 12px;border-radius:999px;font-weight:800;font-size:12.5px;background:{badge_bg};color:{badge_fg};">{_html.escape(overall_lbl)}</span>
  </div>
  <div style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;padding:14px;font-size:13.5px;line-height:1.75;">
    <div><strong>Document ID:</strong> {_html.escape(row['doc_uid'])}</div>
    <div><strong>Status:</strong> {_html.escape(overall_lbl)}</div>
    <div><strong>Asset:</strong> {_html.escape(row['asset_code'])}</div>
    <div><strong>Allocation Status:</strong> {_html.escape(row['alloc_status'])}</div>
    <div><strong>IT Approval:</strong> {'VALID' if row['it_approval_uid'] else 'MISSING'}</div>
    <div><strong>Employee Acknowledgement:</strong> {'VALID' if row['emp_ack_uid'] else 'MISSING'}</div>
    <div><strong>Document Hash:</strong> {_html.escape(hash_status)} ({_html.escape(sha_fp)})</div>
    <div><strong>Created:</strong> {_html.escape(row['generated_at_utc'][:10])}</div>
    <div><strong>Version:</strong> {_html.escape(row['version_label'])}</div>
  </div>
  <div style="margin-top:12px;font-size:11.5px;color:#64748B;">
    Data-minimized cryptographic verification view. Personal employee information is omitted from unauthenticated scans.
  </div>
</div></body></html>"""


# ── Audit Dashboard, Immutable Logs & Report Exports ─────────────────────────
@ent_bp.route("/api/v1/audit/dashboard", methods=["GET"])
@require_enterprise_perm("audit.read")
def v1_audit_dashboard():
    db = get_db_conn()
    total_assets = db.execute("SELECT COUNT(*) FROM assets WHERE deleted_at IS NULL").fetchone()[0]
    assigned_assets = db.execute("SELECT COUNT(*) FROM assets WHERE deleted_at IS NULL AND status IN ('In Use','Standby','Temporary','Replacement')").fetchone()[0]
    avail_assets = db.execute("SELECT COUNT(*) FROM assets WHERE deleted_at IS NULL AND status = 'In Stock'").fetchone()[0]
    pending_it = db.execute("SELECT COUNT(*) FROM allocation_transactions WHERE status IN ('PENDING_IT_APPROVAL','PENDING_MANAGER_APPROVAL') AND deleted_at IS NULL").fetchone()[0]
    pending_emp = db.execute("SELECT COUNT(*) FROM allocation_transactions WHERE status = 'PENDING_EMPLOYEE_ACKNOWLEDGEMENT' AND deleted_at IS NULL").fetchone()[0]
    rejected = db.execute("SELECT COUNT(*) FROM allocation_transactions WHERE status IN ('IT_REJECTED','EMPLOYEE_REJECTED') AND deleted_at IS NULL").fetchone()[0]
    finalized = db.execute("SELECT COUNT(*) FROM allocation_transactions WHERE status = 'FINALIZED' AND deleted_at IS NULL").fetchone()[0]
    reassigned = db.execute("SELECT COUNT(*) FROM allocation_transactions WHERE status = 'REASSIGNED' AND deleted_at IS NULL").fetchone()[0]
    returned = db.execute("SELECT COUNT(*) FROM allocation_transactions WHERE status = 'REVOKED' AND deleted_at IS NULL").fetchone()[0]
    corrections = db.execute("SELECT COUNT(*) FROM approval_actions WHERE action_type = 'CORRECTION'").fetchone()[0]
    verifications = db.execute("SELECT COUNT(*) FROM audit_logs WHERE event_type = 'DOCUMENT_VERIFIED'").fetchone()[0]
    audit_events = db.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]

    monthly_rows = db.execute(
        """
        SELECT substr(occurred_at_utc, 1, 7) AS ym,
               SUM(CASE WHEN event_type IN ('IT_APPROVED','MANAGER_APPROVED') THEN 1 ELSE 0 END) AS approved,
               SUM(CASE WHEN event_type IN ('IT_REJECTED','EMPLOYEE_REJECTED') THEN 1 ELSE 0 END) AS rejected,
               SUM(CASE WHEN event_type = 'DOCUMENT_VERIFIED' THEN 1 ELSE 0 END) AS verified
        FROM audit_logs
        GROUP BY ym ORDER BY ym DESC LIMIT 12
        """
    ).fetchall()
    chain_ok, chain_cnt, chain_msg = AuditService.verify_chain(db)

    return jsonify({
        "kpis": {
            "total_assets": total_assets,
            "assigned_assets": assigned_assets,
            "available_assets": avail_assets,
            "pending_it_approvals": pending_it,
            "pending_employee_acks": pending_emp,
            "rejected_allocations": rejected,
            "finalized_allocations": finalized,
            "reassigned_assets": reassigned,
            "returned_assets": returned,
            "correction_requests": corrections,
            "document_verifications": verifications,
            "audit_events": audit_events,
        },
        "monthly_trend": [dict(r) for r in reversed(monthly_rows)],
        "audit_chain": {"valid": chain_ok, "entries": chain_cnt, "message": chain_msg},
    })


@ent_bp.route("/api/v1/audit/logs", methods=["GET"])
@require_enterprise_perm("audit.read")
def v1_audit_logs():
    db = get_db_conn()
    where, params = ["1=1"], []
    for param_k, col_sql in (
        ("event_type", "event_type = ?"),
        ("asset_code", "lower(asset_code) LIKE ?"),
        ("serial_number", "lower(serial_number) LIKE ?"),
        ("alloc_uid", "lower(alloc_uid) LIKE ?"),
        ("approval_uid", "lower(approval_uid) LIKE ?"),
        ("actor", "lower(actor_name) LIKE ?"),
        ("date_from", "occurred_at_utc >= ?"),
        ("date_to", "occurred_at_utc <= ?"),
    ):
        val = (request.args.get(param_k) or "").strip()
        if not val:
            continue
        where.append(col_sql)
        if "LIKE" in col_sql:
            params.append(f"%{val.lower()}%")
        elif param_k == "date_to" and len(val) == 10:
            params.append(f"{val} 23:59:59")
        else:
            params.append(val)

    rows = db.execute(
        f"SELECT * FROM audit_logs WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 300",
        params,
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@ent_bp.route("/api/v1/audit/verify-chain", methods=["GET"])
@require_enterprise_perm("audit.read")
def v1_verify_audit_chain():
    db = get_db_conn()
    ok, count, msg = AuditService.verify_chain(db)
    return jsonify({"valid": ok, "entries": count, "message": msg})


@ent_bp.route("/api/v1/audit/reports/export", methods=["GET", "POST"])
@require_enterprise_perm("audit.export")
def v1_export_audit_report():
    db = get_db_conn()
    params_src = request.get_json(silent=True) or request.args
    fmt = (params_src.get("format") or "csv").strip().lower()
    if fmt not in ("csv", "xlsx", "pdf"):
        return jsonify({"error": "format must be csv, xlsx, or pdf"}), 400

    where, params = ["a.deleted_at IS NULL"], []
    if params_src.get("department"):
        where.append("lower(a.department_snapshot) = lower(?)")
        params.append(params_src["department"].strip())
    if params_src.get("status"):
        where.append("a.status = ?")
        params.append(params_src["status"].strip())
    if params_src.get("date_from"):
        where.append("a.allocation_date >= ?")
        params.append(params_src["date_from"].strip()[:10])
    if params_src.get("date_to"):
        where.append("a.allocation_date <= ?")
        params.append(params_src["date_to"].strip()[:10])

    rows = db.execute(
        f"""
        SELECT a.alloc_uid, a.asset_code, a.asset_serial, a.employee_name_snapshot, a.employee_id_snapshot,
               a.department_snapshot, a.status, a.current_doc_version,
               (SELECT actor_name FROM approval_actions aa WHERE aa.allocation_id = a.id AND aa.decision_status='APPROVED' ORDER BY aa.id DESC LIMIT 1) AS it_approver,
               (SELECT occurred_at_utc FROM approval_actions aa WHERE aa.allocation_id = a.id AND aa.decision_status='APPROVED' ORDER BY aa.id DESC LIMIT 1) AS approval_date,
               (SELECT occurred_at_utc FROM employee_acknowledgements ea WHERE ea.allocation_id = a.id ORDER BY ea.id DESC LIMIT 1) AS ack_date,
               (SELECT doc_uid FROM documents d WHERE d.allocation_id = a.id LIMIT 1) AS doc_uid,
               (SELECT dh.sha256_hex FROM documents d JOIN document_versions dv ON dv.document_id = d.id JOIN document_hashes dh ON dh.document_version_id = dv.id WHERE d.allocation_id = a.id ORDER BY dv.id DESC LIMIT 1) AS sha256_hex
        FROM allocation_transactions a
        WHERE {' AND '.join(where)}
        ORDER BY a.id DESC
        """,
        params,
    ).fetchall()

    yr = datetime.datetime.now(datetime.timezone.utc).year
    cnt = db.execute("SELECT COALESCE(MAX(id), 0) FROM audit_report_exports").fetchone()[0] + 1
    report_uid = f"AUDRPT-{yr}-{cnt:05d}"
    headers = ["Allocation ID", "Asset ID", "Serial Number", "Employee", "Employee ID", "Department", "IT Approver", "Approval Date (UTC)", "Acknowledgement Date (UTC)", "Document ID", "Version", "SHA-256", "Status"]

    if fmt == "csv":
        sio = io.StringIO()
        w = csv.writer(sio)
        w.writerow(["Report ID", report_uid, "Generated By", g.actor["full_name"], "Timestamp UTC", utc_now_str()])
        w.writerow(headers)
        for r in rows:
            w.writerow([_csv_safe(r["alloc_uid"]), _csv_safe(r["asset_code"]), _csv_safe(r["asset_serial"]), _csv_safe(r["employee_name_snapshot"]), _csv_safe(r["employee_id_snapshot"]), _csv_safe(r["department_snapshot"]), _csv_safe(r["it_approver"] or "—"), _csv_safe(r["approval_date"] or "—"), _csv_safe(r["ack_date"] or "—"), _csv_safe(r["doc_uid"] or "—"), _csv_safe(r["current_doc_version"]), _csv_safe(r["sha256_hex"] or "—"), _csv_safe(r["status"])])
        out_bytes = sio.getvalue().encode("utf-8")
        mime = "text/csv"
    elif fmt == "xlsx":
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Audit Report"
        ws.append(["Report ID", report_uid, "Generated By", g.actor["full_name"], "UTC", utc_now_str()])
        ws.append(headers)
        for r in rows:
            ws.append([r["alloc_uid"], r["asset_code"], r["asset_serial"], r["employee_name_snapshot"], r["employee_id_snapshot"], r["department_snapshot"], r["it_approver"] or "-", r["approval_date"] or "-", r["ack_date"] or "-", r["doc_uid"] or "-", r["current_doc_version"], r["sha256_hex"] or "-", r["status"]])
        bio = io.BytesIO()
        wb.save(bio)
        out_bytes = bio.getvalue()
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        pdf = FPDF(orientation="L", unit="mm", format="A4")
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(0, 8, f"Asset Allocation Audit Report - {report_uid}", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 8.5)
        d_s, t_s, tz_s = display_local_ts()
        pdf.cell(0, 5.5, _pdf_safe(f"Generated: {d_s} {t_s} {tz_s} | By: {g.actor['full_name']} ({g.actor['employee_id']}) | Records: {len(rows)}"), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)
        col_w = [28, 28, 26, 36, 28, 32, 28, 36, 32]
        pdf.set_font("Helvetica", "B", 7.5)
        pdf.set_fill_color(226, 232, 240)
        for cw, hd in zip(col_w, ["Allocation", "Asset ID", "Serial", "Employee", "IT Approver", "Ack Date", "Doc Ver", "SHA-256 Prefix", "Status"]):
            pdf.cell(cw, 6, hd, border=1, fill=True)
        pdf.ln()
        pdf.set_font("Helvetica", "", 7)
        for r in rows:
            vals = [r["alloc_uid"], r["asset_code"], r["asset_serial"] or "-", r["employee_name_snapshot"], r["it_approver"] or "-", (r["ack_date"] or "-")[:10], r["current_doc_version"], (r["sha256_hex"] or "-")[:16], r["status"]]
            for cw, v in zip(col_w, vals):
                pdf.cell(cw, 5.5, _pdf_safe(v)[:24], border=1)
            pdf.ln()
        out_bytes = bytes(pdf.output())
        mime = "application/pdf"

    rep_hash = hashlib.sha256(out_bytes).hexdigest()
    now_utc = utc_now_str()
    db.execute(
        "INSERT INTO audit_report_exports (report_uid, generated_by_user_id, generated_by_name, format, filters_json, record_count, sha256_hex, generated_at_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (report_uid, g.actor["user_id"], g.actor["full_name"], fmt, json.dumps(dict(params_src), default=str), len(rows), rep_hash, now_utc),
    )
    AuditService.record(
        db, "AUDIT_REPORT_EXPORTED", g.actor,
        details={"report_uid": report_uid, "format": fmt, "record_count": len(rows), "sha256": rep_hash},
    )
    db.commit()
    return Response(
        out_bytes,
        mimetype=mime,
        headers={"Content-Disposition": f'attachment; filename="{report_uid}.{fmt}"', "X-Content-Type-Options": "nosniff"},
    )


# ── Notifications, System Admin RBAC & Retention Policies ────────────────────
@ent_bp.route("/api/v1/notifications", methods=["GET"])
def v1_get_notifications():
    db = get_db_conn()
    actor = get_actor_context(db)
    if not actor:
        return jsonify({"error": "Authentication required"}), 401
    rows = [
        dict(r)
        for r in db.execute(
            "SELECT notif_uuid, event_type, title, message, action_url, is_read, created_at_utc FROM notifications WHERE recipient_user_id = ? ORDER BY id DESC LIMIT 50",
            (actor["user_id"],),
        ).fetchall()
    ]
    unread = sum(1 for r in rows if not r["is_read"])
    return jsonify({"unread_count": unread, "items": rows})


@ent_bp.route("/api/v1/notifications/read", methods=["POST"])
def v1_mark_notifications_read():
    db = get_db_conn()
    actor = get_actor_context(db)
    if not actor:
        return jsonify({"error": "Authentication required"}), 401
    if not verify_csrf_if_session():
        return jsonify({"error": "CSRF validation failed"}), 403
    data = request.get_json(silent=True) or {}
    nuuid = data.get("notif_uuid")
    now_utc = utc_now_str()
    if nuuid:
        db.execute("UPDATE notifications SET is_read = 1, delivery_status = 'READ', read_at_utc = ? WHERE notif_uuid = ? AND recipient_user_id = ?", (now_utc, nuuid, actor["user_id"]))
    else:
        db.execute("UPDATE notifications SET is_read = 1, delivery_status = 'READ', read_at_utc = ? WHERE recipient_user_id = ? AND is_read = 0", (now_utc, actor["user_id"]))
    db.commit()
    return jsonify({"ok": True})


@ent_bp.route("/api/v1/admin/rbac", methods=["GET"])
@require_enterprise_perm("system.rbac")
def v1_admin_rbac():
    db = get_db_conn()
    roles = [dict(r) for r in db.execute("SELECT id, name, role_key, display_name, description, is_system FROM roles WHERE role_key != '' ORDER BY id").fetchall()]
    perms = [dict(r) for r in db.execute("SELECT id, perm_key, resource, action, description FROM permissions ORDER BY id").fetchall()]
    users = [
        {
            "user_uuid": u["user_uuid"],
            "username": u["username"],
            "employee_id": u["employee_id"],
            "full_name": u["full_name"],
            "email": u["email"],
            "department": u["department"],
            "auth_provider": u["auth_provider"],
            "is_active": bool(u["is_active"]),
            "role_keys": [r["role_key"] for r in db.execute("SELECT r.role_key FROM user_roles ur JOIN roles r ON r.id = ur.role_id WHERE ur.user_id = ?", (u["id"],)).fetchall()],
        }
        for u in db.execute("SELECT * FROM users WHERE deleted_at IS NULL ORDER BY id").fetchall()
    ]
    mappings = [
        dict(r)
        for r in db.execute(
            "SELECT m.id, m.entra_group_id, m.group_name, r.role_key, r.display_name FROM entra_group_mappings m JOIN roles r ON r.id = m.role_id ORDER BY m.id"
        ).fetchall()
    ]
    return jsonify({"roles": roles, "permissions": perms, "users": users, "entra_mappings": mappings})


@ent_bp.route("/api/v1/admin/users/<user_uuid>/roles", methods=["PUT"])
@require_enterprise_perm("system.rbac")
def v1_set_user_roles(user_uuid):
    db = get_db_conn()
    target = db.execute("SELECT * FROM users WHERE user_uuid = ? AND deleted_at IS NULL", (user_uuid,)).fetchone()
    if not target:
        return jsonify({"error": "User not found"}), 404
    data = request.get_json(force=True)
    role_keys = data.get("role_keys") or []
    if not isinstance(role_keys, list) or not role_keys:
        return jsonify({"error": "At least one role_key must be provided"}), 400

    placeholders = ",".join("?" for _ in role_keys)
    found_roles = db.execute(f"SELECT id, role_key, name FROM roles WHERE role_key IN ({placeholders})", role_keys).fetchall()
    if len(found_roles) != len(set(role_keys)):
        return jsonify({"error": "One or more invalid role_keys"}), 400

    now_utc = utc_now_str()
    old_roles = [r["role_key"] for r in db.execute("SELECT r.role_key FROM user_roles ur JOIN roles r ON r.id = ur.role_id WHERE ur.user_id = ?", (target["id"],)).fetchall()]
    db.execute("DELETE FROM user_roles WHERE user_id = ?", (target["id"],))
    for r in found_roles:
        db.execute(
            "INSERT INTO user_roles (user_id, role_id, granted_by, granted_at) VALUES (?, ?, ?, ?)",
            (target["id"], r["id"], g.actor["username"], now_utc),
        )
    primary_legacy = "Admin" if "SYSTEM_ADMIN" in role_keys else found_roles[0]["name"]
    db.execute("UPDATE users SET role = ?, updated_at = ? WHERE id = ?", (primary_legacy, now_utc, target["id"]))

    AuditService.record(
        db, "USER_ROLE_CHANGED", g.actor,
        details={"target_user": target["username"], "target_employee_id": target["employee_id"], "old_roles": old_roles, "new_roles": role_keys},
    )
    db.commit()
    return jsonify({"ok": True, "role_keys": role_keys})


@ent_bp.route("/api/v1/admin/entra-groups", methods=["POST"])
@require_enterprise_perm("system.config")
def v1_add_entra_group():
    db = get_db_conn()
    data = request.get_json(force=True)
    gid = (data.get("entra_group_id") or "").strip()
    gname = (data.get("group_name") or "").strip()
    rkey = (data.get("role_key") or "").strip()
    role = db.execute("SELECT id FROM roles WHERE role_key = ?", (rkey,)).fetchone()
    if not gid or not role:
        return jsonify({"error": "entra_group_id and valid role_key are required"}), 400
    now_utc = utc_now_str()
    db.execute(
        "INSERT OR REPLACE INTO entra_group_mappings (entra_group_id, group_name, role_id, created_at, created_by) VALUES (?, ?, ?, ?, ?)",
        (gid, gname, role["id"], now_utc, g.actor["username"]),
    )
    AuditService.record(db, "PERMISSION_CHANGED", g.actor, details={"entra_group_id": gid, "role_key": rkey})
    db.commit()
    return jsonify({"ok": True})


@ent_bp.route("/api/v1/admin/retention", methods=["GET", "PUT"])
@require_enterprise_perm("system.config")
def v1_retention_policies():
    db = get_db_conn()
    if request.method == "GET":
        return jsonify([dict(r) for r in db.execute("SELECT * FROM retention_policies ORDER BY policy_key").fetchall()])
    data = request.get_json(force=True)
    items = data.get("policies") or []
    now_utc = utc_now_str()
    for it in items:
        pk = (it.get("policy_key") or "").strip()
        days = max(30, int(it.get("retain_days") or 365))
        auto_p = 1 if it.get("allow_auto_purge") else 0
        db.execute(
            "UPDATE retention_policies SET retain_days = ?, allow_auto_purge = ?, updated_at_utc = ?, updated_by = ? WHERE policy_key = ?",
            (days, auto_p, now_utc, g.actor["username"], pk),
        )
    AuditService.record(db, "RETENTION_POLICY_UPDATED", g.actor, details={"count": len(items)})
    db.commit()
    return jsonify({"ok": True})
