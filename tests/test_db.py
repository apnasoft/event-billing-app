"""Unit tests for db.py (SQLite mapping) — run: python -m unittest discover -s tests -v"""
import copy
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import db as store  # noqa: E402


def make_state():
    """Fixture covering every table/field kind the frontend produces."""
    return {
        "business": {
            "name": "Anvi Shree Events", "branch": "Patna", "owner": "Dhiraj Kumar Gupta",
            "phone": "+91 90000 00000", "email": "anvi@example.com", "address": "Main Road",
            "logo": "data:image/png;base64,AAAA", "gstin": "10ABCDE1234F1Z5", "state": "Bihar",
            "stateCode": "10", "defaultInvoiceFormat": "gst", "bankHolder": "Anvi Shree Events",
            "bankName": "ICICI BANK", "bankAccount": "1234567890", "bankIfsc": "ICIC0002485",
            "bankBranch": "Patna", "terms": "1. Valid 7 days\n2. Advance 50%",
            "futureBizKey": "kept",
        },
        "design": {
            "preset": "indigo", "accent": "", "font": "segoe", "header": "classic",
            "frame": "line", "table": "accent", "pad": "compact", "headSize": 100,
            "headGap": 4, "logoSize": 100, "titleEst": "", "titleBill": "", "footer": "",
            "titleColor": "", "footerColor": "", "showLogo": True, "showWatermark": True,
            "wmOpacity": 14, "wmSize": 62, "wmBills": False,
            "texts": [{"id": "t1", "text": "Thank you!", "x": 10, "y": 20}],
            "lines": [{"id": "l1", "y": 55, "w": 80}],
            "sign": "data:image/png;base64,BBBB", "sigSize": 100, "showSign": True,
            "insta": "anvi_events", "showQr": True, "qrSize": 100,
            "termsSize": 100, "termsColor": "", "termsBg": "", "termsWidth": 100, "termsPad": 100,
            "mv": {"docTitle": {"x": 40, "y": -18}}, "futureDesignKey": 7,
        },
        "catalog": [
            {"id": "cat1", "name": "Chair", "category": "Furniture", "unit": "chair",
             "basis": "per_day", "rate": 25, "active": True, "hsn": "", "gstRate": 18},
            {"id": "cat2", "name": "Wedding Silver Package", "category": "Package",
             "unit": "package", "basis": "package", "rate": 8499, "active": True,
             "hsn": "998596", "gstRate": 18,
             "components": [{"catalogId": "cat1", "name": "Chair", "category": "Furniture",
                             "unit": "chair", "basis": "per_day", "rate": 25, "qty": 50,
                             "days": 2, "hsn": "", "gstRate": 18}]},
            {"id": "cat3", "name": "Old item", "category": "Service", "unit": "job",
             "basis": "one_time", "rate": 0, "active": False, "hsn": "", "gstRate": 0,
             "customField": {"a": 1}},
        ],
        "customers": [
            {"id": "cu1", "name": "Neha Sharma", "phone": "+91 99887 76655",
             "email": "neha@example.com"},
            {"id": "cu2", "name": "Rohan Mehta", "phone": "+91 91234 56780",
             "email": "rohan@example.com", "address": "Flat 302", "state": "Maharashtra",
             "gstin": "27ABCDE1234F1Z5"},
        ],
        "estimates": [
            {
                "id": "e1", "groupId": "g1", "number": "EST-001", "version": 1, "status": "sent",
                "customerId": "cu1", "customerName": "Neha Sharma",
                "customerPhone": "+91 99887 76655", "customerEmail": "neha@example.com",
                "eventName": "Wedding reception", "venue": "City Hall",
                "startDate": "2027-01-10", "endDate": "2027-01-11",
                "issueDate": "2027-01-02", "validUntil": "2027-01-07", "discount": 300,
                "notes": "Terms", "createdAt": 1767000000000,
                "items": [
                    {"catalogId": "cat1", "name": "Chair", "category": "Furniture",
                     "unit": "chair", "basis": "per_day", "rate": 20, "qty": 50, "days": 2,
                     "hsn": "", "gstRate": 18},
                    {"catalogId": "cat2", "name": "Wedding Silver Package",
                     "category": "Package", "unit": "package", "basis": "package",
                     "rate": 8499, "qty": 1, "days": 0, "hsn": "998596", "gstRate": 18,
                     "components": [{"name": "Chair", "basis": "per_day", "rate": 25,
                                     "qty": 50, "days": 2}]},
                ],
                "extraNote": "snapshot",
            },
            {
                "id": "e2", "groupId": "g1", "number": "EST-001", "version": 2,
                "status": "accepted", "customerId": "cu2", "customerName": "Rohan Mehta",
                "customerAddress": "Flat 302", "customerState": "Maharashtra",
                "customerGstin": "27ABCDE1234F1Z5", "eventName": "Birthday", "venue": "Hotel",
                "startDate": "2027-02-01", "endDate": "2027-02-01", "issueDate": "2027-01-20",
                "validUntil": "2027-01-25", "discount": 0, "notes": "", "createdAt": 1767000001000,
                "items": [],
            },
        ],
        "bills": [
            {
                "id": "b1", "number": "BILL-001", "estimateId": "e2", "estimateNumber": "EST-001",
                "version": 2, "customerId": "cu2", "customerName": "Rohan Mehta",
                "customerPhone": "+91 91234 56780", "customerEmail": "rohan@example.com",
                "customerAddress": "Flat 302", "customerState": "Maharashtra",
                "customerGstin": "27ABCDE1234F1Z5", "eventName": "Birthday", "venue": "Hotel",
                "startDate": "2027-02-01", "endDate": "2027-02-01", "issueDate": "2027-01-20",
                "discount": 500, "notes": "Terms", "total": 4000,
                "invoiceFormat": "gst", "paymentTerms": "", "createdAt": 1767000002000,
                "items": [
                    {"catalogId": "cat1", "name": "Chair", "category": "Furniture",
                     "unit": "chair", "basis": "per_day", "rate": 25, "qty": 20, "days": 2,
                     "hsn": "", "gstRate": 18},
                ],
                "payments": [
                    {"id": "p1", "date": "2027-01-20", "amount": 1000, "note": "Advance (UPI)"},
                    {"id": "p2", "date": "2027-01-22", "amount": 500.5, "note": "Cash"},
                ],
            },
        ],
        "nextEst": 9, "nextBill": 2, "_pkgMigrated": True, "_billDemoMigrated": True,
        "brandNewTopLevel": {"nested": [1, 2, 3]},
    }


