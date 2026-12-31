"""Vercel cloud API (api/index.py) tests — Vercel Blob REST ke liye local mock.

Mock Blob server asli Vercel Blob API ke endpoints bolta hai (`PUT ?pathname=`
ETag conditional writes ke saath, `GET ?prefix=` list, `POST /delete`, aur
private blob content `GET <blob-url>` par), isliye HTTP client, JSON encoding,
ETag conflict handling aur handler routing sab test ho jaate hain — bina
internet ya Vercel account ke.
"""
import http.client
import importlib.util
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def load_cloud():
    path = os.path.join(ROOT, "api", "index.py")
    spec = importlib.util.spec_from_file_location("cloud_api_index", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cloud = load_cloud()


class MockBlob:
    """Minimal in-memory Vercel Blob API (v13 semantics that we use)."""

    def __init__(self, token="test-token"):
        self.token = token
        self.lock = threading.Lock()
        self.blobs = {}  # pathname -> {"data": bytes, "etag": str, "uploadedAt": str}
        self.seq = 0
        self.put_calls = 0
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _read(self):
                length = int(self.headers.get("Content-Length") or 0)
                return self.rfile.read(length) if length else b""

            def _send(self, status, payload=None, raw=None, headers=None):
                body = raw if raw is not None else json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                parsed = urlparse(self.path)
                if parsed.path.startswith("/blob/"):
                    pathname = parsed.path[len("/blob/"):]
                    with outer.lock:
                        blob = outer.blobs.get(pathname)
                        if blob is None:
                            return self._send(404, {"error": {"code": "not_found"}})
                        data = blob["data"]
                    return self._send(200, raw=data, headers={"Content-Type": "application/json"})
                if parsed.path != "/api/blob":
                    return self._send(404, {"error": {"code": "not_found"}})
                if self.headers.get("Authorization") != "Bearer " + outer.token:
                    return self._send(401, {"error": {"code": "unauthorized"}})
                qs = parse_qs(parsed.query)
                if "url" in qs:
                    target = qs["url"][0]
                    pathname = target.split("/blob/", 1)[-1]
                    with outer.lock:
                        blob = outer.blobs.get(pathname)
                        if blob is None:
                            return self._send(404, {"error": {"code": "not_found"}})
                        return self._send(200, outer.meta(pathname, blob))
                prefix = (qs.get("prefix") or [""])[0]
                limit = int((qs.get("limit") or ["100"])[0])
                with outer.lock:
                    names = sorted(n for n in outer.blobs if n.startswith(prefix))[:limit]
                    blobs = [outer.meta(n, outer.blobs[n]) for n in names]
                return self._send(200, {"blobs": blobs, "hasMore": False, "cursor": None})

            def do_PUT(self):
                parsed = urlparse(self.path)
                if parsed.path != "/api/blob":
                    return self._send(404, {"error": {"code": "not_found"}})
                if self.headers.get("Authorization") != "Bearer " + outer.token:
                    return self._send(401, {"error": {"code": "unauthorized"}})
                body = self._read()
                pathname = (parse_qs(parsed.query).get("pathname") or [""])[0]
                if not pathname:
                    return self._send(400, {"error": {"code": "bad_request"}})
                if self.headers.get("x-vercel-blob-access") != "private":
                    return self._send(400, {"error": {"code": "bad_access"}})
                if_match = self.headers.get("x-if-match")
                if self.headers.get("x-add-random-suffix") == "1":
                    pathname = "%s-%d" % (pathname, outer.seq)
                with outer.lock:
                    outer.put_calls += 1
                    existing = outer.blobs.get(pathname)
                    if if_match and (existing is None or existing["etag"] != if_match):
                        return self._send(412, {"error": {
                            "code": "precondition_failed",
                            "message": "Precondition failed: ETag mismatch."}})
                    if existing is not None and self.headers.get("x-allow-overwrite") != "1":
                        return self._send(409, {"error": {
                            "code": "blob_already_exists",
                            "message": "This blob already exists."}})
                    outer.seq += 1
                    etag = '"%032x"' % (outer.seq * 7919)
                    outer.blobs[pathname] = {
                        "data": body,
                        "etag": etag,
                        "uploadedAt": "2026-12-30T06:00:%02d.000Z" % (outer.seq % 60),
                    }
                    return self._send(200, outer.meta(pathname, outer.blobs[pathname]))

            def do_POST(self):
                parsed = urlparse(self.path)
                if parsed.path != "/api/blob/delete":
                    return self._send(404, {"error": {"code": "not_found"}})
                if self.headers.get("Authorization") != "Bearer " + outer.token:
                    return self._send(401, {"error": {"code": "unauthorized"}})
                payload = json.loads(self._read().decode("utf-8") or "{}")
                with outer.lock:
                    for url in payload.get("urls") or []:
                        pathname = url.split("/blob/", 1)[-1]
                        outer.blobs.pop(pathname, None)
                return self._send(200, raw=b"null")

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def meta(self, pathname, blob):
        return {
            "url": self.url + "/blob/" + pathname,
            "downloadUrl": self.url + "/blob/" + pathname + "?download=1",
            "pathname": pathname,
            "size": len(blob["data"]),
            "uploadedAt": blob["uploadedAt"],
            "etag": blob["etag"],
        }

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def count(self, prefix):
        with self.lock:
            return len([n for n in self.blobs if n.startswith(prefix)])

    def names(self, prefix="event-billing/"):
        with self.lock:
            return sorted(n for n in self.blobs if n.startswith(prefix))

    def read(self, pathname):
        with self.lock:
            return json.loads(self.blobs[pathname]["data"].decode("utf-8"))


def make_state(name="Anvi Events", est_count=1):
    return {
        "business": {"name": name, "owner": "Owner", "phone": "", "email": "", "logo": "", "terms": ""},
        "design": {"header": "classic", "preset": "indigo"},
        "catalog": [{"id": "c1", "name": "Chair", "basis": "per_day", "rate": 25, "active": True, "gstRate": 18}],
        "customers": [{"id": "cust1", "name": "Customer One", "phone": "9999999999"}],
        "estimates": [{
            "id": "e%d" % i, "number": "EST-%03d" % (i + 1), "status": "draft",
            "items": [{"name": "Chair", "qty": 10, "days": 1, "rate": 25}], "terms": [],
        } for i in range(est_count)],
        "bills": [{
            "id": "b1", "number": "BILL-001", "estimateNumber": "EST-001",
            "items": [{"name": "Chair", "qty": 10, "days": 1, "rate": 25}],
            "payments": [{"id": "p1", "amount": 100, "mode": "Cash", "date": "2026-12-30"}],
        }],
        "nextEst": 5, "nextBill": 2, "_pkgMigrated": True, "_billDemoMigrated": True,
    }


class CloudTestBase(unittest.TestCase):
    def setUp(self):
        self.env_backup = {k: os.environ.get(k) for k in
                           ("BLOB_READ_WRITE_TOKEN", "BLOB_API_URL", "BLOB_STATE_PREFIX")}
        self.blob = MockBlob()
        os.environ["BLOB_READ_WRITE_TOKEN"] = self.blob.token
        os.environ["BLOB_API_URL"] = self.blob.url + "/api/blob"
        os.environ.pop("BLOB_STATE_PREFIX", None)
        self.client = cloud.BlobClient(self.blob.token, self.blob.url + "/api/blob")

    def tearDown(self):
        self.blob.close()
        for k, v in self.env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TestBlobClient(CloudTestBase):
    def test_missing_token_raises(self):
        with self.assertRaises(RuntimeError):
            cloud.BlobClient("")

    def test_put_and_get_roundtrip(self):
        info = self.client.put("event-billing/x.json", json.dumps({"text": "naam ₹"}).encode("utf-8"))
        self.assertTrue(info["etag"])
        self.assertEqual(json.loads(self.client.get(info["url"]).decode("utf-8")), {"text": "naam ₹"})

    def test_bad_token_fails(self):
        c = cloud.BlobClient("wrong", self.blob.url + "/api/blob")
        with self.assertRaises(RuntimeError):
            c.put("event-billing/x.json", b"{}")

    def test_etag_mismatch_raises_precondition(self):
        self.client.put("event-billing/x.json", b'{"a":1}')
        with self.assertRaises(cloud.PreconditionFailed):
            self.client.put("event-billing/x.json", b'{"a":2}', etag='"deadbeef"')

    def test_list_delete(self):
        for i in range(3):
            self.client.put("event-billing/backups/%02d.json" % i, b"{}")
        blobs = self.client.list("event-billing/backups/")
        self.assertEqual(len(blobs), 3)
        self.client.delete([b["url"] for b in blobs])
        self.assertEqual(self.client.list("event-billing/backups/"), [])


class TestStore(CloudTestBase):
    def test_fresh_db_not_initialized(self):
        info = cloud.get_state(self.client)
        self.assertEqual(info, {"initialized": False, "revision": 0, "updatedAt": None, "state": None})

    def test_save_and_get_roundtrip(self):
        state = make_state()
        res = cloud.save_state(self.client, state, base_revision=0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["revision"], 1)
        got = cloud.get_state(self.client)
        self.assertTrue(got["initialized"])
        self.assertEqual(got["revision"], 1)
        self.assertEqual(got["state"], state)
        self.assertEqual(got["updatedAt"], res["updatedAt"])

    def test_stale_or_missing_base_conflicts(self):
        cloud.save_state(self.client, make_state("First"), base_revision=0)
        with self.assertRaises(cloud.ConflictError) as ctx:
            cloud.save_state(self.client, make_state("Second"), base_revision=0)
        self.assertEqual(ctx.exception.revision, 1)
        self.assertEqual(ctx.exception.state["business"]["name"], "First")
        with self.assertRaises(cloud.ConflictError):
            cloud.save_state(self.client, make_state("No Base"), base_revision=None)
        cloud.save_state(self.client, make_state("Second"), base_revision=1)
        self.assertEqual(cloud.get_state(self.client)["revision"], 2)

    def test_uninitialized_ignores_base_value(self):
        res = cloud.save_state(self.client, make_state(), base_revision=99)
        self.assertEqual(res["revision"], 1)

    def test_bool_base_revision_rejected(self):
        cloud.save_state(self.client, make_state(), base_revision=0)
        with self.assertRaises(cloud.ValidationError):
            cloud.save_state(self.client, make_state(), base_revision=True)

    def test_validation_errors(self):
        bad = make_state()
        bad["business"]["name"] = "   "
        with self.assertRaises(cloud.ValidationError):
            cloud.save_state(self.client, bad, base_revision=0)
        bad = make_state()
        bad["estimates"].append(dict(bad["estimates"][0]))
        with self.assertRaises(cloud.ValidationError) as ctx:
            cloud.save_state(self.client, bad, base_revision=0)
        self.assertIn("duplicate id", str(ctx.exception))
        bad = make_state()
        bad["bills"][0]["payments"] = "not-a-list"
        with self.assertRaises(cloud.ValidationError):
            cloud.save_state(self.client, bad, base_revision=0)
        with self.assertRaises(cloud.ValidationError):
            cloud.save_state(self.client, "not-an-object", base_revision=0)
        self.assertFalse(cloud.get_state(self.client)["initialized"])

    def test_allow_missing_base_overwrites(self):
        cloud.save_state(self.client, make_state("First"), base_revision=0)
        res = cloud.save_state(self.client, make_state("Replaced"), allow_missing_base=True)
        self.assertEqual(res["revision"], 2)
        self.assertEqual(cloud.get_state(self.client)["state"]["business"]["name"], "Replaced")

    def test_backups_created_and_pruned(self):
        cloud.save_state(self.client, make_state("v1"), base_revision=0)
        for i in range(2, 25):  # 23 aur saves -> 23 backups -> 20 tak prune
            cloud.save_state(self.client, make_state("v%d" % i), base_revision=i - 1)
        self.assertEqual(cloud.get_state(self.client)["revision"], 24)
        self.assertEqual(self.blob.count("event-billing/backups/"), 20)
        names = self.blob.names("event-billing/backups/")
        revs = [int(n.split("/")[-1].split("-")[0]) for n in names]
        self.assertEqual(revs, list(range(4, 24)))  # sabse purane 3 (1,2,3) prune ho gaye
        newest = self.blob.read(names[-1])
        self.assertEqual(newest["state"]["business"]["name"], "v23")
        self.assertEqual(newest["reason"], "auto")

    def test_import_and_clear(self):
        cloud.save_state(self.client, make_state("First"), base_revision=0)
        res = cloud.import_state(self.client, make_state("Imported"))
        self.assertEqual(res["revision"], 2)
        self.assertEqual(cloud.get_state(self.client)["state"]["business"]["name"], "Imported")
        reasons = [self.blob.read(n)["reason"] for n in self.blob.names("event-billing/backups/")]
        self.assertEqual(reasons, ["import"])
        res = cloud.clear_state(self.client)
        self.assertTrue(res["cleared"])
        self.assertFalse(cloud.get_state(self.client)["initialized"])
        reasons = [self.blob.read(n)["reason"] for n in self.blob.names("event-billing/backups/")]
        self.assertEqual(reasons, ["import", "reset"])
        # clear on empty store is harmless
        self.assertTrue(cloud.clear_state(self.client)["cleared"])

    def test_import_on_empty_db(self):
        res = cloud.import_state(self.client, make_state("Fresh"))
        self.assertEqual(res["revision"], 1)
        self.assertEqual(self.blob.count("event-billing/backups/"), 0)

    def test_health_counts(self):
        h = cloud.health(self.client)
        self.assertFalse(h["initialized"])
        self.assertEqual(h["counts"], {})
        cloud.save_state(self.client, make_state(est_count=3), base_revision=0)
        h = cloud.health(self.client)
        self.assertTrue(h["ok"])
        self.assertEqual(h["storage"], "vercel-blob")
        self.assertEqual(h["revision"], 1)
        self.assertEqual(h["counts"], {
            "business": 1, "design": 1, "catalog_items": 1, "customers": 1,
            "estimates": 3, "estimate_items": 3, "bills": 1, "bill_items": 1, "payments": 1,
        })

    def test_state_document_shape(self):
        cloud.save_state(self.client, make_state(), base_revision=0)
        doc = self.blob.read("event-billing/state.json")
        self.assertEqual(doc["revision"], 1)
        self.assertEqual(doc["state"]["business"]["name"], "Anvi Events")
        self.assertIn("updatedAt", doc)
        # Non-ASCII (₹, Hindi) UTF-8 me safe hai
        cloud.save_state(self.client, make_state("श्री गणेश इवेंट्स ₹"), base_revision=1)
        doc = self.blob.read("event-billing/state.json")
        self.assertEqual(doc["state"]["business"]["name"], "श्री गणेश इवेंट्स ₹")

    def test_corrupt_state_document_is_not_initialized(self):
        self.client.put("event-billing/state.json", b'{"nonsense": true}')
        self.assertFalse(cloud.get_state(self.client)["initialized"])
        cloud.save_state(self.client, make_state("Recovered"), base_revision=0)
        self.assertEqual(cloud.get_state(self.client)["state"]["business"]["name"], "Recovered")


class TestHandlerHTTP(CloudTestBase):
    """api/index.py ka `handler` asli HTTP server ki tarah chala kar routes test karo."""

    def setUp(self):
        super().setUp()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), cloud.handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        super().tearDown()

    def req(self, method, route, payload=None, query="", raw_body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        url = "/api/index?route=" + route + (("&" + query) if query else "")
        body = None
        headers = {}
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        elif raw_body is not None:
            body = raw_body
            headers["Content-Type"] = "application/json"
        conn.request(method, url, body=body, headers=headers)
        resp = conn.getresponse()
        data = resp.read()
        out_headers = dict(resp.getheaders())
        conn.close()
        try:
            parsed = json.loads(data.decode("utf-8"))
        except ValueError:
            parsed = data
        return resp.status, parsed, out_headers

    def test_unknown_route_404(self):
        status, data, _ = self.req("GET", "nope")
        self.assertEqual(status, 404)
        self.assertFalse(data["ok"])

    def test_first_run_and_save_flow(self):
        status, data, _ = self.req("GET", "state")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"initialized": False, "revision": 0, "updatedAt": None, "state": None})

        state = make_state("Sunrise Events")
        status, data, _ = self.req("PUT", "state", {"state": state, "baseRevision": 0})
        self.assertEqual(status, 200, data)
        self.assertTrue(data["ok"])
        self.assertEqual(data["revision"], 1)
        self.assertTrue(data["updatedAt"])

        status, data, _ = self.req("GET", "state")
        self.assertEqual(status, 200)
        self.assertEqual(data["revision"], 1)
        self.assertEqual(data["state"], state)

        status, data, _ = self.req("GET", "health")
        self.assertEqual(status, 200)
        self.assertEqual(data["storage"], "vercel-blob")
        self.assertTrue(data["initialized"])
        self.assertEqual(data["counts"]["estimates"], 1)

    def test_put_conflict_409_with_latest(self):
        self.req("PUT", "state", {"state": make_state("Winner"), "baseRevision": 0})
        status, data, _ = self.req("PUT", "state", {"state": make_state("Loser"), "baseRevision": 0})
        self.assertEqual(status, 409)
        self.assertFalse(data["ok"])
        self.assertEqual(data["error"], "conflict")
        self.assertEqual(data["revision"], 1)
        self.assertEqual(data["state"]["business"]["name"], "Winner")

    def test_put_missing_base_409_when_initialized(self):
        self.req("PUT", "state", {"state": make_state("First"), "baseRevision": 0})
        status, data, _ = self.req("PUT", "state", {"state": make_state("Second")})
        self.assertEqual(status, 409)
        self.assertEqual(data["revision"], 1)

    def test_put_raw_state_with_query_base(self):
        self.req("PUT", "state", {"state": make_state("First"), "baseRevision": 0})
        status, data, _ = self.req("PUT", "state", make_state("Second"), query="baseRevision=1")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["revision"], 2)
        status, data, _ = self.req("PUT", "state", make_state("Third"), query="baseRevision=abc")
        self.assertEqual(status, 400)

    def test_put_validation_errors(self):
        bad = make_state()
        bad["business"]["name"] = ""
        status, data, _ = self.req("PUT", "state", {"state": bad, "baseRevision": 0})
        self.assertEqual(status, 400)
        self.assertIn("business.name", data["error"])
        status, data, _ = self.req("PUT", "state", {"state": make_state(), "baseRevision": True})
        self.assertEqual(status, 400)
        status, data, _ = self.req("PUT", "state", {"state": make_state(), "baseRevision": "x"})
        self.assertEqual(status, 400)
        status, data, _ = self.req("PUT", "state", {"nothing": 1})
        self.assertEqual(status, 400)
        status, data, _ = self.req("PUT", "state", raw_body=b"")
        self.assertEqual(status, 400)
        status, data, _ = self.req("PUT", "state", raw_body=b"{bad json")
        self.assertEqual(status, 400)

    def test_put_body_too_large_413(self):
        status, data, _ = self.req("PUT", "state", raw_body=b"x" * 10)
        self.assertEqual(status, 400)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest("PUT", "/api/index?route=state")
        conn.putheader("Content-Length", str(cloud.MAX_BODY + 1))
        conn.endheaders()
        resp = conn.getresponse()
        data = json.loads(resp.read().decode("utf-8"))
        conn.close()
        self.assertEqual(resp.status, 413)
        self.assertFalse(data["ok"])

    def test_post_state_alias(self):
        status, data, _ = self.req("POST", "state", {"state": make_state("Via Post"), "baseRevision": 0})
        self.assertEqual(status, 200)
        self.assertEqual(data["revision"], 1)

    def test_import_and_export(self):
        self.req("PUT", "state", {"state": make_state("First"), "baseRevision": 0})
        status, data, _ = self.req("POST", "import", make_state("Imported"))
        self.assertEqual(status, 200, data)
        self.assertEqual(data["revision"], 2)
        status, data, _ = self.req("POST", "import", {"state": make_state("Wrapped Import")})
        self.assertEqual(status, 200)
        self.assertEqual(data["revision"], 3)

        status, data, headers = self.req("GET", "export")
        self.assertEqual(status, 200)
        self.assertEqual(data["business"]["name"], "Wrapped Import")
        self.assertIn("attachment; filename=\"event-billing-backup-", headers.get("Content-Disposition", ""))
        self.assertEqual(headers.get("Cache-Control"), "no-store")

    def test_export_empty_404(self):
        status, data, _ = self.req("GET", "export")
        self.assertEqual(status, 404)

    def test_clear_via_delete(self):
        self.req("PUT", "state", {"state": make_state("First"), "baseRevision": 0})
        status, data, _ = self.req("DELETE", "state")
        self.assertEqual(status, 200)
        self.assertTrue(data["cleared"])
        status, data, _ = self.req("GET", "state")
        self.assertEqual(data["initialized"], False)
        self.assertEqual(data["revision"], 0)

    def test_method_not_allowed(self):
        for route, method in (("health", "PUT"), ("export", "POST"), ("import", "GET"), ("state", "PATCH")):
            status, data, _ = self.req(method, route)
            self.assertEqual(status, 405 if route != "state" else 501, (route, method, data))

    def test_missing_env_returns_500(self):
        os.environ.pop("BLOB_READ_WRITE_TOKEN", None)
        status, data, _ = self.req("GET", "state")
        self.assertEqual(status, 500)
        self.assertIn("BLOB_READ_WRITE_TOKEN", data["error"])


if __name__ == "__main__":
    unittest.main()
