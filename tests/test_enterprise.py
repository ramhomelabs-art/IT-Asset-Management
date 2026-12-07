"""Comprehensive enterprise workflow, security, RBAC, IDOR, SHA-256, QR, concurrency & rollback tests."""
import base64
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
import uuid
from unittest.mock import patch

from PIL import Image
from werkzeug.security import generate_password_hash


def _sample_png_data_uri():
    img = Image.new("RGBA", (180, 50), (0, 0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


class EnterpriseWorkflowTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._td.name, "test_enterprise.db")
        self.vault_dir = os.path.join(self._td.name, "vault")
        os.environ["IT_DB_PATH"] = self.db_path
        os.environ["IT_VAULT_DIR"] = self.vault_dir
        os.environ["IT_BACKUP_DIR"] = os.path.join(self._td.name, "backups")
        os.environ["IT_UPLOAD_DIR"] = os.path.join(self._td.name, "uploads")
        os.environ["IT_VAULT_KEY"] = "test-enterprise-vault-key-32-bytes!"
        os.environ["IT_ALLOW_SELF_APPROVAL"] = "0"

        import app as m
        self.m = m
        self.m.DB_PATH = self.db_path
        self.m.init_db()

        with self.m.app.app_context():
            db = self.m.get_db()
            now = "2026-12-03 09:00:00"
            role_ids = {r["role_key"]: r["id"] for r in db.execute("SELECT id, role_key FROM roles WHERE role_key != ''").fetchall()}

            def make_user(uname, full_name, emp_id, dept, role_key, legacy_name):
                cur = db.execute(
                    """
                    INSERT INTO users (user_uuid, username, login_id, email, full_name, employee_id, department, password_hash, role, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (str(uuid.uuid4()), uname, uname, f"{uname}@corp.example", full_name, emp_id, dept, generate_password_hash("Pass@123"), legacy_name, now, now),
                )
                uid = cur.lastrowid
                db.execute("INSERT INTO user_roles (user_id, role_id, granted_by, granted_at) VALUES (?, ?, 'test', ?)", (uid, role_ids[role_key], now))
                return uid

            self.u_asset_admin = make_user("assetadmin1", "Alice Admin", "EMP-10001", "IT Asset Ops", "IT_ASSET_ADMIN", "IT Asset Administrator")
            self.u_it_eng1 = make_user("iteng1", "John Doe", "12345", "IT Engineering", "IT_ENGINEERING", "IT Engineering")
            self.u_it_eng2 = make_user("iteng2", "Bob Engineer", "12346", "IT Engineering", "IT_ENGINEERING", "IT Engineering")
            self.u_emp1 = make_user("emp_jane", "Jane Doe", "67890", "Finance", "EMPLOYEE", "Employee")
            self.u_emp2 = make_user("emp_mark", "Mark Roe", "67891", "Sales", "EMPLOYEE", "Employee")
            self.u_auditor = make_user("auditor1", "Vera Auditor", "99001", "Internal Audit", "AUDITOR", "Auditor / Read Only")
            self.u_sysadmin = make_user("sysadmin1", "Sam SysAdmin", "00002", "InfoSec", "SYSTEM_ADMIN", "System Administrator")

            # Seed two clean test assets
            self.asset1_uuid = str(uuid.uuid4())
            self.asset2_uuid = str(uuid.uuid4())
            for aid, auuid, sn in (("MK-LT-002341", self.asset1_uuid, "PF4XYZ111"), ("MK-LT-002342", self.asset2_uuid, "PF4XYZ222")):
                db.execute(
                    "INSERT INTO assets (asset_uuid, asset_id, category, make, model, make_model, serial_number, status, site, location, created_by, updated_at) VALUES (?, ?, 'Laptop', 'Lenovo', 'ThinkPad T14', 'Lenovo ThinkPad T14', ?, 'In Stock', 'Bidadi - Plant', 'IT Store', 'assetadmin1', ?)",
                    (auuid, aid, sn, now),
                )
            db.commit()

    def tearDown(self):
        self._td.cleanup()

    def _login_client(self, username):
        c = self.m.app.test_client()
        r = c.post("/api/auth/login", json={"username": username, "password": "Pass@123"})
        self.assertEqual(r.status_code, 200, r.data)
        me = c.get("/api/v1/auth/me").get_json()
        return c, me["csrf_token"]

    def _create_and_submit(self, c_admin, csrf_admin, asset_uuid, emp_uname="emp_jane"):
        r = c_admin.post(
            "/api/v1/allocations",
            headers={"X-CSRF-Token": csrf_admin, "Idempotency-Key": str(uuid.uuid4())},
            json={
                "asset_uuid": asset_uuid,
                "employee_username": emp_uname,
                "condition_grade": "NEW",
                "accessories": [{"item_name": "Laptop", "is_included": True}, {"item_name": "Power Adapter", "is_included": True}],
                "submit_immediately": True,
            },
        )
        self.assertEqual(r.status_code, 201, r.data)
        return r.get_json()

    def test_01_full_e2e_workflow_pdf_hash_and_qr(self):
        c_adm, csrf_adm = self._login_client("assetadmin1")
        c_eng, csrf_eng = self._login_client("iteng1")
        c_emp, csrf_emp = self._login_client("emp_jane")

        created = self._create_and_submit(c_adm, csrf_adm, self.asset1_uuid, "emp_jane")
        alloc_uid = created["alloc_uid"]
        self.assertEqual(created["status"], "PENDING_IT_APPROVAL")

        # IT Engineer approves with optional single-use visual signature
        r_app = c_eng.post(
            f"/api/v1/allocations/{alloc_uid}/approve",
            headers={"X-CSRF-Token": csrf_eng, "Idempotency-Key": "idem-app-1"},
            json={
                "expected_version": created["lock_version"],
                "confirm_checklist": True,
                "comments": "Serial PF4XYZ111 verified",
                "optional_signature_b64": _sample_png_data_uri(),
            },
        )
        self.assertEqual(r_app.status_code, 200, r_app.data)
        app_d = r_app.get_json()
        self.assertEqual(app_d["status"], "PENDING_EMPLOYEE_ACKNOWLEDGEMENT")

        # Idempotent replay returns exact cached response without double approval
        r_app_replay = c_eng.post(
            f"/api/v1/allocations/{alloc_uid}/approve",
            headers={"X-CSRF-Token": csrf_eng, "Idempotency-Key": "idem-app-1"},
            json={"expected_version": created["lock_version"], "confirm_checklist": True},
        )
        self.assertEqual(r_app_replay.status_code, 200)
        self.assertEqual(r_app_replay.get_json()["approval_uid"], app_d["approval_uid"])

        # Employee views and accepts asset -> FINALIZED + PDF + SHA-256 + QR
        c_emp.post(f"/api/v1/allocations/{alloc_uid}/view", headers={"X-CSRF-Token": csrf_emp})
        r_ack = c_emp.post(
            f"/api/v1/allocations/{alloc_uid}/acknowledge",
            headers={"X-CSRF-Token": csrf_emp, "Idempotency-Key": "idem-ack-1"},
            json={
                "expected_version": app_d["lock_version"],
                "decision": "ACCEPTED",
                "terms_accepted": True,
                "comments": "Received in good condition",
            },
        )
        self.assertEqual(r_ack.status_code, 200, r_ack.data)
        ack_d = r_ack.get_json()
        self.assertEqual(ack_d["status"], "FINALIZED")
        doc_uid = ack_d["document"]["doc_uid"]
        expected_sha = ack_d["document"]["sha256_hex"]
        verify_tok = ack_d["document"]["verification_token"]

        # Download final PDF and verify exact bit-for-bit SHA-256
        pdf_resp = c_emp.get(f"/api/v1/documents/{doc_uid}/download?download=1")
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(hashlib.sha256(pdf_resp.data).hexdigest(), expected_sha)

        # Uploaded PDF matches
        r_ver_ok = c_adm.post(
            f"/api/v1/documents/{doc_uid}/verify-file",
            headers={"X-CSRF-Token": csrf_adm},
            data={"file": (io.BytesIO(pdf_resp.data), "final.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_ver_ok.status_code, 200)
        self.assertTrue(r_ver_ok.get_json()["matched"])

        # 1-byte tampered PDF fails
        tampered = bytearray(pdf_resp.data)
        tampered[20] ^= 0xFF
        r_ver_bad = c_adm.post(
            f"/api/v1/documents/{doc_uid}/verify-file",
            headers={"X-CSRF-Token": csrf_adm},
            data={"file": (io.BytesIO(bytes(tampered)), "tampered.pdf")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_ver_bad.status_code, 200)
        self.assertFalse(r_ver_bad.get_json()["matched"])
        self.assertEqual(r_ver_bad.get_json()["status"], "TAMPERED_OR_MISMATCH")

        # Public QR verification leaks zero PII (no employee name/email/IP)
        pub = self.m.app.test_client()
        qr_res = pub.get(f"/verify/{verify_tok}?format=json")
        self.assertEqual(qr_res.status_code, 200)
        qd = qr_res.get_json()
        self.assertEqual(qd["status"], "VALID")
        self.assertEqual(qd["document_hash"], "MATCHED")
        self.assertNotIn("Jane", json.dumps(qd))
        self.assertNotIn("@corp.example", json.dumps(qd))

        # Invalid verification token returns 404
        self.assertEqual(pub.get("/verify/nonexistent-token-xyz").status_code, 404)

    def test_02_rbac_escalation_idor_sod_and_csrf(self):
        c_adm, csrf_adm = self._login_client("assetadmin1")
        c_emp2, csrf_emp2 = self._login_client("emp_mark")
        c_aud, csrf_aud = self._login_client("auditor1")

        # Missing CSRF token rejected
        r_no_csrf = c_adm.post("/api/v1/allocations", json={"asset_uuid": self.asset1_uuid})
        self.assertEqual(r_no_csrf.status_code, 403)

        created = self._create_and_submit(c_adm, csrf_adm, self.asset1_uuid, "emp_jane")
        alloc_uid = created["alloc_uid"]

        # Employee B cannot view Employee A's allocation (IDOR/BOLA)
        self.assertEqual(c_emp2.get(f"/api/v1/allocations/{alloc_uid}").status_code, 403)
        self.assertEqual(c_emp2.get(f"/api/v1/documents/{alloc_uid}/download?preview=1").status_code, 403)

        # Employee & Auditor cannot approve
        self.assertEqual(
            c_emp2.post(f"/api/v1/allocations/{alloc_uid}/approve", headers={"X-CSRF-Token": csrf_emp2}, json={"expected_version": 2, "confirm_checklist": True}).status_code,
            403,
        )
        self.assertEqual(
            c_aud.post(f"/api/v1/allocations/{alloc_uid}/approve", headers={"X-CSRF-Token": csrf_aud}, json={"expected_version": 2, "confirm_checklist": True}).status_code,
            403,
        )

        # Segregation of Duties: Asset Admin cannot approve even if checking role escalation
        self.assertEqual(
            c_adm.post(f"/api/v1/allocations/{alloc_uid}/approve", headers={"X-CSRF-Token": csrf_adm}, json={"expected_version": 2, "confirm_checklist": True}).status_code,
            403,
        )

        # Duplicate active allocation on same asset blocked
        r_dup = c_adm.post(
            "/api/v1/allocations",
            headers={"X-CSRF-Token": csrf_adm},
            json={"asset_uuid": self.asset1_uuid, "employee_username": "emp_mark", "condition_grade": "NEW"},
        )
        self.assertEqual(r_dup.status_code, 409)

        # Employee B cannot acknowledge Employee A's asset after IT approval
        c_eng, csrf_eng = self._login_client("iteng1")
        r_app = c_eng.post(
            f"/api/v1/allocations/{alloc_uid}/approve",
            headers={"X-CSRF-Token": csrf_eng},
            json={"expected_version": created["lock_version"], "confirm_checklist": True},
        ).get_json()
        r_other_ack = c_emp2.post(
            f"/api/v1/allocations/{alloc_uid}/acknowledge",
            headers={"X-CSRF-Token": csrf_emp2},
            json={"expected_version": r_app["lock_version"], "decision": "ACCEPTED", "terms_accepted": True},
        )
        self.assertEqual(r_other_ack.status_code, 403)

    def test_03_concurrency_optimistic_lock_and_duplicate_ack(self):
        c_adm, csrf_adm = self._login_client("assetadmin1")
        c_eng1, csrf_eng1 = self._login_client("iteng1")
        c_eng2, csrf_eng2 = self._login_client("iteng2")

        created = self._create_and_submit(c_adm, csrf_adm, self.asset2_uuid, "emp_jane")
        alloc_uid = created["alloc_uid"]
        stale_ver = created["lock_version"]

        r1 = c_eng1.post(f"/api/v1/allocations/{alloc_uid}/approve", headers={"X-CSRF-Token": csrf_eng1}, json={"expected_version": stale_ver, "confirm_checklist": True})
        self.assertEqual(r1.status_code, 200)

        # Engineer 2 attempts to approve with stale version -> 409 Conflict
        r2 = c_eng2.post(f"/api/v1/allocations/{alloc_uid}/approve", headers={"X-CSRF-Token": csrf_eng2}, json={"expected_version": stale_ver, "confirm_checklist": True})
        self.assertEqual(r2.status_code, 409)

        # Employee accepts, then tries duplicate ack / IT tries approve after finalization -> 409
        c_emp, csrf_emp = self._login_client("emp_jane")
        lv = r1.get_json()["lock_version"]
        self.assertEqual(c_emp.post(f"/api/v1/allocations/{alloc_uid}/acknowledge", headers={"X-CSRF-Token": csrf_emp}, json={"expected_version": lv, "decision": "ACCEPTED", "terms_accepted": True}).status_code, 200)
        self.assertEqual(c_emp.post(f"/api/v1/allocations/{alloc_uid}/acknowledge", headers={"X-CSRF-Token": csrf_emp}, json={"expected_version": lv + 2, "decision": "ACCEPTED", "terms_accepted": True}).status_code, 409)
        self.assertEqual(c_eng1.post(f"/api/v1/allocations/{alloc_uid}/approve", headers={"X-CSRF-Token": csrf_eng1}, json={"expected_version": lv + 2, "confirm_checklist": True}).status_code, 409)

    def test_04_correction_versioning_reassignment_and_return(self):
        c_adm, csrf_adm = self._login_client("assetadmin1")
        c_eng, csrf_eng = self._login_client("iteng1")
        c_emp1, csrf_emp1 = self._login_client("emp_jane")
        c_emp2, csrf_emp2 = self._login_client("emp_mark")

        created = self._create_and_submit(c_adm, csrf_adm, self.asset1_uuid, "emp_jane")
        alloc_uid = created["alloc_uid"]

        # IT Engineering rejects due to wrong serial -> preserves rejection history
        r_rej = c_eng.post(
            f"/api/v1/allocations/{alloc_uid}/reject",
            headers={"X-CSRF-Token": csrf_eng},
            json={"expected_version": created["lock_version"], "reason": "Serial mismatch"},
        )
        self.assertEqual(r_rej.status_code, 200)
        self.assertEqual(r_rej.get_json()["status"], "IT_REJECTED")

        # Asset Admin creates Version 1.1 with updated serial -> re-approved & finalized
        r_ver = c_adm.post(
            f"/api/v1/allocations/{alloc_uid}/new-version",
            headers={"X-CSRF-Token": csrf_adm},
            json={"expected_version": r_rej.get_json()["lock_version"], "reason": "Corrected physical serial", "serial_number": "PF4FIXED99", "submit_immediately": True},
        )
        self.assertEqual(r_ver.status_code, 200)
        self.assertEqual(r_ver.get_json()["version"], "1.1")

        r_app = c_eng.post(f"/api/v1/allocations/{alloc_uid}/approve", headers={"X-CSRF-Token": csrf_eng}, json={"expected_version": r_ver.get_json()["lock_version"], "confirm_checklist": True}).get_json()
        r_ack = c_emp1.post(f"/api/v1/allocations/{alloc_uid}/acknowledge", headers={"X-CSRF-Token": csrf_emp1}, json={"expected_version": r_app["lock_version"], "decision": "ACCEPTED", "terms_accepted": True}).get_json()
        self.assertEqual(r_ack["status"], "FINALIZED")

        # Reassign Assignment #1 -> Assignment #2; Assignment #1 stays preserved!
        r_reas = c_adm.post(
            f"/api/v1/allocations/{alloc_uid}/reassign",
            headers={"X-CSRF-Token": csrf_adm},
            json={"expected_version": r_ack["lock_version"], "new_employee_user_uuid": "emp_mark", "reason": "Role change", "submit_immediately": True},
        )
        self.assertEqual(r_reas.status_code, 200)
        alloc2_uid = r_reas.get_json()["new_alloc_uid"]
        self.assertEqual(c_adm.get(f"/api/v1/allocations/{alloc_uid}").get_json()["allocation"]["status"], "REASSIGNED")

        # Complete Assignment #2 & then return/revoke asset back to In Stock
        det2 = c_adm.get(f"/api/v1/allocations/{alloc2_uid}").get_json()["allocation"]
        r_app2 = c_eng.post(f"/api/v1/allocations/{alloc2_uid}/approve", headers={"X-CSRF-Token": csrf_eng}, json={"expected_version": det2["lock_version"], "confirm_checklist": True}).get_json()
        r_ack2 = c_emp2.post(f"/api/v1/allocations/{alloc2_uid}/acknowledge", headers={"X-CSRF-Token": csrf_emp2}, json={"expected_version": r_app2["lock_version"], "decision": "ACCEPTED", "terms_accepted": True}).get_json()
        r_ret = c_eng.post(f"/api/v1/allocations/{alloc2_uid}/return", headers={"X-CSRF-Token": csrf_eng}, json={"expected_version": r_ack2["lock_version"], "condition_grade": "GOOD", "target_asset_status": "AVAILABLE"})
        self.assertEqual(r_ret.status_code, 200)
        self.assertEqual(r_ret.get_json()["asset_status"], "In Stock")

    def test_05_immutable_audit_triggers_hash_chain_and_rollback(self):
        c_adm, csrf_adm = self._login_client("assetadmin1")
        c_eng, csrf_eng = self._login_client("iteng1")
        c_emp, csrf_emp = self._login_client("emp_jane")
        c_aud, _ = self._login_client("auditor1")

        # Verify DB triggers block UPDATE and DELETE on audit_logs
        conn = sqlite3.connect(self.db_path)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE audit_logs SET result = 'TAMPERED' WHERE id = 1")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM audit_logs WHERE id = 1")
        finally:
            conn.close()

        # Hash chain valid
        ch = c_aud.get("/api/v1/audit/verify-chain").get_json()
        self.assertTrue(ch["valid"])
        self.assertGreater(ch["entries"], 0)

        # Atomic rollback when PDF generation fails during finalization
        created = self._create_and_submit(c_adm, csrf_adm, self.asset2_uuid, "emp_jane")
        alloc_uid = created["alloc_uid"]
        r_app = c_eng.post(f"/api/v1/allocations/{alloc_uid}/approve", headers={"X-CSRF-Token": csrf_eng}, json={"expected_version": created["lock_version"], "confirm_checklist": True}).get_json()
        with patch("itam.services.workflow.DocumentService.generate_and_finalize_document", side_effect=RuntimeError("PDF engine crashed")):
            r_fail = c_emp.post(
                f"/api/v1/allocations/{alloc_uid}/acknowledge",
                headers={"X-CSRF-Token": csrf_emp},
                json={"expected_version": r_app["lock_version"], "decision": "ACCEPTED", "terms_accepted": True},
            )
            self.assertEqual(r_fail.status_code, 500)
        # Allocation MUST remain safely in PENDING_EMPLOYEE_ACKNOWLEDGEMENT
        st_after = c_adm.get(f"/api/v1/allocations/{alloc_uid}").get_json()["allocation"]["status"]
        self.assertEqual(st_after, "PENDING_EMPLOYEE_ACKNOWLEDGEMENT")


if __name__ == "__main__":
    unittest.main()