def norm(v):
    """None-valued keys ko hata do (SQL NULL = absent key in JS)."""
    if isinstance(v, dict):
        return {k: norm(x) for k, x in v.items() if x is not None}
    if isinstance(v, list):
        return [norm(x) for x in v]
    return v


class DbTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "event_billing.db")
        store.init_db(self.db_path)
        self.conn = store.connect(self.db_path)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()


class TestMapping(DbTestBase):
    def test_empty_db(self):
        self.assertFalse(store.is_initialized(self.conn))
        state, inf = store.get_state(self.conn)
        self.assertIsNone(state)
        self.assertEqual(inf, {"initialized": False, "revision": 0, "updatedAt": None})

    def test_round_trip_first_save(self):
        original = make_state()
        rev, updated = store.save_state(self.conn, copy.deepcopy(original))
        self.assertEqual(rev, 1)
        self.assertTrue(updated)
        loaded, inf = store.get_state(self.conn)
        self.assertTrue(inf["initialized"])
        self.assertEqual(inf["revision"], 1)
        self.assertEqual(inf["updatedAt"], updated)
        self.assertEqual(norm(loaded), norm(original))

    def test_nested_rows_are_in_tables(self):
        store.save_state(self.conn, make_state())
        counts = store.stats(self.conn)
        self.assertEqual(counts["business"], 1)
        self.assertEqual(counts["design"], 1)
        self.assertEqual(counts["catalog_items"], 3)
        self.assertEqual(counts["customers"], 2)
        self.assertEqual(counts["estimates"], 2)
        self.assertEqual(counts["estimate_items"], 2)
        self.assertEqual(counts["bills"], 1)
        self.assertEqual(counts["bill_items"], 1)
        self.assertEqual(counts["payments"], 2)
        # normalized columns are queryable
        row = self.conn.execute(
            "SELECT number, status, version FROM estimates WHERE id='e2'").fetchone()
        self.assertEqual((row["number"], row["status"], row["version"]), ("EST-001", "accepted", 2))
        row = self.conn.execute("SELECT table_style, header, font FROM design WHERE id=1").fetchone()
        self.assertEqual((row["table_style"], row["header"], row["font"]), ("accent", "classic", "segoe"))
        row = self.conn.execute("SELECT total(amount) AS s FROM payments").fetchone()
        self.assertAlmostEqual(row["s"], 1500.5)

    def test_round_trip_second_save_replaces_everything(self):
        st = make_state()
        store.save_state(self.conn, st)
        st2 = copy.deepcopy(st)
        st2["catalog"] = st2["catalog"][:1]
        st2["estimates"] = st2["estimates"][:1]
        st2["estimates"][0]["status"] = "accepted"
        st2["bills"][0]["payments"] = st2["bills"][0]["payments"][:1]
        st2["bills"][0]["items"] = []
        st2["nextEst"] = 10
        rev, _ = store.save_state(self.conn, st2, base_revision=1)
        self.assertEqual(rev, 2)
        loaded, inf = store.get_state(self.conn)
        self.assertEqual(inf["revision"], 2)
        self.assertEqual(norm(loaded), norm(st2))
        # replaced rows: sirf bache hue estimate ke 2 items, bill ke 0 items, 1 payment
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM estimate_items").fetchone()[0], 2)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM bill_items").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0], 2)

    def test_ids_live_in_columns_not_extra_json(self):
        store.save_state(self.conn, make_state())
        for table in ("catalog_items", "customers", "estimates", "bills", "payments"):
            rows = self.conn.execute(f"SELECT id, extra_json FROM {table}").fetchall()
            self.assertTrue(rows, table)
            for row in rows:
                self.assertTrue(row["id"], table)
                self.assertNotIn("id", json.loads(row["extra_json"] or "{}"), table)
        # items nested hain — unka koi state id nahi hota, extra_json me catalogId/name etc. nahi
        row = self.conn.execute("SELECT name, extra_json FROM estimate_items LIMIT 1").fetchone()
        self.assertEqual(row["name"], "Chair")
        self.assertNotIn("name", json.loads(row["extra_json"] or "{}"))

    def test_empty_collections(self):
        minimal = {"business": {"name": "X"}, "catalog": [], "customers": [],
                   "estimates": [], "bills": [], "design": {}}
        store.save_state(self.conn, minimal)
        loaded, _ = store.get_state(self.conn)
        self.assertEqual(loaded["catalog"], [])
        self.assertEqual(loaded["customers"], [])
        self.assertEqual(loaded["estimates"], [])
        self.assertEqual(loaded["bills"], [])
        self.assertEqual(loaded["business"]["name"], "X")


