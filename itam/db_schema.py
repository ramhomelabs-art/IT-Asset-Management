"""Normalized enterprise database schema, RBAC permissions matrix, and append-only audit triggers."""
import datetime
import sqlite3
import uuid

ENTERPRISE_ROLES = [
    ("SYSTEM_ADMIN", "System Administrator", "System config, user/role assignment, SSO mapping, security & retention", 1),
    ("IT_ASSET_ADMIN", "IT Asset Administrator", "Create/edit assets, allocate, initiate approvals, reassign & manage lifecycle", 1),
    ("IT_ENGINEERING", "IT Engineering", "Review allocations, verify serials/handover, approve, reject or request correction", 1),
    ("EMPLOYEE", "Employee", "View own assigned assets, review handover checklist & accept/reject allocations", 1),
    ("MANAGER_APPROVER", "Manager / Approver", "Department review & policy-gated manager sign-off on allocations", 1),
    ("AUDITOR", "Auditor / Read Only", "Read-only search of history, approvals, immutable logs, hash & QR verification", 1),
]

ENTERPRISE_PERMISSIONS = [
    ("asset.create", "assets", "create", "Register new IT asset"),
    ("asset.read", "assets", "read", "View IT asset catalog"),
    ("asset.update", "assets", "update", "Edit IT asset metadata"),
    ("asset.return", "assets", "return", "Process IT asset return inspection"),
    ("allocation.create", "allocations", "create", "Create draft/allocated assignment"),
    ("allocation.read", "allocations", "read", "View allocation transactions"),
    ("allocation.initiate", "allocations", "initiate", "Submit allocation for IT Engineering approval"),
    ("allocation.reassign", "allocations", "reassign", "Reassign finalized asset to new employee"),
    ("allocation.revoke", "allocations", "revoke", "Revoke finalized allocation"),
    ("approval.it.review", "approvals", "it_review", "Review pending IT Engineering approval queue"),
    ("approval.it.decide", "approvals", "it_decide", "Approve, reject, or request correction on allocation"),
    ("approval.manager.decide", "approvals", "manager_decide", "Manager approval sign-off"),
    ("ack.own.read", "acknowledgements", "read_own", "View own assigned assets & pending acknowledgements"),
    ("ack.own.decide", "acknowledgements", "decide_own", "Accept or reject own pending asset allocation"),
    ("document.read", "documents", "read", "View/download authorized allotment documents"),
    ("document.verify", "documents", "verify", "Verify document hash & QR authenticity"),
    ("audit.read", "audit", "read", "Search immutable audit logs & verify hash chain"),
    ("audit.export", "audit", "export", "Generate & download audited compliance reports"),
    ("system.config", "system", "config", "Manage system settings, retention & SSO"),
    ("system.rbac", "system", "rbac", "Manage enterprise roles, permissions & users"),
]

ROLE_PERM_MATRIX = {
    "SYSTEM_ADMIN": {
        "system.config", "system.rbac", "audit.read", "document.verify", "asset.read",
    },
    "IT_ASSET_ADMIN": {
        "asset.create", "asset.read", "asset.update", "asset.return",
        "allocation.create", "allocation.read", "allocation.initiate",
        "allocation.reassign", "allocation.revoke",
        "document.read", "document.verify", "audit.read", "audit.export",
    },
    "IT_ENGINEERING": {
        "asset.read", "asset.return",
        "allocation.read", "approval.it.review", "approval.it.decide",
        "document.read", "document.verify",
    },
    "EMPLOYEE": {
        "ack.own.read", "ack.own.decide", "document.read",
    },
    "MANAGER_APPROVER": {
        "asset.read", "allocation.read", "approval.manager.decide",
        "ack.own.read", "ack.own.decide", "document.read", "document.verify",
    },
    "AUDITOR": {
        "asset.read", "allocation.read", "document.read", "document.verify",
        "audit.read", "audit.export",
    },
}

