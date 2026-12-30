"""Vercel serverless API — Event Billing (cloud storage on Vercel Blob).

Local `python server.py` normalized SQLite (`db.py`) use karta hai. Vercel ke
serverless function ke paas persistent disk nahi hoti, isliye yahan wahi app
state Vercel Blob (private store) me JSON document ke roop me save hota hai —
optimistic concurrency ke liye blob ETag + monotonic revision. Backups bhi
Blob me rakhe jaate hain (last 20). Sab kuch Python stdlib se, bina kisi pip
package ke.

Frontend ka API contract bilkul same hai:
GET/PUT/POST/DELETE /api/state, GET /api/health, GET /api/export, POST /api/import.

Vercel par ye ek hi function file hai; `vercel.json` ke rewrites
`/api/state|health|export|import` ko `/api/index?route=...` par bhejte hain.
"""
import base64
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

MAX_BODY = 25 * 1024 * 1024
KEEP_BACKUPS = 20
_API_URL = "https://vercel.com/api/blob"
_API_VERSION = "13"


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class ValidationError(ValueError):
    """State JSON valid nahi hai (400)."""


class ConflictError(Exception):
    """Doosre tab/client ne pehle save kar diya (409)."""

    def __init__(self, revision, updated_at, state):
        super().__init__("revision mismatch")
        self.revision = revision
        self.updated_at = updated_at
        self.state = state


def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _jdump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# ---- validation (same rules as db.py) -------------------------------------------
def validate_state(state):
    if not isinstance(state, dict):
        raise ValidationError("state must be a JSON object")
    biz = state.get("business")
    if not isinstance(biz, dict):
        raise ValidationError("business must be an object")
    name = biz.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("business.name must be a non-empty string")
    if "design" in state and state["design"] is not None and not isinstance(state["design"], dict):
        raise ValidationError("design must be an object")
    for key in ("catalog", "customers", "estimates", "bills"):
        arr = state.get(key, [])
        if not isinstance(arr, list):
            raise ValidationError("%s must be a list" % key)
        seen = set()
        for i, obj in enumerate(arr):
            if not isinstance(obj, dict):
                raise ValidationError("%s[%d] must be an object" % (key, i))
            oid = obj.get("id")
            if not isinstance(oid, str) or not oid:
                raise ValidationError("%s[%d].id must be a non-empty string" % (key, i))
            if oid in seen:
                raise ValidationError("duplicate id in %s: %s" % (key, oid))
            seen.add(oid)
    for key in ("estimates", "bills"):
        for i, obj in enumerate(state.get(key, [])):
            items = obj.get("items", [])
            if not isinstance(items, list) or any(not isinstance(it, dict) for it in items):
                raise ValidationError("%s[%d].items must be a list of objects" % (key, i))
            if "components" in obj and obj["components"] is not None and not isinstance(obj["components"], list):
                raise ValidationError("%s[%d].components must be a list" % (key, i))
    for i, cat in enumerate(state.get("catalog", [])):
        if "components" in cat and cat["components"] is not None and not isinstance(cat["components"], list):
            raise ValidationError("catalog[%d].components must be a list" % i)
    for i, bill in enumerate(state.get("bills", [])):
        pays = bill.get("payments", [])
        if not isinstance(pays, list) or any(not isinstance(p, dict) for p in pays):
            raise ValidationError("bills[%d].payments must be a list of objects" % i)


# ---- Vercel Blob REST client (stdlib only) --------------------------------------
class PreconditionFailed(Exception):
    """Blob ETag match fail — koi aur writer pehle likh chuka (412)."""