class TestConflicts(DbTestBase):
    def test_conflict_on_wrong_revision(self):
        st = make_state()
        store.save_state(self.conn, st)
        with self.assertRaises(store.ConflictError) as ctx:
            store.save_state(self.conn, copy.deepcopy(st), base_revision=0)
        self.assertEqual(ctx.exception.revision, 1)
        self.assertEqual(norm(ctx.exception.state), norm(st))

    def test_conflict_on_missing_base_when_initialized(self):
        st = make_state()
        store.save_state(self.conn, st)
        with self.assertRaises(store.ConflictError):
            store.save_state(self.conn, copy.deepcopy(st))
        # force replace (import) is allowed
        st["nextEst"] = 99
        rev, _ = store.save_state(self.conn, st, allow_missing_base=True)
        self.assertEqual(rev, 2)
        loaded, _ = store.get_state(self.conn)
        self.assertEqual(loaded["nextEst"], 99)

    def test_base_revision_zero_allowed_on_empty_db(self):
        rev, _ = store.save_state(self.conn, make_state(), base_revision=0)
        self.assertEqual(rev, 1)


class TestValidation(DbTestBase):
    def assertInvalid(self, state, fragment=""):
        with self.assertRaises(store.ValidationError) as ctx:
            store.save_state(self.conn, state)
        if fragment:
            self.assertIn(fragment, str(ctx.exception))

    def test_invalid_shapes(self):
        self.assertInvalid([], "object")
        self.assertInvalid({}, "business")
        self.assertInvalid({"business": {"name": 5}}, "business.name")
        self.assertInvalid({"business": {"name": "X"}, "catalog": {}}, "catalog must be a list")
        self.assertInvalid({"business": {"name": "X"}, "catalog": [{"name": "no id"}]}, "id")
        self.assertInvalid({"business": {"name": "X"}, "design": []}, "design")

    def test_duplicate_ids(self):
        st = make_state()
        st["catalog"].append(copy.deepcopy(st["catalog"][0]))
        self.assertInvalid(st, "duplicate id")

    def test_bad_items_and_payments(self):
        st = make_state()
        st["estimates"][0]["items"] = "nope"
        self.assertInvalid(st, "items must be a list")
        st = make_state()
        st["bills"][0]["payments"] = [1, 2]
        self.assertInvalid(st, "payments must be a list")

    def test_bad_base_revision(self):
        with self.assertRaises(store.ValidationError):
            store.save_state(self.conn, make_state(), base_revision="abc")

    def test_failed_validation_does_not_touch_db(self):
        store.save_state(self.conn, make_state())
        with self.assertRaises(store.ValidationError):
            store.save_state(self.conn, {"business": {}}, base_revision=1)
        loaded, inf = store.get_state(self.conn)
        self.assertEqual(inf["revision"], 1)
        self.assertEqual(loaded["business"]["name"], "Anvi Shree Events")


