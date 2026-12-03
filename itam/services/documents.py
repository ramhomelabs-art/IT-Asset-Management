"""Enterprise Allotment PDF generation, post-generation SHA-256 integrity, QR verification, and optional PKI hook."""
import datetime
import hashlib
import hmac
import io
import os
import secrets
import tempfile
import uuid

import qrcode
from fpdf import FPDF

from config import get_config
from itam.security import get_vault
from itam.services.audit import AuditService, display_local_ts, utc_now_str


def _pdf_safe(txt):
    s = str(txt if txt is not None else "")
    for a, b in (("\u2014", "-"), ("\u2013", "-"), ("\u2022", "*"), ("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2713", "[OK]")):
        s = s.replace(a, b)
    return s.encode("latin-1", "replace").decode("latin-1")


def _fmt_utc_to_display(utc_str, tz_label="IST"):
    if not utc_str:
        d, t, tz = display_local_ts()
        return d, t, tz
    try:
        dt_utc = datetime.datetime.strptime(utc_str[:19], "%Y-%m-%d %H:%M:%S")
        # Convert UTC to +05:30 if IST configured, else format UTC cleanly
        if tz_label.upper() == "IST":
            dt_loc = dt_utc + datetime.timedelta(hours=5, minutes=30)
        else:
            dt_loc = dt_utc
        return dt_loc.strftime("%d-%b-%Y"), dt_loc.strftime("%H:%M:%S"), tz_label
    except Exception:
        return utc_str[:10], utc_str[11:19], tz_label


class PKINotConfiguredError(RuntimeError):
    """Raised when formal PKCS#7/PAdES certificate signing is requested without configured enterprise CA/HSM."""


class DigitalSignatureProvider:
    """Optional enterprise cryptographic PAdES/PKCS#7 signing interface (never faked when unconfigured)."""

    @staticmethod
    def sign_pdf_pki(pdf_bytes, settings):
        provider = (settings.get("pki_provider") or "").strip()
        if not provider or provider == "none":
            return pdf_bytes, {"pki_signed": 0, "pki_cert_subject": "", "pki_tsa_time": ""}
        raise PKINotConfiguredError(
            f"Enterprise PKI provider '{provider}' requires HSM/PKCS#11 certificate and TSA configuration"
        )


