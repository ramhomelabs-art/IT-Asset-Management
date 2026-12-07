"""Smoke & regression tests for IT Asset Management UI, offline vendor assets, and Scrap Disposal."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as inv_app


class InventorySmokeTests(unittest.TestCase):
    def setUp(self):
        self.client = inv_app.app.test_client()
        with self.client.session_transaction() as sess:
            sess["staff_name"] = "IT Admin"
            sess["username"] = "admin"
            sess["role"] = "Admin"

    def test_health_and_pages(self):
        r = self.client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["status"], "ok")
        for ep in ("/", "/favicon.svg", "/api/dashboard", "/api/assets", "/api/storage", "/api/audit", "/api/maintenance", "/api/my-assets"):
            res = self.client.get(ep)
            self.assertEqual(res.status_code, 200, f"{ep} returned {res.status_code}")

    def test_no_public_cdn_in_html(self):
        html = self.client.get("/").data.decode("utf-8")
        self.assertNotIn("cdn.jsdelivr.net", html)
        self.assertNotIn("fonts.googleapis.com", html)
        self.assertIn("/static/js/vendor/apexcharts.min.js", html)
        self.assertIn("/static/js/vendor/qrcode.min.js", html)
        self.assertNotIn(r"closeModal(\'", html)

    def test_scrap_disposal_and_ewaste_certificate(self):
        with inv_app.app.app_context():
            db = inv_app.get_db()
            cur = db.execute(
                "INSERT INTO assets (asset_id, category, item_description, serial_number, quantity, status, scrap_date, scrap_reason) "
                "VALUES ('TST-SCRAP-SMOKE', 'Laptop', 'Smoke Scrap Laptop', 'SN-SMOKE-1', 1, 'Scrap', '2026-12-07', 'Obsolete')"
            )
            tid = cur.lastrowid
            db.commit()
        try:
            r_disp = self.client.post(f"/api/scrap/{tid}/dispose", json={
                "disposal_method": "Sold",
                "disposal_status": "Disposed - Sold",
                "disposal_buyer": "GreenTech Recyclers",
                "ewaste_cert_no": "EW-SMOKE-01",
                "ewaste_norm": "E-Waste (Management) Rules, 2022 (CPCB Form-6)",
            })
            self.assertEqual(r_disp.status_code, 200)
            self.assertTrue(r_disp.get_json()["ok"])
            r_cert = self.client.get(f"/scrap-ewaste-certificate/{tid}")
            self.assertEqual(r_cert.status_code, 200)
            body = r_cert.data.decode("utf-8")
            self.assertIn("EW-SMOKE-01", body)
            self.assertIn("GreenTech Recyclers", body)
        finally:
            with inv_app.app.app_context():
                db = inv_app.get_db()
                db.execute("DELETE FROM assets WHERE id = ?", (tid,))
                db.execute("DELETE FROM history_logs WHERE record_id = 'TST-SCRAP-SMOKE'")
                db.commit()


if __name__ == "__main__":
    unittest.main()