class BlobClient:
    def __init__(self, token, api_url=None):
        if not token:
            raise RuntimeError("BLOB_READ_WRITE_TOKEN missing")
        self.token = token
        self.api_url = (api_url or os.environ.get("BLOB_API_URL") or _API_URL).rstrip("/")

    # low level -------------------------------------------------------------
    def _request(self, method, path, body=None, headers=None, url=None):
        hdrs = {"x-api-version": _API_VERSION}
        # Private store: blob URL reads bhi authorized honi chahiye.
        hdrs["authorization"] = "Bearer " + self.token
        hdrs.update(headers or {})
        req = urllib.request.Request(
            (url or self.api_url) + path, data=body, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read()
            finally:
                exc.close()
            if exc.code == 412:
                raise PreconditionFailed()
            raise RuntimeError("Blob HTTP %s: %s" % (exc.code, raw[:300].decode("utf-8", "replace")))

    # api -------------------------------------------------------------------
    def put(self, pathname, data, etag=None, content_type="application/json"):
        headers = {
            "x-vercel-blob-access": "private",
            "x-add-random-suffix": "0",
            "x-allow-overwrite": "1",
            "x-content-type": content_type,
            "x-cache-control-max-age": "0",
        }
        if etag:
            headers["x-if-match"] = etag
        status, raw = self._request(
            "PUT", "?pathname=" + urllib.parse.quote(pathname), body=data, headers=headers)
        return json.loads(raw or b"{}")

    def list(self, prefix, limit=100):
        out = []
        cursor = None
        while True:
            query = "?prefix=%s&limit=%d&mode=expanded" % (urllib.parse.quote(prefix), min(limit, 100))
            if cursor:
                query += "&cursor=" + urllib.parse.quote(cursor)
            status, raw = self._request("GET", query)
            data = json.loads(raw or b"{}")
            out.extend(data.get("blobs") or [])
            cursor = data.get("cursor")
            if not data.get("hasMore") or not cursor or len(out) >= limit:
                break
        return out

    def get(self, url):
        status, raw = self._request("GET", "", url=url)
        return raw

    def delete(self, urls):
        if not urls:
            return
        self._request(
            "POST", "/delete", body=json.dumps({"urls": list(urls)}).encode("utf-8"),
            headers={"content-type": "application/json"})


def client_from_env():
    return BlobClient(os.environ.get("BLOB_READ_WRITE_TOKEN", ""))


def _diag():
    import hashlib
    tok = os.environ.get("BLOB_READ_WRITE_TOKEN", "") or ""
    return {
        "token_len": len(tok),
        "token_sha": hashlib.sha256(tok.encode()).hexdigest()[:12],
        "store_id": os.environ.get("BLOB_STORE_ID"),
        "has_oidc": bool(os.environ.get("VERCEL_OIDC_TOKEN")),
    }


# ---- store ----------------------------------------------------------------------
def _prefix():
    return (os.environ.get("BLOB_STATE_PREFIX") or "event-billing").strip("/")


def _state_path():
    return _prefix() + "/state.json"


def _backup_prefix():
    return _prefix() + "/backups/"


def _read_blob(client, blob):
    raw = client.get(blob["url"])
    return json.loads(raw.decode("utf-8"))


def _read_state(client):
    """Returns {state, revision, updatedAt, etag} ya None."""
    for blob in client.list(_state_path(), limit=10):
        if blob.get("pathname") == _state_path():
            doc = _read_blob(client, blob)
            if not isinstance(doc, dict) or "state" not in doc:
                return None
            return {
                "state": doc.get("state"),
                "revision": int(doc.get("revision") or 0),
                "updatedAt": doc.get("updatedAt"),
                "etag": blob.get("etag"),
            }
    return None


def _write_state(client, row, new_rev, now, state):
    client.put(
        _state_path(),
        _jdump({"revision": new_rev, "updatedAt": now, "state": state}).encode("utf-8"),
        etag=row["etag"] if row is not None else None)


def _backup_state(client, state, revision, reason):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = "%s%012d-%s.json" % (_backup_prefix(), revision, stamp)
    client.put(path, _jdump({
        "revision": revision,
        "reason": reason,
        "createdAt": _now_iso(),
        "state": state,
    }).encode("utf-8"))
    blobs = sorted(client.list(_backup_prefix(), limit=200), key=lambda b: b.get("pathname") or "")
    extra = blobs[:-KEEP_BACKUPS] if len(blobs) > KEEP_BACKUPS else []
    if extra:
        client.delete([b["url"] for b in extra])


def _parse_base(base_revision):
    if base_revision is None:
        return None
    if isinstance(base_revision, bool):
        raise ValidationError("baseRevision must be an integer")
    try:
        return int(base_revision)
    except (TypeError, ValueError):
        raise ValidationError("baseRevision must be an integer")


def get_state(client):
    row = _read_state(client)
    if row is None:
        return {"initialized": False, "revision": 0, "updatedAt": None, "state": None}
    return {"initialized": True, "revision": row["revision"], "updatedAt": row["updatedAt"], "state": row["state"]}


def save_state(client, state, base_revision=None, allow_missing_base=False):
    """Validate + save. Returns {ok, revision, updatedAt}. Raises ValidationError / ConflictError."""
    validate_state(state)
    base_rev = _parse_base(base_revision)
    row = _read_state(client)
    initialized = row is not None
    cur_rev = row["revision"] if initialized else 0
    if initialized and not allow_missing_base:
        if base_rev is None or base_rev != cur_rev:
            raise ConflictError(cur_rev, row["updatedAt"], row["state"])
    new_rev = cur_rev + 1
    now = _now_iso()
    try:
        _write_state(client, row, new_rev, now, state)
    except PreconditionFailed:
        latest = _read_state(client)
        if latest is None:
            raise ConflictError(0, None, None)
        raise ConflictError(latest["revision"], latest["updatedAt"], latest["state"])
    if row is not None:
        try:
            _backup_state(client, row["state"], cur_rev, "auto")
        except Exception:
            pass
    return {"ok": True, "revision": new_rev, "updatedAt": now}


def import_state(client, state):
    validate_state(state)
    for _ in range(4):
        row = _read_state(client)
        cur_rev = row["revision"] if row else 0
        new_rev = cur_rev + 1
        now = _now_iso()
        try:
            _write_state(client, row, new_rev, now, state)
        except PreconditionFailed:
            continue
        if row is not None:
            try:
                _backup_state(client, row["state"], cur_rev, "import")
            except Exception:
                pass
        return {"ok": True, "revision": new_rev, "updatedAt": now}
    raise RuntimeError("import could not be saved (concurrent writes)")


def clear_state(client):
    row = _read_state(client)
    if row is not None:
        try:
            _backup_state(client, row["state"], row["revision"], "reset")
        except Exception:
            pass
        client.delete([b["url"] for b in client.list(_state_path(), limit=10)
                       if b.get("pathname") == _state_path()])
    return {"ok": True, "cleared": True}


def _counts(state):
    state = state or {}
    estimates = state.get("estimates") or []
    bills = state.get("bills") or []
    return {
        "business": 1 if state.get("business") else 0,
        "design": 1 if state.get("design") else 0,
        "catalog_items": len(state.get("catalog") or []),
        "customers": len(state.get("customers") or []),
        "estimates": len(estimates),
        "estimate_items": sum(len(e.get("items") or []) for e in estimates if isinstance(e, dict)),
        "bills": len(bills),
        "bill_items": sum(len(b.get("items") or []) for b in bills if isinstance(b, dict)),
        "payments": sum(len(b.get("payments") or []) for b in bills if isinstance(b, dict)),
    }


def health(client):
    row = _read_state(client)
    return {
        "ok": True,
        "app": "event-billing",
        "storage": "vercel-blob",
        "schemaVersion": 1,
        "initialized": row is not None,
        "revision": row["revision"] if row else 0,
        "updatedAt": row["updatedAt"] if row else None,
        "counts": _counts(row["state"]) if row else {},
    }


# ---- HTTP helpers ---------------------------------------------------------------
def send_json(handler, status, payload, headers=None):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    for k, v in (headers or {}).items():
        handler.send_header(k, v)
    handler.end_headers()
    handler.wfile.write(body)


def read_json(handler):
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        raise ApiError(400, "invalid Content-Length")
    if length <= 0:
        raise ApiError(400, "empty request body")
    if length > MAX_BODY:
        raise ApiError(413, "request body too large")
    raw = handler.rfile.read(length)
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ApiError(400, "invalid JSON: %s" % exc)


# ---- route handlers -------------------------------------------------------------
def handle_state(handler, method, query=""):
    try:
        client = client_from_env()
        if method == "GET":
            return send_json(handler, 200, get_state(client))
        if method in ("PUT", "POST"):
            payload = read_json(handler)
            base_rev = None
            if isinstance(payload, dict) and "business" in payload and "state" not in payload:
                state = payload
                qs = parse_qs(query or "")
                if "baseRevision" in qs:
                    try:
                        base_rev = int(qs["baseRevision"][0])
                    except (TypeError, ValueError):
                        raise ApiError(400, "baseRevision must be an integer")
            elif isinstance(payload, dict) and "state" in payload:
                state = payload.get("state")
                base_rev = payload.get("baseRevision")
                if base_rev is not None and (isinstance(base_rev, bool) or not isinstance(base_rev, (int, float))):
                    raise ApiError(400, "baseRevision must be an integer")
            else:
                raise ApiError(400, "body must be {state, baseRevision}")
            try:
                res = save_state(client, state, base_revision=base_rev)
            except ValidationError as exc:
                raise ApiError(400, str(exc))
            except ConflictError as exc:
                return send_json(handler, 409, {
                    "ok": False,
                    "error": "conflict",
                    "message": "Server par naya data save ho chuka hai (doosra tab?). Latest state diya gaya hai.",
                    "revision": exc.revision,
                    "updatedAt": exc.updated_at,
                    "state": exc.state,
                })
            return send_json(handler, 200, res)
        if method == "DELETE":
            return send_json(handler, 200, clear_state(client))
        raise ApiError(405, "method not allowed")
    except ApiError as exc:
        send_json(handler, exc.status, {"ok": False, "error": exc.message})
    except Exception as exc:  # pragma: no cover - defensive
        send_json(handler, 500, {"ok": False, "error": "server error: %s" % exc})


def handle_diag(handler, method):
    import hashlib
    import traceback
    out = {"ok": True}
    try:
        tok = os.environ.get("BLOB_READ_WRITE_TOKEN", "") or ""
        out["token_len"] = len(tok)
        out["token_sha"] = hashlib.sha256(tok.encode()).hexdigest()[:12]
        out["token_prefix"] = tok[:20]
        out["store_id"] = os.environ.get("BLOB_STORE_ID")
        out["blob_env_keys"] = sorted(k for k in os.environ if "BLOB" in k)
        out["vercel_env"] = os.environ.get("VERCEL_ENV")
        try:
            client = client_from_env()
            out["api_url"] = client.api_url
            out["list"] = client.list("event-billing/", limit=5)
        except Exception as exc:
            out["probe_error"] = "%s: %s" % (type(exc).__name__, exc)
            out["trace"] = traceback.format_exc()[-1200:]
    except Exception as exc:
        out["error"] = str(exc)
    send_json(handler, 200, out)


def handle_health(handler, method):
    try:
        if method != "GET":
            raise ApiError(405, "method not allowed")
        send_json(handler, 200, health(client_from_env()))
    except ApiError as exc:
        send_json(handler, exc.status, {"ok": False, "error": exc.message})
    except Exception as exc:  # pragma: no cover
        send_json(handler, 500, {"ok": False, "error": "server error: %s" % exc})


def handle_export(handler, method):
    try:
        if method != "GET":
            raise ApiError(405, "method not allowed")
        data = get_state(client_from_env())
        if not data["initialized"]:
            raise ApiError(404, "no data to export")
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        body = json.dumps(data["state"], ensure_ascii=False, indent=2).encode("utf-8")
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Content-Disposition", 'attachment; filename="event-billing-backup-%s.json"' % stamp)
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(body)
    except ApiError as exc:
        send_json(handler, exc.status, {"ok": False, "error": exc.message})
    except Exception as exc:  # pragma: no cover
        send_json(handler, 500, {"ok": False, "error": "server error: %s" % exc})


def handle_import(handler, method):
    try:
        if method != "POST":
            raise ApiError(405, "method not allowed")
        payload = read_json(handler)
        state = payload.get("state") if isinstance(payload, dict) and "state" in payload else payload
        try:
            res = import_state(client_from_env(), state)
        except ValidationError as exc:
            raise ApiError(400, str(exc))
        send_json(handler, 200, res)
    except ApiError as exc:
        send_json(handler, exc.status, {"ok": False, "error": exc.message})
    except Exception as exc:  # pragma: no cover
        send_json(handler, 500, {"ok": False, "error": "server error: %s" % exc})


# ---- Vercel entrypoint ----------------------------------------------------------
class handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _dispatch(self, method):
        parsed = urlparse(self.path)
        route = (parse_qs(parsed.query).get("route") or [""])[0]
        if route == "state":
            return handle_state(self, method, parsed.query)
        if route == "health":
            return handle_health(self, method)
        if route == "export":
            return handle_export(self, method)
        if route == "import":
            return handle_import(self, method)
        return send_json(self, 404, {"ok": False, "error": "not found"})

    def do_GET(self):
        self._dispatch("GET")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")
