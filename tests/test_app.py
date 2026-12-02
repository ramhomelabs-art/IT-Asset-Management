"""Automated smoke & regression tests for IT Asset Management."""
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

    def test_storage_delete_cascades_units(self):
        r = self.client.post("/api/storage", json={
            "storage_id": "TST-CASCADE", "site": "Bidadi - Plant", "location": "IT Store",
            "category": "Mouse", "item_description": "Test Mouse", "quantity": 2, "condition": "New"
        })
        self.assertIn(r.status_code, (200, 201))
        sid = r.get_json()["id"]
        u = self.client.get(f"/api/storage/{sid}/units").get_json()["units"]
        self.assertEqual(len(u), 2)
        d = self.client.delete(f"/api/storage/{sid}")
        self.assertEqual(d.status_code, 200)
        with inv_app.app.app_context():
            db = inv_app.get_db()
            rem = db.execute("SELECT COUNT(*) FROM storage_units WHERE storage_item_id = ?", (sid,)).fetchone()[0]
            self.assertEqual(rem, 0)

    def test_no_public_cdn_in_html(self):
        html = self.client.get("/").data.decode("utf-8")
        self.assertNotIn("cdn.jsdelivr.net", html)
        self.assertNotIn("fonts.googleapis.com", html)
        self.assertIn("/static/js/vendor/apexcharts.min.js", html)
        self.assertIn("/static/js/vendor/qrcode.min.js", html)


if __name__ == "__main__":
    unittest.main()