class DocumentService:
    """Generates versioned Allotment PDFs, computes post-render SHA-256 digests, and issues opaque QR tokens."""

    @staticmethod
    def build_verify_url(token, base_url=""):
        cfg = get_config()
        root = (base_url or cfg.PUBLIC_BASE_URL or "http://127.0.0.1:8080").rstrip("/")
        return f"{root}/verify/{token}"

    @staticmethod
    def _make_qr_png_bytes(url):
        qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=6, border=2)
        qr.add_data(url)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    @staticmethod
    def _render_pdf_bytes(
        alloc,
        asset,
        brand,
        accessories,
        condition_rec,
        it_action,
        mgr_action,
        emp_ack,
        doc_uid,
        version_label,
        doc_status,
        qr_png_bytes,
        verify_url,
        it_sig_png=None,
        emp_sig_png=None,
    ):
        cfg = get_config()
        tz = cfg.TIMEZONE_LABEL
        gen_d, gen_t, gen_tz = display_local_ts()

        pdf = FPDF(orientation="P", unit="mm", format="A4")
        pdf.set_auto_page_break(auto=True, margin=12)
        pdf.add_page()
        pdf.set_margins(12, 10, 12)

        # Header
        brand_name = _pdf_safe(brand.get("brand_name") or "Herman Miller IT")
        brand_code = _pdf_safe(brand.get("brand_code") or "HM")[:4]
        pdf.set_fill_color(15, 23, 42)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(14, 10, brand_code, border=0, align="C", fill=True)
        pdf.set_text_color(15, 23, 42)
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(78, 10, f"  {brand_name}", border=0, align="L")
        pdf.set_font("Helvetica", "B", 15)
        pdf.cell(0, 10, "IT ASSET ALLOTMENT FORM", border=0, align="R", new_x="LMARGIN", new_y="NEXT")

        pdf.set_draw_color(37, 99, 235)
        pdf.set_line_width(0.6)
        pdf.line(12, pdf.get_y() + 1, 198, pdf.get_y() + 1)
        pdf.ln(3)

        # Document metadata bar (usable width = 186mm)
        pdf.set_fill_color(241, 245, 249)
        pdf.set_draw_color(203, 213, 225)
        pdf.set_line_width(0.25)
        pdf.set_font("Helvetica", "B", 7.4)
        pdf.cell(44, 6, f"Document ID: {doc_uid}", border=1, fill=True)
        pdf.cell(42, 6, f"Allocation: {alloc['alloc_uid']}", border=1, fill=True)
        pdf.cell(21, 6, f"Version: {version_label}", border=1, fill=True)
        pdf.cell(23, 6, f"Status: {doc_status}", border=1, fill=True)
        pdf.cell(56, 6, f"Generated: {gen_d} {gen_t} {gen_tz}", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2.5)

        if doc_status != "FINAL":
            pdf.set_fill_color(254, 243, 199)
            pdf.set_text_color(146, 64, 14)
            pdf.set_font("Helvetica", "B", 8.5)
            pdf.cell(0, 6, f"WATERMARK: {doc_status} PREVIEW - NOT AN EXECUTED FINAL RECORD", border=1, align="C", fill=True, new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(15, 23, 42)
            pdf.ln(2)

        def section_title(title):
            pdf.set_fill_color(30, 41, 59)
            pdf.set_text_color(255, 255, 255)
            pdf.set_font("Helvetica", "B", 9)
            pdf.cell(0, 6, f"  {_pdf_safe(title)}", border=0, fill=True, new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(15, 23, 42)

        def kv_row(k1, v1, k2, v2):
            pdf.set_font("Helvetica", "B", 8)
            pdf.set_fill_color(248, 250, 252)
            pdf.cell(34, 5.8, _pdf_safe(k1), border=1, fill=True)
            pdf.set_font("Helvetica", "", 8)
            pdf.cell(59, 5.8, _pdf_safe(v1)[:38], border=1)
            pdf.set_font("Helvetica", "B", 8)
            pdf.cell(34, 5.8, _pdf_safe(k2), border=1, fill=True)
            pdf.set_font("Helvetica", "", 8)
            pdf.cell(59, 5.8, _pdf_safe(v2)[:38], border=1, new_x="LMARGIN", new_y="NEXT")

        # Employee Details
        section_title("1. EMPLOYEE & ALLOCATION DETAILS")
        kv_row("Employee Name", alloc["employee_name_snapshot"], "Employee ID", alloc["employee_id_snapshot"])
        kv_row("Corporate Email", alloc.get("employee_email_snapshot") or "-", "Department", alloc.get("department_snapshot") or "-")
        kv_row("Cost Center", alloc.get("cost_center") or asset.get("cost_center") or "-", "Allocation Type", alloc.get("allocation_type") or "Permanent")
        kv_row("Allocation Date", alloc.get("allocation_date") or "-", "Expected Return", alloc.get("expected_return_date") or "N/A")
        pdf.ln(2)

        # Asset Details
        section_title("2. ASSET SPECIFICATIONS & CONDITION")
        kv_row("Asset ID", asset.get("asset_id") or "", "Asset Type", asset.get("category") or "")
        kv_row("Manufacturer", asset.get("make") or "-", "Model", asset.get("model") or asset.get("make_model") or "-")
        kv_row("Serial Number", asset.get("serial_number") or "-", "Service Tag", asset.get("service_tag") or "-")
        kv_row("Hostname", asset.get("hostname") or "-", "MAC / IMEI", (asset.get("mac_address") or asset.get("imei") or "-"))
        kv_row("Site / Location", f"{asset.get('site') or ''} / {asset.get('location') or ''}".strip(" /"), "Handover Condition", (condition_rec or {}).get("condition_grade") or asset.get("condition") or "GOOD")
        kv_row("Purchase Date", asset.get("purchase_date") or "-", "Warranty Expiry", asset.get("warranty_end") or "-")
        pdf.ln(2)

        # Handover Checklist & Accessories
        section_title("3. PHYSICAL HANDOVER CHECKLIST & ACCESSORIES")
        if accessories:
            pdf.set_font("Helvetica", "", 8)
            items_txt = ", ".join(
                f"[{'X' if a.get('is_included') else ' '}] {_pdf_safe(a['item_name'])} (Qty:{a.get('serial_or_qty') or '1'})"
                for a in accessories
            )
            pdf.multi_cell(0, 5.2, items_txt, border=1)
        else:
            pdf.set_font("Helvetica", "", 8)
            pdf.cell(0, 5.5, _pdf_safe(asset.get("accessories") or "Standard device package"), border=1, new_x="LMARGIN", new_y="NEXT")
        if condition_rec and condition_rec.get("notes"):
            pdf.set_font("Helvetica", "I", 7.8)
            pdf.multi_cell(0, 4.8, _pdf_safe(f"Inspection Notes: {condition_rec['notes']}"), border=1)
        pdf.ln(2)

        # Terms & Conditions
        section_title("4. EMPLOYEE IT ASSET POLICY & TERMS SUMMARY")
        pdf.set_font("Helvetica", "", 7.4)
        terms = (
            f"1. The allocated IT asset remains the property of {brand_name} and is issued strictly for authorized business use.\n"
            "2. The employee shall protect the asset from physical damage, unauthorized software installation, or data loss.\n"
            "3. Upon separation, role change, or IT request, the asset and all listed accessories must be returned in working condition.\n"
            "4. Never format, encrypt with personal keys, or transfer company-issued SIMs/hardware without written IT clearance."
        )
        pdf.multi_cell(0, 3.9, _pdf_safe(terms), border=1)
        pdf.ln(2.5)

        # Two Distinct Electronic Sign-Off Sections
        section_title("5. AUTHORIZED ELECTRONIC APPROVAL & ACKNOWLEDGEMENT EVIDENCE")
        y_start = pdf.get_y()
        col_w = 91
        gap = 4
        left_x = 12
        right_x = left_x + col_w + gap

        def render_signoff_box(x, y, heading, status_lbl, lines, sig_bytes=None):
            pdf.set_xy(x, y)
            pdf.set_fill_color(239, 246, 255)
            pdf.set_font("Helvetica", "B", 8.5)
            pdf.cell(col_w, 5.5, _pdf_safe(heading), border=1, fill=True)
            pdf.set_xy(x, y + 5.5)
            pdf.set_text_color(4, 120, 87) if "APPROVED" in status_lbl or "ACKNOWLEDGED" in status_lbl else pdf.set_text_color(185, 28, 28)
            pdf.set_font("Helvetica", "B", 8)
            pdf.cell(col_w, 5, f"  [OK] {_pdf_safe(status_lbl)}", border="LR")
            pdf.set_text_color(15, 23, 42)
            cur_y = y + 10.5
            pdf.set_font("Helvetica", "", 7.6)
            for lbl, val in lines:
                pdf.set_xy(x + 2, cur_y)
                pdf.cell(col_w - 4, 4.1, _pdf_safe(f"{lbl}: {val}")[:52], border=0)
                cur_y += 4.1
            if sig_bytes:
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                    tf.write(sig_bytes)
                    tmp_p = tf.name
                try:
                    pdf.set_xy(x + 2, cur_y + 1)
                    pdf.set_font("Helvetica", "I", 6.8)
                    pdf.cell(28, 4, "Optional visual sign:", border=0)
                    pdf.image(tmp_p, x=x + 32, y=cur_y, h=9)
                finally:
                    try:
                        os.remove(tmp_p)
                    except OSError:
                        pass
                cur_y += 11
            else:
                cur_y += 3
            box_h = max(46, cur_y - y + 2)
            pdf.rect(x, y, col_w, box_h)
            return box_h

        it_lines = [("Status", "Pending IT Engineering Sign-Off")]
        it_status = "PENDING"
        if it_action:
            it_d, it_t, it_tz = _fmt_utc_to_display(it_action["occurred_at_utc"], it_action.get("timezone") or tz)
            it_status = "ELECTRONICALLY APPROVED" if it_action["decision_status"] == "APPROVED" else it_action["decision_status"]
            it_lines = [
                ("Name", it_action["actor_name"]),
                ("Employee ID", it_action["employee_id"]),
                ("Role", it_action["actor_role"]),
                ("Approval ID", it_action["approval_uid"]),
                ("Date / Time", f"{it_d} {it_t} {it_tz}"),
                ("Authentication", it_action["auth_method"]),
                ("Document Version", version_label),
            ]
        elif mgr_action:
            it_lines.append(("Manager Review", f"{mgr_action['decision_status']} ({mgr_action['approval_uid']})"))

        emp_lines = [("Status", "Pending Employee Acknowledgement")]
        emp_status = "PENDING"
        if emp_ack:
            em_d, em_t, em_tz = _fmt_utc_to_display(emp_ack["occurred_at_utc"], emp_ack.get("timezone") or tz)
            emp_status = "ELECTRONICALLY ACKNOWLEDGED" if emp_ack["decision"] == "ACCEPTED" else emp_ack["decision"]
            emp_lines = [
                ("Name", emp_ack["employee_name"]),
                ("Employee ID", emp_ack["employee_id"]),
                ("Department", emp_ack.get("department") or alloc.get("department_snapshot") or "-"),
                ("Acknowledgement ID", emp_ack["ack_uid"]),
                ("Date / Time", f"{em_d} {em_t} {em_tz}"),
                ("Authentication", emp_ack["auth_method"]),
                ("Document Version", version_label),
            ]

        h1 = render_signoff_box(left_x, y_start, "SECTION 1: IT ENGINEERING SIGN-OFF", it_status, it_lines, sig_bytes=it_sig_png)
        h2 = render_signoff_box(right_x, y_start, "SECTION 2: EMPLOYEE ACKNOWLEDGEMENT", emp_status, emp_lines, sig_bytes=emp_sig_png)
        pdf.set_y(y_start + max(h1, h2) + 3)

        # Verification & QR Footer
        section_title("6. DOCUMENT INTEGRITY & QR VERIFICATION")
        vy = pdf.get_y()
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as qf:
            qf.write(qr_png_bytes)
            qr_tmp = qf.name
        try:
            pdf.rect(12, vy, 186, 28)
            pdf.image(qr_tmp, x=15, y=vy + 2, w=24, h=24)
            pdf.set_xy(42, vy + 3)
            pdf.set_font("Helvetica", "B", 8)
            pdf.cell(150, 4.5, f"Document ID: {doc_uid}   |   Version: {version_label}   |   Generated: {gen_d} {gen_t} {gen_tz}")
            pdf.set_xy(42, vy + 8.5)
            pdf.set_font("Helvetica", "", 7.5)
            pdf.cell(150, 4.2, "SHA-256 Policy: Cryptographic SHA-256 digest of this exact finalized PDF binary is registered")
            pdf.set_xy(42, vy + 12.8)
            pdf.cell(150, 4.2, "in the Document Integrity Ledger immediately upon finalization (zero PII stored in QR code).")
            pdf.set_xy(42, vy + 17.5)
            pdf.set_font("Helvetica", "B", 7.3)
            pdf.set_text_color(37, 99, 235)
            pdf.cell(150, 4.2, _pdf_safe(f"Verify online: {verify_url}"))
            pdf.set_text_color(15, 23, 42)
        finally:
            try:
                os.remove(qr_tmp)
            except OSError:
                pass

        return bytes(pdf.output())

    @staticmethod
    def generate_and_finalize_document(db, allocation_id, actor, is_final=True, base_url=""):
        """Render final PDF, embed zero-PII QR, compute post-render SHA-256, lock in vault, and record audit."""
        alloc = db.execute("SELECT * FROM allocation_transactions WHERE id = ?", (allocation_id,)).fetchone()
        if not alloc:
            raise ValueError("Allocation transaction not found")
        alloc_d = dict(alloc)
        asset = dict(db.execute("SELECT * FROM assets WHERE id = ?", (alloc_d["asset_id"],)).fetchone())
        brand = {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM app_settings").fetchall()}
        accessories = [
            dict(r)
            for r in db.execute(
                "SELECT * FROM asset_accessories WHERE allocation_id = ? AND doc_version = ? ORDER BY id",
                (allocation_id, alloc_d["current_doc_version"]),
            ).fetchall()
        ]
        cond_row = db.execute(
            "SELECT * FROM asset_condition_records WHERE allocation_id = ? ORDER BY id DESC LIMIT 1",
            (allocation_id,),
        ).fetchone()
        cond_d = dict(cond_row) if cond_row else None

        it_row = db.execute(
            """
            SELECT aa.* FROM approval_actions aa
            JOIN approval_requests ar ON ar.id = aa.approval_request_id
            WHERE aa.allocation_id = ? AND aa.doc_version = ? AND ar.stage = 'IT_ENGINEERING' AND aa.decision_status = 'APPROVED'
            ORDER BY aa.id DESC LIMIT 1
            """,
            (allocation_id, alloc_d["current_doc_version"]),
        ).fetchone()
        it_d = dict(it_row) if it_row else None

        mgr_row = db.execute(
            """
            SELECT aa.* FROM approval_actions aa
            JOIN approval_requests ar ON ar.id = aa.approval_request_id
            WHERE aa.allocation_id = ? AND aa.doc_version = ? AND ar.stage = 'MANAGER'
            ORDER BY aa.id DESC LIMIT 1
            """,
            (allocation_id, alloc_d["current_doc_version"]),
        ).fetchone()
        mgr_d = dict(mgr_row) if mgr_row else None

        emp_row = db.execute(
            "SELECT * FROM employee_acknowledgements WHERE allocation_id = ? AND doc_version = ? AND decision = 'ACCEPTED' ORDER BY id DESC LIMIT 1",
            (allocation_id, alloc_d["current_doc_version"]),
        ).fetchone()
        emp_d = dict(emp_row) if emp_row else None

        vault = get_vault()
        it_sig_png = vault.load_encrypted_signature(it_d["optional_sig_vault_ref"]) if it_d and it_d.get("optional_sig_vault_ref") else None
        emp_sig_png = vault.load_encrypted_signature(emp_d["optional_sig_vault_ref"]) if emp_d and emp_d.get("optional_sig_vault_ref") else None

        now_utc = utc_now_str()
        doc_row = db.execute("SELECT * FROM documents WHERE allocation_id = ?", (allocation_id,)).fetchone()
        if not doc_row:
            doc_uid = alloc_d["alloc_uid"]  # Consistent AAF-YYYY-NNNNNN
            doc_uuid = str(uuid.uuid4())
            cur = db.execute(
                """
                INSERT INTO documents (doc_uid, doc_uuid, allocation_id, asset_id, employee_user_id, current_version, status, created_at, updated_at, created_by)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (doc_uid, doc_uuid, allocation_id, alloc_d["asset_id"], alloc_d["employee_user_id"], alloc_d["current_doc_version"], "FINAL" if is_final else "DRAFT", now_utc, now_utc, actor["username"]),
            )
            doc_id = cur.lastrowid
        else:
            doc_id = doc_row["id"]
            doc_uid = doc_row["doc_uid"]

        plain_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(plain_token.encode("utf-8")).hexdigest()
        verify_url = DocumentService.build_verify_url(plain_token, base_url=base_url)
        qr_png = DocumentService._make_qr_png_bytes(verify_url)

        pdf_bytes = DocumentService._render_pdf_bytes(
            alloc=alloc_d,
            asset=asset,
            brand=brand,
            accessories=accessories,
            condition_rec=cond_d,
            it_action=it_d,
            mgr_action=mgr_d,
            emp_ack=emp_d,
            doc_uid=doc_uid,
            version_label=alloc_d["current_doc_version"],
            doc_status="FINAL" if is_final else "DRAFT",
            qr_png_bytes=qr_png,
            verify_url=verify_url,
            it_sig_png=it_sig_png,
            emp_sig_png=emp_sig_png,
        )

        # Optional enterprise PKI signing hook (only when configured)
        pdf_bytes, pki_meta = DigitalSignatureProvider.sign_pdf_pki(pdf_bytes, brand)

        if not is_final:
            return {"pdf_bytes": pdf_bytes, "doc_uid": doc_uid, "version_label": alloc_d["current_doc_version"]}

        # Calculate SHA-256 strictly AFTER final PDF generation
        sha256_hex = hashlib.sha256(pdf_bytes).hexdigest()
        vault_rel_path = vault.write_immutable_pdf(doc_uid, alloc_d["current_doc_version"], pdf_bytes)

        cfg = get_config()
        # Mark any older versions SUPERSEDED before inserting FINAL version
        db.execute("UPDATE document_versions SET doc_status = 'SUPERSEDED' WHERE document_id = ? AND doc_status = 'FINAL'", (doc_id,))

        dv_uuid = str(uuid.uuid4())
        dv_cur = db.execute(
            """
            INSERT INTO document_versions (
                doc_version_uuid, document_id, version_label, doc_status, vault_rel_path,
                generated_by_user_id, generated_by_name, generated_at_utc, timezone,
                it_approval_uid, emp_ack_uid, pki_signed, pki_cert_subject, pki_tsa_time
            ) VALUES (?, ?, ?, 'FINAL', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                dv_uuid, doc_id, alloc_d["current_doc_version"], vault_rel_path,
                actor["user_id"], actor["full_name"], now_utc, cfg.TIMEZONE_LABEL,
                it_d["approval_uid"] if it_d else "", emp_d["ack_uid"] if emp_d else "",
                pki_meta["pki_signed"], pki_meta["pki_cert_subject"], pki_meta["pki_tsa_time"],
            ),
        )
        doc_version_id = dv_cur.lastrowid

        db.execute(
            """
            INSERT INTO document_hashes (document_version_id, algorithm, sha256_hex, file_size_bytes, computed_at_utc)
            VALUES (?, 'SHA-256', ?, ?, ?)
            """,
            (doc_version_id, sha256_hex, len(pdf_bytes), now_utc),
        )

        # Inactivate prior verification tokens on superseded versions and bind new token to this version
        db.execute(
            "UPDATE verification_tokens SET is_active = 0 WHERE document_version_id IN (SELECT id FROM document_versions WHERE document_id = ? AND id != ?)",
            (doc_id, doc_version_id),
        )
        db.execute(
            "INSERT INTO verification_tokens (token_hash, document_version_id, is_active, created_at_utc) VALUES (?, ?, 1, ?)",
            (token_hash, doc_version_id, now_utc),
        )

        db.execute(
            "UPDATE documents SET current_version = ?, status = 'FINAL', updated_at = ? WHERE id = ?",
            (alloc_d["current_doc_version"], now_utc, doc_id),
        )

        AuditService.record(
            db,
            "DOCUMENT_GENERATED",
            actor,
            asset_id=alloc_d["asset_id"],
            asset_code=alloc_d["asset_code"],
            serial_number=alloc_d["asset_serial"],
            allocation_id=allocation_id,
            alloc_uid=alloc_d["alloc_uid"],
            approval_uid=it_d["approval_uid"] if it_d else "",
            document_uid=doc_uid,
            details={"version": alloc_d["current_doc_version"], "sha256": sha256_hex, "file_size": len(pdf_bytes)},
        )

        return {
            "doc_uid": doc_uid,
            "doc_version_uuid": dv_uuid,
            "version_label": alloc_d["current_doc_version"],
            "sha256_hex": sha256_hex,
            "file_size_bytes": len(pdf_bytes),
            "verify_url": verify_url,
            "verification_token": plain_token,
            "vault_rel_path": vault_rel_path,
        }

    @staticmethod
    def verify_uploaded_file(db, doc_uid, file_bytes, actor, version_label=None):
        """Compare uploaded PDF bytes' SHA-256 against canonical stored digest."""
        q = """
            SELECT d.doc_uid, d.allocation_id, d.asset_id, dv.id AS dv_id, dv.version_label, dv.doc_status,
                   dh.sha256_hex, dh.file_size_bytes, a.alloc_uid, a.asset_code, a.asset_serial
            FROM documents d
            JOIN document_versions dv ON dv.document_id = d.id
            JOIN document_hashes dh ON dh.document_version_id = dv.id
            JOIN allocation_transactions a ON a.id = d.allocation_id
            WHERE d.doc_uid = ?
        """
        params = [doc_uid]
        if version_label:
            q += " AND dv.version_label = ?"
            params.append(version_label)
        else:
            q += " ORDER BY dv.id DESC LIMIT 1"
        row = db.execute(q, params).fetchone()
        if not row:
            return None

        actual_hash = hashlib.sha256(file_bytes).hexdigest()
        matched = hmac.compare_digest(actual_hash, row["sha256_hex"])
        AuditService.record(
            db,
            "DOCUMENT_VERIFIED",
            actor,
            asset_id=row["asset_id"],
            asset_code=row["asset_code"],
            serial_number=row["asset_serial"],
            allocation_id=row["allocation_id"],
            alloc_uid=row["alloc_uid"],
            document_uid=row["doc_uid"],
            result="SUCCESS" if matched else "HASH_MISMATCH",
            details={
                "method": "file_upload",
                "version": row["version_label"],
                "expected_sha256": row["sha256_hex"],
                "actual_sha256": actual_hash,
                "matched": matched,
            },
        )
        return {
            "doc_uid": row["doc_uid"],
            "version": row["version_label"],
            "doc_status": row["doc_status"],
            "matched": matched,
            "status": "MATCHED" if matched else "TAMPERED_OR_MISMATCH",
            "expected_sha256": row["sha256_hex"],
            "actual_sha256": actual_hash,
        }