# Sync into legacy page_key permissions so existing UI sidebar stays consistent
LEGACY_PAGE_ROLE_MAP = {
    "IT Asset Administrator": {"read": {"dashboard", "assets", "storage", "standby", "audit", "movement", "scrap", "handover", "maintenance", "approvals", "history"}, "write": {"assets", "storage", "standby", "audit", "movement", "scrap", "handover", "maintenance"}},
    "IT Engineering": {"read": {"dashboard", "assets", "storage", "standby", "audit", "maintenance", "approvals"}, "write": {"audit", "maintenance"}, "approve": {"approvals"}},
    "Employee": {"read": {"my-assets"}},
    "Manager / Approver": {"read": {"dashboard", "assets", "my-assets", "approvals"}, "approve": {"approvals"}},
    "Auditor / Read Only": {"read": {"dashboard", "assets", "storage", "standby", "audit", "movement", "scrap", "handover", "maintenance", "approvals", "history"}},
    "System Administrator": {"read": {"dashboard", "settings", "rbac", "history", "approvals"}, "write": {"settings", "rbac"}},
}


def _ensure_col(cur, table, col, col_def):
    cols = [r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()]
    if col not in cols:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")


def init_enterprise_schema(conn):
    """Apply idempotent normalized enterprise schema, triggers, and RBAC seed on SQLite."""
    cur = conn.cursor()
    cur.execute("PRAGMA foreign_keys = ON")

    # Extend existing users & assets tables safely
    _ensure_col(cur, "users", "user_uuid", "TEXT DEFAULT ''")
    _ensure_col(cur, "users", "employee_id", "TEXT DEFAULT ''")
    _ensure_col(cur, "users", "department", "TEXT DEFAULT 'IT Operations'")
    _ensure_col(cur, "users", "job_title", "TEXT DEFAULT ''")
    _ensure_col(cur, "users", "manager_user_id", "INTEGER REFERENCES users(id)")
    _ensure_col(cur, "users", "entra_oid", "TEXT DEFAULT ''")
    _ensure_col(cur, "users", "auth_provider", "TEXT DEFAULT 'local'")
    _ensure_col(cur, "users", "is_active", "INTEGER NOT NULL DEFAULT 1")
    _ensure_col(cur, "users", "updated_at", "TEXT DEFAULT ''")
    _ensure_col(cur, "users", "deleted_at", "TEXT DEFAULT NULL")

    _ensure_col(cur, "roles", "role_key", "TEXT DEFAULT ''")
    _ensure_col(cur, "roles", "display_name", "TEXT DEFAULT ''")
    _ensure_col(cur, "roles", "updated_at", "TEXT DEFAULT ''")

    _ensure_col(cur, "assets", "asset_uuid", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "service_tag", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "hostname", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "mac_address", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "imei", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "cost_center", "TEXT DEFAULT ''")
    _ensure_col(cur, "assets", "assigned_user_id", "INTEGER REFERENCES users(id)")
    _ensure_col(cur, "assets", "current_allocation_id", "INTEGER")
    _ensure_col(cur, "assets", "lock_version", "INTEGER NOT NULL DEFAULT 1")
    _ensure_col(cur, "assets", "deleted_at", "TEXT DEFAULT NULL")

    # Backfill UUIDs & employee IDs for existing rows
    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    for u in cur.execute("SELECT id, user_uuid, employee_id FROM users").fetchall():
        if not u["user_uuid"] or not u["employee_id"]:
            cur.execute(
                "UPDATE users SET user_uuid = ?, employee_id = ?, updated_at = COALESCE(NULLIF(updated_at,''), ?) WHERE id = ?",
                (u["user_uuid"] or str(uuid.uuid4()), u["employee_id"] or f"EMP-{u['id']:05d}", now_utc, u["id"]),
            )
    for a in cur.execute("SELECT id, asset_uuid FROM assets").fetchall():
        if not a["asset_uuid"]:
            cur.execute("UPDATE assets SET asset_uuid = ? WHERE id = ?", (str(uuid.uuid4()), a["id"]))

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            migration_id TEXT PRIMARY KEY,
            applied_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS permissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            perm_key TEXT UNIQUE NOT NULL,
            resource TEXT NOT NULL,
            action TEXT NOT NULL,
            description TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS role_permissions_v2 (
            role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
            permission_id INTEGER NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            PRIMARY KEY (role_id, permission_id)
        );

        CREATE TABLE IF NOT EXISTS user_roles (
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
            granted_by TEXT DEFAULT 'system',
            granted_at TEXT NOT NULL,
            PRIMARY KEY (user_id, role_id)
        );

        CREATE TABLE IF NOT EXISTS entra_group_mappings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            entra_group_id TEXT UNIQUE NOT NULL,
            group_name TEXT DEFAULT '',
            role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL,
            created_by TEXT DEFAULT 'system'
        );

        CREATE TABLE IF NOT EXISTS asset_categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_uuid TEXT UNIQUE NOT NULL,
            code TEXT UNIQUE NOT NULL,
            name TEXT UNIQUE NOT NULL,
            is_accessory INTEGER NOT NULL DEFAULT 0,
            required_fields_json TEXT DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted_at TEXT DEFAULT NULL
        );

        CREATE TABLE IF NOT EXISTS asset_locations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            location_uuid TEXT UNIQUE NOT NULL,
            site TEXT NOT NULL,
            name TEXT NOT NULL,
            locker_code TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deleted_at TEXT DEFAULT NULL,
            UNIQUE(site, name, locker_code)
        );

        CREATE TABLE IF NOT EXISTS allocation_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alloc_uid TEXT UNIQUE NOT NULL,
            alloc_uuid TEXT UNIQUE NOT NULL,
            asset_id INTEGER NOT NULL REFERENCES assets(id),
            asset_code TEXT NOT NULL,
            asset_serial TEXT DEFAULT '',
            employee_user_id INTEGER NOT NULL REFERENCES users(id),
            employee_id_snapshot TEXT NOT NULL,
            employee_name_snapshot TEXT NOT NULL,
            employee_email_snapshot TEXT DEFAULT '',
            department_snapshot TEXT DEFAULT '',
            cost_center TEXT DEFAULT '',
            manager_user_id INTEGER REFERENCES users(id),
            initiated_by_user_id INTEGER NOT NULL REFERENCES users(id),
            allocation_type TEXT NOT NULL DEFAULT 'Permanent',
            manager_approval_required INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'DRAFT',
            current_doc_version TEXT NOT NULL DEFAULT '1.0',
            lock_version INTEGER NOT NULL DEFAULT 1,
            allocation_date TEXT NOT NULL,
            expected_return_date TEXT DEFAULT '',
            finalized_at_utc TEXT DEFAULT '',
            revoked_at_utc TEXT DEFAULT '',
            reassigned_at_utc TEXT DEFAULT '',
            terms_version TEXT NOT NULL DEFAULT 'ITDOC01-V4',
            remarks TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            updated_by TEXT NOT NULL,
            deleted_at TEXT DEFAULT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_alloc_asset ON allocation_transactions(asset_id);
        CREATE INDEX IF NOT EXISTS idx_alloc_emp ON allocation_transactions(employee_user_id);
        CREATE INDEX IF NOT EXISTS idx_alloc_status ON allocation_transactions(status);
        CREATE UNIQUE INDEX IF NOT EXISTS uq_alloc_active_per_asset
            ON allocation_transactions(asset_id)
            WHERE status IN (
                'DRAFT', 'ALLOCATED', 'PENDING_MANAGER_APPROVAL', 'MANAGER_APPROVED',
                'PENDING_IT_APPROVAL', 'IT_APPROVED', 'CORRECTION_REQUIRED',
                'PENDING_EMPLOYEE_ACKNOWLEDGEMENT', 'EMPLOYEE_ACCEPTED', 'FINALIZED'
            ) AND deleted_at IS NULL;

        CREATE TABLE IF NOT EXISTS allocation_version_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            version_uuid TEXT UNIQUE NOT NULL,
            allocation_id INTEGER NOT NULL REFERENCES allocation_transactions(id),
            version_label TEXT NOT NULL,
            change_type TEXT NOT NULL,
            changed_by_user_id INTEGER NOT NULL REFERENCES users(id),
            changed_by_name TEXT NOT NULL,
            field_name TEXT DEFAULT '',
            old_value TEXT DEFAULT '',
            new_value TEXT DEFAULT '',
            reason TEXT DEFAULT '',
            approver_name TEXT DEFAULT '',
            approval_cycle_uid TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS asset_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            assignment_uuid TEXT UNIQUE NOT NULL,
            asset_id INTEGER NOT NULL REFERENCES assets(id),
            allocation_id INTEGER UNIQUE NOT NULL REFERENCES allocation_transactions(id),
            employee_user_id INTEGER NOT NULL REFERENCES users(id),
            employee_name TEXT NOT NULL,
            assigned_from TEXT NOT NULL,
            assigned_to TEXT DEFAULT '',
            is_current INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS approval_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            request_uuid TEXT UNIQUE NOT NULL,
            allocation_id INTEGER NOT NULL REFERENCES allocation_transactions(id),
            doc_version TEXT NOT NULL,
            stage TEXT NOT NULL DEFAULT 'IT_ENGINEERING',
            assigned_role_key TEXT NOT NULL DEFAULT 'IT_ENGINEERING',
            status TEXT NOT NULL DEFAULT 'PENDING',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            created_by TEXT NOT NULL,
            UNIQUE(allocation_id, doc_version, stage)
        );

        CREATE TABLE IF NOT EXISTS approval_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            approval_uid TEXT UNIQUE NOT NULL,
            approval_uuid TEXT UNIQUE NOT NULL,
            approval_request_id INTEGER NOT NULL REFERENCES approval_requests(id),
            allocation_id INTEGER NOT NULL REFERENCES allocation_transactions(id),
            doc_version TEXT NOT NULL,
            actor_user_id INTEGER NOT NULL REFERENCES users(id),
            employee_id TEXT NOT NULL,
            actor_name TEXT NOT NULL,
            corporate_email TEXT DEFAULT '',
            actor_role TEXT NOT NULL,
            department TEXT DEFAULT '',
            action_type TEXT NOT NULL,
            decision_status TEXT NOT NULL,
            reason_code TEXT DEFAULT '',
            comments TEXT DEFAULT '',
            auth_method TEXT NOT NULL,
            session_ref TEXT DEFAULT '',
            ip_address TEXT DEFAULT '',
            device_info TEXT DEFAULT '',
            timezone TEXT NOT NULL DEFAULT 'IST',
            occurred_at_utc TEXT NOT NULL,
            optional_sig_vault_ref TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE(approval_request_id, action_type)
        );

        CREATE TABLE IF NOT EXISTS employee_acknowledgements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ack_uid TEXT UNIQUE NOT NULL,
            ack_uuid TEXT UNIQUE NOT NULL,
            allocation_id INTEGER NOT NULL REFERENCES allocation_transactions(id),
            doc_version TEXT NOT NULL,
            employee_user_id INTEGER NOT NULL REFERENCES users(id),
            employee_id TEXT NOT NULL,
            employee_name TEXT NOT NULL,
            corporate_email TEXT DEFAULT '',
            department TEXT DEFAULT '',
            decision TEXT NOT NULL,
            reason_code TEXT DEFAULT '',
            comments TEXT DEFAULT '',
            terms_accepted INTEGER NOT NULL DEFAULT 0,
            auth_method TEXT NOT NULL,
            session_ref TEXT DEFAULT '',
            ip_address TEXT DEFAULT '',
            device_info TEXT DEFAULT '',
            timezone TEXT NOT NULL DEFAULT 'IST',
            occurred_at_utc TEXT NOT NULL,
            optional_sig_vault_ref TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE(allocation_id, doc_version)
        );

        CREATE TABLE IF NOT EXISTS asset_condition_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            condition_uuid TEXT UNIQUE NOT NULL,
            asset_id INTEGER NOT NULL REFERENCES assets(id),
            allocation_id INTEGER REFERENCES allocation_transactions(id),
            stage TEXT NOT NULL DEFAULT 'HANDOVER',
            condition_grade TEXT NOT NULL DEFAULT 'GOOD',
            notes TEXT DEFAULT '',
            missing_items TEXT DEFAULT '',
            damage_notes TEXT DEFAULT '',
            recorded_by_user_id INTEGER NOT NULL REFERENCES users(id),
            recorded_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS asset_accessories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            allocation_id INTEGER NOT NULL REFERENCES allocation_transactions(id),
            doc_version TEXT NOT NULL,
            item_name TEXT NOT NULL,
            is_included INTEGER NOT NULL DEFAULT 1,
            serial_or_qty TEXT DEFAULT '1',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS handover_evidence_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            file_uuid TEXT UNIQUE NOT NULL,
            allocation_id INTEGER NOT NULL REFERENCES allocation_transactions(id),
            photo_category TEXT NOT NULL DEFAULT 'front',
            vault_rel_path TEXT NOT NULL,
            sha256_hex TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            uploaded_by_user_id INTEGER NOT NULL REFERENCES users(id),
            uploaded_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS asset_reassignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reassignment_uuid TEXT UNIQUE NOT NULL,
            asset_id INTEGER NOT NULL REFERENCES assets(id),
            from_allocation_id INTEGER NOT NULL REFERENCES allocation_transactions(id),
            to_allocation_id INTEGER NOT NULL REFERENCES allocation_transactions(id),
            reason TEXT DEFAULT '',
            reassigned_by_user_id INTEGER NOT NULL REFERENCES users(id),
            created_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_uid TEXT UNIQUE NOT NULL,
            doc_uuid TEXT UNIQUE NOT NULL,
            allocation_id INTEGER UNIQUE NOT NULL REFERENCES allocation_transactions(id),
            asset_id INTEGER NOT NULL REFERENCES assets(id),
            employee_user_id INTEGER NOT NULL REFERENCES users(id),
            current_version TEXT NOT NULL DEFAULT '1.0',
            status TEXT NOT NULL DEFAULT 'DRAFT',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            created_by TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS document_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_version_uuid TEXT UNIQUE NOT NULL,
            document_id INTEGER NOT NULL REFERENCES documents(id),
            version_label TEXT NOT NULL,
            doc_status TEXT NOT NULL DEFAULT 'FINAL',
            vault_rel_path TEXT NOT NULL,
            generated_by_user_id INTEGER NOT NULL REFERENCES users(id),
            generated_by_name TEXT NOT NULL,
            generated_at_utc TEXT NOT NULL,
            timezone TEXT NOT NULL DEFAULT 'IST',
            it_approval_uid TEXT DEFAULT '',
            emp_ack_uid TEXT DEFAULT '',
            pki_signed INTEGER NOT NULL DEFAULT 0,
            pki_cert_subject TEXT DEFAULT '',
            pki_tsa_time TEXT DEFAULT '',
            UNIQUE(document_id, version_label)
        );

        CREATE TABLE IF NOT EXISTS document_hashes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_version_id INTEGER UNIQUE NOT NULL REFERENCES document_versions(id),
            algorithm TEXT NOT NULL DEFAULT 'SHA-256',
            sha256_hex TEXT NOT NULL,
            file_size_bytes INTEGER NOT NULL,
            computed_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS verification_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_hash TEXT UNIQUE NOT NULL,
            document_version_id INTEGER NOT NULL REFERENCES document_versions(id),
            is_active INTEGER NOT NULL DEFAULT 1,
            expires_at_utc TEXT DEFAULT NULL,
            created_at_utc TEXT NOT NULL,
            last_verified_at_utc TEXT DEFAULT '',
            verify_count INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            audit_uid TEXT UNIQUE NOT NULL,
            event_type TEXT NOT NULL,
            actor_user_id INTEGER REFERENCES users(id),
            actor_employee_id TEXT DEFAULT '',
            actor_name TEXT NOT NULL,
            actor_role TEXT DEFAULT '',
            asset_id INTEGER REFERENCES assets(id),
            asset_code TEXT DEFAULT '',
            serial_number TEXT DEFAULT '',
            allocation_id INTEGER REFERENCES allocation_transactions(id),
            alloc_uid TEXT DEFAULT '',
            approval_uid TEXT DEFAULT '',
            document_uid TEXT DEFAULT '',
            occurred_at_utc TEXT NOT NULL,
            timezone TEXT NOT NULL DEFAULT 'IST',
            ip_address TEXT DEFAULT '',
            user_agent TEXT DEFAULT '',
            auth_method TEXT DEFAULT '',
            session_ref TEXT DEFAULT '',
            result TEXT NOT NULL DEFAULT 'SUCCESS',
            details_json TEXT DEFAULT '{}',
            prev_entry_hash TEXT NOT NULL,
            entry_hash TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_audit_event ON audit_logs(event_type);
        CREATE INDEX IF NOT EXISTS idx_audit_alloc ON audit_logs(allocation_id);
        CREATE INDEX IF NOT EXISTS idx_audit_asset ON audit_logs(asset_id);
        CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_logs(occurred_at_utc);

        CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update
        BEFORE UPDATE ON audit_logs
        BEGIN
            SELECT RAISE(ABORT, 'audit_logs are strictly append-only and immutable');
        END;

        CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete
        BEFORE DELETE ON audit_logs
        BEGIN
            SELECT RAISE(ABORT, 'audit_logs cannot be deleted');
        END;

        CREATE TABLE IF NOT EXISTS security_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            occurred_at_utc TEXT NOT NULL,
            event_type TEXT NOT NULL,
            actor_identifier TEXT DEFAULT '',
            ip_address TEXT DEFAULT '',
            user_agent TEXT DEFAULT '',
            outcome TEXT NOT NULL,
            detail TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            notif_uuid TEXT UNIQUE NOT NULL,
            recipient_user_id INTEGER NOT NULL REFERENCES users(id),
            allocation_id INTEGER REFERENCES allocation_transactions(id),
            event_type TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            action_url TEXT DEFAULT '',
            channel TEXT NOT NULL DEFAULT 'in_app',
            delivery_status TEXT NOT NULL DEFAULT 'UNREAD',
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at_utc TEXT NOT NULL,
            read_at_utc TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            comment_uuid TEXT UNIQUE NOT NULL,
            allocation_id INTEGER NOT NULL REFERENCES allocation_transactions(id),
            author_user_id INTEGER NOT NULL REFERENCES users(id),
            author_name TEXT NOT NULL,
            author_role TEXT NOT NULL,
            stage TEXT DEFAULT '',
            body TEXT NOT NULL,
            created_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS idempotency_keys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            idem_key TEXT NOT NULL,
            user_id INTEGER NOT NULL REFERENCES users(id),
            endpoint TEXT NOT NULL,
            response_status INTEGER NOT NULL,
            response_json TEXT NOT NULL,
            created_at_utc TEXT NOT NULL,
            UNIQUE(idem_key, user_id, endpoint)
        );

        CREATE TABLE IF NOT EXISTS audit_report_exports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_uid TEXT UNIQUE NOT NULL,
            generated_by_user_id INTEGER NOT NULL REFERENCES users(id),
            generated_by_name TEXT NOT NULL,
            format TEXT NOT NULL,
            filters_json TEXT NOT NULL,
            record_count INTEGER NOT NULL,
            sha256_hex TEXT NOT NULL,
            generated_at_utc TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS retention_policies (
            policy_key TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            retain_days INTEGER NOT NULL,
            allow_auto_purge INTEGER NOT NULL DEFAULT 0,
            notes TEXT DEFAULT '',
            updated_at_utc TEXT NOT NULL,
            updated_by TEXT NOT NULL
        );
        """
    )

    _seed_enterprise_rbac(cur, now_utc)
    _seed_retention_defaults(cur, now_utc)
    cur.execute(
        "INSERT OR IGNORE INTO schema_migrations (migration_id, applied_at_utc) VALUES ('2026_12_03_enterprise_v1', ?)",
        (now_utc,),
    )


def _seed_enterprise_rbac(cur, now_utc):
    for role_key, display_name, desc, is_sys in ENTERPRISE_ROLES:
        row = cur.execute("SELECT id FROM roles WHERE name = ? OR role_key = ?", (display_name, role_key)).fetchone()
        if row:
            cur.execute(
                "UPDATE roles SET role_key = ?, display_name = ?, description = ?, updated_at = ? WHERE id = ?",
                (role_key, display_name, desc, now_utc, row["id"]),
            )
        else:
            cur.execute(
                "INSERT INTO roles (name, role_key, display_name, description, is_system, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (display_name, role_key, display_name, desc, is_sys, now_utc, now_utc),
            )

    # Ensure legacy role rows map cleanly
    cur.execute("UPDATE roles SET role_key = 'SYSTEM_ADMIN', display_name = 'Admin' WHERE name = 'Admin' AND COALESCE(role_key, '') = ''")
    cur.execute("UPDATE roles SET role_key = 'IT_ASSET_ADMIN', display_name = 'User' WHERE name = 'User' AND COALESCE(role_key, '') = ''")
    cur.execute("UPDATE roles SET role_key = 'AUDITOR', display_name = 'Viewer' WHERE name = 'Viewer' AND COALESCE(role_key, '') = ''")

    for perm_key, res, act, desc in ENTERPRISE_PERMISSIONS:
        cur.execute(
            "INSERT OR IGNORE INTO permissions (perm_key, resource, action, description, created_at) VALUES (?, ?, ?, ?, ?)",
            (perm_key, res, act, desc, now_utc),
        )

    perm_id_map = {r["perm_key"]: r["id"] for r in cur.execute("SELECT id, perm_key FROM permissions").fetchall()}
    role_id_map = {r["role_key"]: r["id"] for r in cur.execute("SELECT id, role_key FROM roles WHERE role_key != ''").fetchall()}

    for rkey, pkeys in ROLE_PERM_MATRIX.items():
        rid = role_id_map.get(rkey)
        if not rid:
            continue
        for pk in pkeys:
            pid = perm_id_map.get(pk)
            if pid:
                cur.execute(
                    "INSERT OR IGNORE INTO role_permissions_v2 (role_id, permission_id, created_at) VALUES (?, ?, ?)",
                    (rid, pid, now_utc),
                )

    # Sync legacy role_permissions matrix so UI sidebar tabs align seamlessly
    all_legacy_pages = [
        "dashboard", "assets", "storage", "standby", "audit", "movement",
        "scrap", "handover", "maintenance", "approvals", "history", "settings", "rbac",
    ]
    for rname, spec in LEGACY_PAGE_ROLE_MAP.items():
        for pk in all_legacy_pages:
            r = 1 if pk in spec.get("read", set()) else 0
            w = 1 if pk in spec.get("write", set()) else 0
            a = 1 if pk in spec.get("approve", set()) else 0
            cur.execute(
                "INSERT OR IGNORE INTO role_permissions (role_name, page_key, can_read, can_write, can_delete, can_approve) VALUES (?, ?, ?, ?, 0, ?)",
                (rname, pk, r, w, a),
            )

    # Backfill user_roles for existing users lacking explicit mappings
    name_to_id = {r["name"]: r["id"] for r in cur.execute("SELECT id, name FROM roles").fetchall()}
    for u in cur.execute("SELECT id, role FROM users WHERE deleted_at IS NULL").fetchall():
        has_any = cur.execute("SELECT 1 FROM user_roles WHERE user_id = ? LIMIT 1", (u["id"],)).fetchone()
        if not has_any:
            target_rname = u["role"]
            if target_rname == "Admin":
                # Give Admin System Admin + IT Asset Admin (never self-approving IT Engineering unless assigned separately)
                for rk in ("SYSTEM_ADMIN", "IT_ASSET_ADMIN"):
                    if rk in role_id_map:
                        cur.execute(
                            "INSERT OR IGNORE INTO user_roles (user_id, role_id, granted_by, granted_at) VALUES (?, ?, 'migration', ?)",
                            (u["id"], role_id_map[rk], now_utc),
                        )
            elif target_rname == "User":
                rid = role_id_map.get("IT_ASSET_ADMIN")
                if rid:
                    cur.execute(
                        "INSERT OR IGNORE INTO user_roles (user_id, role_id, granted_by, granted_at) VALUES (?, ?, 'migration', ?)",
                        (u["id"], rid, now_utc),
                    )
            elif target_rname == "Viewer":
                rid = role_id_map.get("AUDITOR")
                if rid:
                    cur.execute(
                        "INSERT OR IGNORE INTO user_roles (user_id, role_id, granted_by, granted_at) VALUES (?, ?, 'migration', ?)",
                        (u["id"], rid, now_utc),
                    )
            elif target_rname in name_to_id:
                cur.execute(
                    "INSERT OR IGNORE INTO user_roles (user_id, role_id, granted_by, granted_at) VALUES (?, ?, 'migration', ?)",
                    (u["id"], name_to_id[target_rname], now_utc),
                )


def _seed_retention_defaults(cur, now_utc):
    defaults = [
        ("audit_logs", "Immutable Audit Logs", 2555, 0, "Append-only business & approval evidence (7 years)"),
        ("finalized_documents", "Finalized Allotment PDFs & Hashes", 2555, 0, "Cryptographically hashed PDFs & acknowledgements (7 years)"),
        ("rejected_allocations", "Rejected & Cancelled Allocations", 1825, 0, "Retained rejection reasons and audit trail (5 years)"),
        ("security_logs", "Security & Authentication Logs", 730, 0, "SSO/CSRF/RBAC denial and login telemetry (2 years)"),
    ]
    for pk, dn, days, auto_p, notes in defaults:
        cur.execute(
            "INSERT OR IGNORE INTO retention_policies (policy_key, display_name, retain_days, allow_auto_purge, notes, updated_at_utc, updated_by) VALUES (?, ?, ?, ?, ?, ?, 'system')",
            (pk, dn, days, auto_p, notes, now_utc),
        )
