"""Phase 1 tests. Run: python3 -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
import json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import db


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        self.conn = db.connect(self.tmp.name)
        db.init_db(self.conn)
        db.seed_demo(self.conn)
        self.owner = {"id": 1, "username": "owner", "role": "owner"}
        self.staff = {"id": 2, "username": "staff", "role": "staff"}
        self.ahmed = self.conn.execute(
            "SELECT id FROM customers WHERE name LIKE 'Ahmed%'").fetchone()["id"]
        self.wire = self.conn.execute(
            "SELECT id FROM items WHERE name LIKE 'Copper%'").fetchone()["id"]
        self.bulb = self.conn.execute(
            "SELECT id FROM items WHERE name LIKE 'LED%'").fetchone()["id"]

    def tearDown(self):
        self.conn.close()
        os.unlink(self.tmp.name)

    def stock(self, item_id):
        return self.conn.execute("SELECT stock FROM items WHERE id=?",
                                 (item_id,)).fetchone()["stock"]

    def test_seed_demo_balance_and_stock(self):
        # Seed: wire 18500 + board 6x450=2700 issued, board return 2x450=900,
        # payment 5000, bulb x10 rate pending (excluded).
        bal = db.balance(self.conn, self.ahmed)
        self.assertEqual(bal["issued"], 21200)
        self.assertEqual(bal["returned"], 900)
        self.assertEqual(bal["paid"], 5000)
        self.assertEqual(bal["balance"], 15300)
        self.assertEqual(bal["pending_rate_entries"], 1)
        self.assertEqual(self.stock(self.wire), 9)    # 10 - 1
        self.assertEqual(self.stock(self.bulb), 90)   # 100 - 10

    def test_issue_reduces_stock_and_adds_balance(self):
        before_stock, before_bal = self.stock(self.bulb), db.balance(self.conn, self.ahmed)["balance"]
        db.create_entry(self.conn, self.staff, type="issue",
                        customer_id=self.ahmed, item_id=self.bulb, qty=4,
                        person_name="Aslam (electrician)")
        self.assertEqual(self.stock(self.bulb), before_stock - 4)
        self.assertEqual(db.balance(self.conn, self.ahmed)["balance"],
                         before_bal + 4 * 250)

    def test_return_restores_stock_and_reduces_balance(self):
        before_stock, before_bal = self.stock(self.bulb), db.balance(self.conn, self.ahmed)["balance"]
        db.create_entry(self.conn, self.staff, type="return",
                        customer_id=self.ahmed, item_id=self.bulb, qty=3,
                        person_name="Aslam (electrician)")
        self.assertEqual(self.stock(self.bulb), before_stock + 3)
        self.assertEqual(db.balance(self.conn, self.ahmed)["balance"],
                         before_bal - 3 * 250)

    def test_partial_payment_reduces_balance(self):
        before = db.balance(self.conn, self.ahmed)["balance"]
        db.create_entry(self.conn, self.staff, type="payment",
                        customer_id=self.ahmed, amount=3000, person_name="Ahmed")
        bal = db.balance(self.conn, self.ahmed)
        self.assertEqual(bal["balance"], before - 3000)
        self.assertEqual(bal["paid"], 8000)

    def test_staff_cannot_change_saved_rate(self):
        with self.assertRaises(PermissionError):
            db.create_entry(self.conn, self.staff, type="issue",
                            customer_id=self.ahmed, item_id=self.bulb, qty=1,
                            rate=100)  # saved rate is 250
        # Staff at saved rate is fine (rate visible, not changed).
        db.create_entry(self.conn, self.staff, type="issue",
                        customer_id=self.ahmed, item_id=self.bulb, qty=1, rate=250)

    def test_staff_hand_typed_item_stays_pending_owner_fixes(self):
        eid = db.create_entry(self.conn, self.staff, type="issue",
                              customer_id=self.ahmed,
                              item_name="Extension Lead", qty=2,
                              person_name="Aslam (electrician)")
        row = self.conn.execute("SELECT * FROM entries WHERE id=?", (eid,)).fetchone()
        self.assertEqual(row["rate_status"], "pending")
        before = db.balance(self.conn, self.ahmed)["balance"]
        with self.assertRaises(PermissionError):
            db.create_entry(self.conn, self.staff, type="issue",
                            customer_id=self.ahmed, item_name="Tape", qty=1,
                            rate=80)
        with self.assertRaises(PermissionError):
            db.fix_pending_rate(self.conn, self.staff, eid, 600)
        amount = db.fix_pending_rate(self.conn, self.owner, eid, 600)
        self.assertEqual(amount, 1200)
        self.assertEqual(db.balance(self.conn, self.ahmed)["balance"], before + 1200)

    def test_pending_rate_excluded_until_fixed(self):
        eid = db.create_entry(self.conn, self.owner, type="issue",
                              customer_id=self.ahmed, item_id=self.wire, qty=1,
                              rate_pending=True, person_name="Aslam (electrician)")
        bal = db.balance(self.conn, self.ahmed)
        self.assertEqual(bal["balance"], 15300)  # unchanged
        self.assertEqual(bal["pending_rate_entries"], 2)
        self.assertEqual(self.stock(self.wire), 8)  # stock still moves
        db.fix_pending_rate(self.conn, self.owner, eid, 19000)
        self.assertEqual(db.balance(self.conn, self.ahmed)["balance"], 15300 + 19000)

    def test_spot_bill_net_zero_and_stock_down(self):
        before_stock = self.stock(self.bulb)
        result = db.spot_bill(self.conn, self.staff,
                              customer_name="Walk-in Customer",
                              lines=[{"item_id": self.bulb, "qty": 2}],
                              person_name="Customer")
        self.assertEqual(result["total"], 500)
        self.assertEqual(self.stock(self.bulb), before_stock - 2)
        bal = db.balance(self.conn, result["customer_id"])
        self.assertEqual(bal["balance"], 0)  # issued 500 - paid 500

    def test_site_khata_separate_from_customer(self):
        site = self.conn.execute(
            "SELECT id FROM sites WHERE customer_id=?", (self.ahmed,)).fetchone()["id"]
        site_bal = db.balance(self.conn, self.ahmed, site_id=site)
        self.assertEqual(site_bal["balance"], 15300)  # all seed entries on site
        db.create_entry(self.conn, self.owner, type="payment",
                        customer_id=self.ahmed, amount=15300,
                        person_name="Ahmed")  # no site
        self.assertEqual(db.balance(self.conn, self.ahmed)["balance"], 0)
        self.assertEqual(db.balance(self.conn, self.ahmed, site_id=site)["balance"], 15300)

    def test_login(self):
        self.assertIsNotNone(db.login(self.conn, "owner", "owner123"))
        self.assertIsNotNone(db.login(self.conn, "staff", "staff123"))
        self.assertIsNone(db.login(self.conn, "owner", "wrong"))


class HttpSmokeTests(unittest.TestCase):
    def test_pages_and_api_open(self):
        import server
        from http.server import ThreadingHTTPServer
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        server.DB_PATH = tmp.name
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as r:
                self.assertEqual(r.status, 200)
                self.assertIn("Shop Bill System", r.read().decode())
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/login",
                data=json.dumps({"username": "staff",
                                 "password": "staff123"}).encode(),
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req) as r:
                token = json.loads(r.read())["token"]
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/dashboard",
                headers={"Authorization": "Bearer " + token})
            with urllib.request.urlopen(req) as r:
                dash = json.loads(r.read())
            self.assertEqual(dash["pending_rate_entries"], 1)
            self.assertEqual(dash["total_udhaar"], 15300)
        finally:
            httpd.shutdown()
            os.unlink(tmp.name)


if __name__ == "__main__":
    unittest.main()
