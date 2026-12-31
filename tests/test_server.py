"""HTTP API + static server tests — run: python -m unittest discover -s tests -v"""
import copy
import glob
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import db as store  # noqa: E402
import auth as authmod  # noqa: E402
import server  # noqa: E402
from test_db import make_state, norm  # noqa: E402


class ServerTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "event_billing.db")
        store.init_db(self.db_path)
        self.auth_tmp = tempfile.mkdtemp()
        server.AUTH_DB_PATH = os.path.join(self.auth_tmp, "auth.db")
        authmod.init_db(server.AUTH_DB_PATH)
        conn = authmod.connect(server.AUTH_DB_PATH)
        authmod.create_user(conn, "admin", "admin123", "admin")
        conn.close()
        self.srv = server.AppServer(("127.0.0.1", 0), self.db_path, quiet=True)
        self.port = self.srv.server_address[1]
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        # login to obtain session cookie
        status, headers, raw = self.req("POST", "/api/auth/login",
                                        {"username": "admin", "password": "admin123"})
        setc = headers.get("set-cookie") or headers.get("Set-Cookie") or ""
        token = None
        for part in setc.split(";"):
            if part.strip().startswith("eb_session="):
                token = part.strip().split("=", 1)[1]
        if not token:
            raise AssertionError("login did not set session cookie: %r" % setc)
        self.cookie = {"eb_session": token}

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()
        try:
            if hasattr(self, "auth_tmp"):
                self.auth_tmp.cleanup(ignore_errors=True)
        except Exception:
            pass

    def req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hdrs = dict(headers or {})
        if getattr(self, "cookie", None):
            hdrs.setdefault("Cookie", "; ".join("%s=%s" % kv for kv in self.cookie.items()))
        data = None
        if body is not None:
            if isinstance(body, (dict, list)):
                data = json.dumps(body).encode("utf-8")
                hdrs.setdefault("Content-Type", "application/json")
            elif isinstance(body, str):
                data = body.encode("utf-8")
            else:
                data = body
        conn.request(method, path, body=data, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        out = resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
        conn.close()
        return out

    def json_req(self, method, path, body=None):
        status, headers, raw = self.req(method, path, body)
        try:
            return status, json.loads(raw.decode("utf-8"))
        except ValueError:
            return status, raw.decode("utf-8", "replace")


class TestStatic(ServerTestBase):
    def test_index_served(self):
        status, headers, raw = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn(b"Event Billing", raw)
        status2, _, raw2 = self.req("GET", "/index.html")
        self.assertEqual(status2, 200)
        self.assertEqual(raw, raw2)

    def test_assets_served(self):
        assets = os.path.join(ROOT, "assets")
        names = [f for f in os.listdir(assets) if f.endswith(".webp")] if os.path.isdir(assets) else []
        if not names:
            self.skipTest("no .webp assets")
        status, headers, raw = self.req("GET", "/assets/" + names[0])
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "image/webp")
        self.assertGreater(len(raw), 100)

    def test_internal_files_not_exposed(self):
        for path in ("/server.py", "/db.py", "/schema.sql", "/data/event_billing.db",
                     "/assets/../server.py", "/assets/..%2fserver.py", "/tests/test_db.py",
                     "/.git/config"):
            status, _, _ = self.req("GET", path)
            self.assertEqual(status, 404, path)

    def test_favicon_204(self):
        status, _, raw = self.req("GET", "/favicon.ico")
        self.assertEqual(status, 204)
        self.assertEqual(raw, b"")

    def test_unknown_api_404(self):
        status, body = self.json_req("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertFalse(body["ok"])


class TestStateApi(ServerTestBase):
    def test_health_and_empty_state(self):
        status, health = self.json_req("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])
        self.assertEqual(health["storage"], "sqlite")
        self.assertFalse(health["initialized"])
        self.assertEqual(health["revision"], 0)
        status, st = self.json_req("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertFalse(st["initialized"])
        self.assertIsNone(st["state"])
        self.assertEqual(st["revision"], 0)

    def test_put_get_roundtrip_and_revisions(self):
        state = make_state()
        status, body = self.json_req("PUT", "/api/state", {"state": state, "baseRevision": 0})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["revision"], 1)
        status, got = self.json_req("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(got["initialized"])
        self.assertEqual(got["revision"], 1)
        self.assertEqual(norm(got["state"]), norm(state))

        # second save with correct base revision
        state2 = copy.deepcopy(state)
        state2["business"]["name"] = "Anvi Shree Events 2"
        state2["estimates"].pop()
        status, body = self.json_req("PUT", "/api/state", {"state": state2, "baseRevision": 1})
        self.assertEqual(status, 200)
        self.assertEqual(body["revision"], 2)
        _, got = self.json_req("GET", "/api/state")
        self.assertEqual(got["state"]["business"]["name"], "Anvi Shree Events 2")
        self.assertEqual(len(got["state"]["estimates"]), 1)

        # DB file me data sach me hai
        conn = store.connect(self.db_path)
        try:
            self.assertEqual(conn.execute("SELECT name FROM business WHERE id=1").fetchone()[0],
                             "Anvi Shree Events 2")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM estimates").fetchone()[0], 1)
        finally:
            conn.close()

    def test_stale_base_revision_gets_409_with_latest(self):
        state = make_state()
        self.json_req("PUT", "/api/state", {"state": state, "baseRevision": 0})
        newer = copy.deepcopy(state)
        newer["nextEst"] = 42
        self.json_req("PUT", "/api/state", {"state": newer, "baseRevision": 1})
        stale = copy.deepcopy(state)
        stale["nextEst"] = 777
        status, body = self.json_req("PUT", "/api/state", {"state": stale, "baseRevision": 1})
        self.assertEqual(status, 409)
        self.assertFalse(body["ok"])
        self.assertEqual(body["error"], "conflict")
        self.assertEqual(body["revision"], 2)
        self.assertEqual(body["state"]["nextEst"], 42)
        # server par stale data save nahi hua
        _, got = self.json_req("GET", "/api/state")
        self.assertEqual(got["state"]["nextEst"], 42)

    def test_put_without_base_when_initialized_is_409(self):
        self.json_req("PUT", "/api/state", {"state": make_state(), "baseRevision": 0})
        status, body = self.json_req("PUT", "/api/state", {"state": make_state()})
        self.assertEqual(status, 409)

    def test_first_save_without_base_allowed(self):
        status, body = self.json_req("PUT", "/api/state", {"state": make_state()})
        self.assertEqual(status, 200)
        self.assertEqual(body["revision"], 1)

    def test_post_state_alias(self):
        status, body = self.json_req("POST", "/api/state", {"state": make_state(), "baseRevision": 0})
        self.assertEqual(status, 200)
        self.assertEqual(body["revision"], 1)

    def test_raw_state_put_with_query_base(self):
        status, body = self.json_req("PUT", "/api/state?baseRevision=0", make_state())
        self.assertEqual(status, 200)
        self.assertEqual(body["revision"], 1)
        status, _ = self.json_req("PUT", "/api/state?baseRevision=1", make_state())
        self.assertEqual(status, 200)

    def test_validation_errors(self):
        status, body = self.json_req("PUT", "/api/state", {"state": {"business": {}}, "baseRevision": 0})
        self.assertEqual(status, 400)
        self.assertIn("business", body["error"])
        status, body = self.json_req("PUT", "/api/state", {"nope": 1})
        self.assertEqual(status, 400)
        status, _, raw = self.req("PUT", "/api/state", b"{not json")
        self.assertEqual(status, 400)
        self.assertIn(b"invalid JSON", raw)
        status, _, raw = self.req("PUT", "/api/state", b"")
        self.assertEqual(status, 400)
        status, body = self.json_req("PUT", "/api/state", {"state": make_state(), "baseRevision": "x"})
        self.assertEqual(status, 400)
        # kuch bhi save nahi hua
        _, st = self.json_req("GET", "/api/state")
        self.assertFalse(st["initialized"])

    def test_duplicate_id_rejected(self):
        st = make_state()
        st["catalog"].append(copy.deepcopy(st["catalog"][0]))
        status, body = self.json_req("PUT", "/api/state", {"state": st, "baseRevision": 0})
        self.assertEqual(status, 400)
        self.assertIn("duplicate id", body["error"])

    def test_missing_id_rejected(self):
        st = make_state()
        del st["bills"][0]["id"]
        status, body = self.json_req("PUT", "/api/state", {"state": st, "baseRevision": 0})
        self.assertEqual(status, 400)
        self.assertIn("id", body["error"])

    def test_export_and_import(self):
        state = make_state()
        status, _, _ = self.req("GET", "/api/export")
        self.assertEqual(status, 404)
        self.json_req("PUT", "/api/state", {"state": state, "baseRevision": 0})

        status, headers, raw = self.req("GET", "/api/export")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers["content-disposition"])
        self.assertIn("event-billing-backup-", headers["content-disposition"])
        exported = json.loads(raw.decode("utf-8"))
        self.assertEqual(norm(exported), norm(state))

        imported = copy.deepcopy(state)
        imported["business"]["name"] = "Imported Events"
        status, body = self.json_req("POST", "/api/import", imported)
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["revision"], 2)
        _, got = self.json_req("GET", "/api/state")
        self.assertEqual(got["state"]["business"]["name"], "Imported Events")

        # import ke pehle backup bana
        backups = glob.glob(os.path.join(self.tmp.name, "backups", "*.db"))
        self.assertGreaterEqual(len(backups), 1)

        # wrapped {state: ...} bhi chalta hai
        status, body = self.json_req("POST", "/api/import", {"state": state})
        self.assertEqual(status, 200)
        self.assertEqual(body["revision"], 3)

        # invalid import -> 400, purana data safe
        status, _ = self.json_req("POST", "/api/import", {"business": 5})
        self.assertEqual(status, 400)
        _, got = self.json_req("GET", "/api/state")
        self.assertEqual(got["state"]["business"]["name"], "Anvi Shree Events")

    def test_read_endpoints(self):
        state = make_state()
        self.json_req("PUT", "/api/state", {"state": state, "baseRevision": 0})
        status, body = self.json_req("GET", "/api/estimates")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["estimates"]), 2)
        self.assertEqual(body["estimates"][0]["items"][1]["components"][0]["name"], "Chair")
        status, body = self.json_req("GET", "/api/estimates/e1")
        self.assertEqual(status, 200)
        self.assertEqual(body["estimate"]["number"], "EST-001")
        status, body = self.json_req("GET", "/api/estimates/nope")
        self.assertEqual(status, 404)
        status, body = self.json_req("GET", "/api/bills")
        self.assertEqual(len(body["bills"]), 1)
        status, body = self.json_req("GET", "/api/bills/b1")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["bill"]["payments"]), 2)
        status, body = self.json_req("GET", "/api/catalog")
        self.assertEqual(len(body["catalog"]), 3)
        status, body = self.json_req("GET", "/api/customers")
        self.assertEqual(len(body["customers"]), 2)

    def test_delete_clears_with_backup(self):
        self.json_req("PUT", "/api/state", {"state": make_state(), "baseRevision": 0})
        status, body = self.json_req("DELETE", "/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(body["cleared"])
        _, st = self.json_req("GET", "/api/state")
        self.assertFalse(st["initialized"])
        self.assertIsNone(st["state"])
        backups = glob.glob(os.path.join(self.tmp.name, "backups", "*.db"))
        self.assertGreaterEqual(len(backups), 1)

    def test_backup_created_on_second_put(self):
        self.assertEqual(glob.glob(os.path.join(self.tmp.name, "backups", "*.db")), [])
        self.json_req("PUT", "/api/state", {"state": make_state(), "baseRevision": 0})
        self.assertEqual(glob.glob(os.path.join(self.tmp.name, "backups", "*.db")), [])
        self.json_req("PUT", "/api/state", {"state": make_state(), "baseRevision": 1})
        backups = glob.glob(os.path.join(self.tmp.name, "backups", "*.db"))
        self.assertEqual(len(backups), 1)

    def test_persistence_across_restart(self):
        self.json_req("PUT", "/api/state", {"state": make_state(), "baseRevision": 0})
        # naya server wahi DB file
        srv2 = server.AppServer(("127.0.0.1", 0), self.db_path, quiet=True)
        port2 = srv2.server_address[1]
        t2 = threading.Thread(target=srv2.serve_forever, daemon=True)
        t2.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port2, timeout=10)
            hdrs = {}
            if getattr(self, "cookie", None):
                hdrs["Cookie"] = "; ".join("%s=%s" % kv for kv in self.cookie.items())
            conn.request("GET", "/api/state", headers=hdrs)
            got = json.loads(conn.getresponse().read().decode("utf-8"))
            conn.close()
            self.assertTrue(got["initialized"])
            self.assertEqual(got["revision"], 1)
            self.assertEqual(got["state"]["business"]["name"], "Anvi Shree Events")
            self.assertEqual(len(got["state"]["estimates"]), 2)
        finally:
            srv2.shutdown()
            srv2.server_close()
            t2.join(timeout=5)


class TestSeedCli(unittest.TestCase):
    def test_seed_from_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "seeded.db")
            src = os.path.join(tmp, "state.json")
            with open(src, "w", encoding="utf-8") as fh:
                json.dump(make_state(), fh)
            rc = server.main(["--seed-from", src, "--db", db_path])
            self.assertEqual(rc, 0)
            conn = store.connect(db_path)
            try:
                state, inf = store.get_state(conn)
                self.assertTrue(inf["initialized"])
                self.assertEqual(inf["revision"], 1)
                self.assertEqual(state["business"]["name"], "Anvi Shree Events")
            finally:
                conn.close()
            # invalid file -> rc 2, DB untouched
            bad = os.path.join(tmp, "bad.json")
            with open(bad, "w", encoding="utf-8") as fh:
                json.dump({"business": 1}, fh)
            self.assertEqual(server.main(["--seed-from", bad, "--db", db_path]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