class TestClearAndBackup(DbTestBase):
    def test_clear_state(self):
        store.save_state(self.conn, make_state())
        store.clear_state(self.conn)
        self.assertFalse(store.is_initialized(self.conn))
        state, inf = store.get_state(self.conn)
        self.assertIsNone(state)
        self.assertEqual(inf["revision"], 0)

    def test_backup_created_and_restorable(self):
        import glob
        store.save_state(self.conn, make_state())
        dest = store.backup_db(self.db_path, "test", force=True)
        self.assertIsNotNone(dest)
        files = glob.glob(os.path.join(os.path.dirname(self.db_path), "backups", "*.db"))
        self.assertEqual(len(files), 1)
        # backup bhi valid SQLite DB hai
        bconn = store.connect(dest)
        try:
            st, inf = store.get_state(bconn)
            self.assertTrue(inf["initialized"])
            self.assertEqual(st["business"]["name"], "Anvi Shree Events")
        finally:
            bconn.close()

    def test_backup_rotation(self):
        store.save_state(self.conn, make_state())
        old_keep = store.BACKUP_KEEP
        store.BACKUP_KEEP = 3
        try:
            for _ in range(5):
                store.backup_db(self.db_path, "rot", force=True)
        finally:
            store.BACKUP_KEEP = old_keep
        import glob
        files = glob.glob(os.path.join(os.path.dirname(self.db_path), "backups", "*.db"))
        self.assertEqual(len(files), 3)

    def test_backup_empty_db_is_skipped(self):
        self.assertIsNone(store.backup_db(self.db_path, "auto"))


class TestSampleFile(unittest.TestCase):
    """Sample data file bhi round-trip karta hai (agar maujood ho)."""

    def test_sample_data_round_trip(self):
        import json
        candidates = [
            os.path.join(ROOT, "data", "sample-eventBilling-v1.json"),
            os.path.join(ROOT, "..", "data", "sample-eventBilling-v1.json"),
        ]
        sample = None
        for path in candidates:
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as fh:
                    sample = json.load(fh)
                break
        if sample is None:
            self.skipTest("sample-eventBilling-v1.json not present")
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "t.db")
            store.init_db(db_path)
            conn = store.connect(db_path)
            try:
                store.save_state(conn, sample)
                loaded, _ = store.get_state(conn)
                self.assertEqual(norm(loaded), norm(sample))
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
