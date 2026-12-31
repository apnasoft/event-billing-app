"""Vercel serverless API — Event Billing (cloud storage on Vercel Blob).

Same REST contract as the local Python server (server.py), but serverless: the
function has no persistent disk, so app state and auth data live in a private
Vercel Blob store.

Important: Vercel Blob's CDN can serve a previously cached copy of a blob for
some seconds after that same pathname is overwritten, so this module NEVER
overwrites a blob in place. Every write creates a new immutable blob with a
unique pathname; the latest version is found via Blob `list` (which is
immediately consistent), and old versions are deleted afterwards.

Blob layout (prefix = BLOB_STATE_PREFIX or "event-billing"):
    <base>/state/<rev:012d>-<rand>.json       current state + backups-able history
    <base>/backups/<rev>-<stamp>-<reason>.json last 10 backups
    <base>/users/<username>/state/...         per-user ("user" role) state
    <prefix>/auth/users/<username>/<ver>.json user versions (latest wins)
    <prefix>/auth/sessions/<token_hash>.json  immutable session documents
    <prefix>/auth/attempts/<user>/<ip>/...    login failure records (lockout)

Concurrency: deterministic winner = highest (revision, pathname) tuple;
a stale baseRevision returns 409 with the latest state (same as local server).

Everything here is Python stdlib only (no pip dependencies).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, unquote, urlparse

# ---- limits / constants -------------------------------------------------------
MAX_BODY = 16 * 1024 * 1024
KEEP_BACKUPS = 10
LIST_LIMIT = 5000
_API_URL = "https://vercel.com/api/blob"
_API_VERSION = "13"
SESSION_COOKIE = "eb_session"

ROLES = ("admin", "manager", "user")
ROLE_LABELS = {"admin": "Admin", "manager": "Manager", "user": "User"}
PBKDF2_ROUNDS = 200_000
SESSION_TTL_SEC = 60 * 60 * 12
MAX_LOGIN_FAILURES = 8
LOGIN_LOCK_SEC = 15 * 60
USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
MIN_PASSWORD_LEN = 6

DEFAULT_USERS = (
    ("admin", "admin123", "admin"),
    ("manager", "manager123", "manager"),
    ("user", "user123", "user"),
)

PERMISSIONS = {
    "admin":   {"data:read", "data:write", "data:import", "data:reset", "data:export",
                "users:read", "users:write", "settings:write", "design:write"},
    "manager": {"data:read", "data:write", "data:export",
                "settings:write", "design:write"},
    "user":    {"data:read", "data:write"},
}


# ---- errors -------------------------------------------------------------------
class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class AuthError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class ValidationError(ValueError):
    pass


class ConflictError(Exception):
    def __init__(self, revision, updated_at, state):
        super().__init__("revision mismatch")
        self.revision = revision
        self.updated_at = updated_at
        self.state = state


class PreconditionFailed(Exception):
    """Blob ETag/overwrite precondition failed — someone else wrote first."""


class BlobHttpError(RuntimeError):
    """Non-2xx response from the Vercel Blob API (keeps the HTTP status)."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


# ---- small helpers ------------------------------------------------------------
def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _jdump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _ts():
    return int(time.time())


def _unique():
    return secrets.token_hex(6)


# ---- Vercel Blob REST client (stdlib only) -------------------------------------
class BlobClient:
    def __init__(self, token, api_url=None):
        if not token:
            raise RuntimeError("BLOB_READ_WRITE_TOKEN missing")
        self.token = token
        self.api_url = (api_url or os.environ.get("BLOB_API_URL") or _API_URL).rstrip("/")

    def _request(self, method, path, body=None, headers=None, url=None):
        hdrs = {"x-api-version": _API_VERSION}
        # Private store: blob reads require the bearer token too.
        hdrs["authorization"] = "Bearer " + self.token
        hdrs.update(headers or {})
        req = urllib.request.Request(
            (url or self.api_url) + path, data=body, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read()
            finally:
                exc.close()
            if exc.code in (409, 412):
                raise PreconditionFailed()
            if exc.code == 400 and b"blob already exists" in raw.lower():
                # Vercel Blob reports a failed allowOverwrite=False create as 400.
                raise PreconditionFailed()
            raise BlobHttpError(exc.code, "Blob HTTP %s: %s" % (
                exc.code, raw[:300].decode("utf-8", "replace")))

    def put(self, pathname, data, etag=None, content_type="application/json",
            allow_overwrite=False):
        headers = {
            "x-vercel-blob-access": "private",
            "x-add-random-suffix": "0",
            "x-allow-overwrite": "1" if (allow_overwrite or etag) else "0",
            "x-content-type": content_type,
        }
        if etag:
            headers["x-if-match"] = etag
        status, raw = self._request(
            "PUT", "?pathname=" + urllib.parse.quote(pathname),
            body=data, headers=headers)
        return json.loads(raw or b"{}")

    def list(self, prefix, limit=100):
        out = []
        cursor = None
        while True:
            query = "?prefix=%s&limit=%d&mode=expanded" % (
                urllib.parse.quote(prefix), min(limit - len(out), 100))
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
        urls = list(urls or [])
        if not urls:
            return
        self._request(
            "POST", "/delete", body=json.dumps({"urls": urls}).encode("utf-8"),
            headers={"content-type": "application/json"})


def client_from_env():
    return BlobClient(os.environ.get("BLOB_READ_WRITE_TOKEN", ""))


# ---- blob helpers -------------------------------------------------------------
def _prefix():
    return (os.environ.get("BLOB_STATE_PREFIX") or "event-billing").strip("/")


def _get_json(client, blob, retries=5):
    """Read a JSON blob document.

    A blob URL can briefly return 404 / stale errors right after the blob is
    created (CDN propagation), so retry transient failures with a short backoff.
    """
    last_exc = None
    for attempt in range(retries):
        try:
            raw = client.get(blob["url"])
            return json.loads(raw.decode("utf-8"))
        except BlobHttpError as exc:
            if exc.status not in (404, 429) and exc.status < 500:
                raise
            last_exc = exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
        if attempt < retries - 1:
            time.sleep(0.25 * (attempt + 1))
    raise last_exc


def _list_all(client, prefix):
    return client.list(prefix, limit=LIST_LIMIT)


# ---- state store (immutable versions, latest = highest rev/pathname) -----------
def _scope_base(scope):
    base = _prefix()
    return base + ("/users/" + scope if scope else "")


def _state_prefix(scope):
    return _scope_base(scope) + "/state/"


def _backup_prefix(scope):
    return _scope_base(scope) + "/backups/"


def _state_entries(client, scope):
    """[(revision, blob)] from versioned state blob pathnames."""
    prefix = _state_prefix(scope)
    out = []
    for blob in _list_all(client, prefix):
        name = (blob.get("pathname") or "").rsplit("/", 1)[-1]
        m = re.match(r"^(\d{12})-", name)
        if m:
            out.append((int(m.group(1)), blob))
    return out


def _sorted_state_entries(client, scope):
    entries = _state_entries(client, scope)
    entries.sort(key=lambda e: (e[0], e[1].get("pathname") or ""))
    return entries


def _latest_state(client, scope):
    """Returns {state, revision, updatedAt, blob} or None."""
    entries = _sorted_state_entries(client, scope)
    if not entries:
        return None
    rev, blob = entries[-1]
    doc = _get_json(client, blob)
    if not isinstance(doc, dict) or "state" not in doc:
        return None
    return {
        "state": doc.get("state"),
        "revision": int(doc.get("revision") or rev),
        "updatedAt": doc.get("updatedAt"),
        "blob": blob,
    }


def _write_state_version(client, scope, new_rev, now, state):
    path = "%s%012d-%s.json" % (_state_prefix(scope), new_rev, _unique())
    put = client.put(path, _jdump({
        "revision": new_rev, "updatedAt": now, "state": state,
    }).encode("utf-8"), allow_overwrite=False)
    # The response carries the authoritative pathname (suffix is disabled, so it
    # matches `path`; fall back to our own path if the API omits it).
    return put.get("pathname") or path, put.get("url")


def _winner_check(client, scope, my_path, my_rev):
    """Return (is_winner, winning_rev, winning_blob, entries)."""
    entries = _sorted_state_entries(client, scope)
    if not entries:
        return True, my_rev, None, entries
    win_rev, win_blob = entries[-1]
    if win_blob.get("pathname") == my_path:
        return True, win_rev, win_blob, entries
    return False, win_rev, win_blob, entries


def _prune_state_versions(client, scope, my_path, my_rev, entries=None):
    entries = entries if entries is not None else _state_entries(client, scope)
    stale = [b["url"] for rev, b in entries
             if (rev, b.get("pathname") or "") < (my_rev, my_path)]
    if stale:
        try:
            client.delete(stale)
        except Exception:
            pass


def _backup_state(client, scope, state, revision, reason):
    prefix = _backup_prefix(scope)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = "%s%012d-%s-%s-%s.json" % (prefix, revision, stamp, reason, _unique())
    client.put(path, _jdump({
        "revision": revision,
        "reason": reason,
        "createdAt": _now_iso(),
        "state": state,
    }).encode("utf-8"), allow_overwrite=False)
    blobs = sorted(_list_all(client, prefix), key=lambda b: b.get("pathname") or "")
    extra = blobs[:-KEEP_BACKUPS] if len(blobs) > KEEP_BACKUPS else []
    if extra:
        client.delete([b["url"] for b in extra])


# ---- state validation (same rules as db.py) ------------------------------------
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


def _parse_base(base_revision):
    if base_revision is None:
        return None
    if isinstance(base_revision, bool):
        raise ValidationError("baseRevision must be an integer")
    try:
        return int(base_revision)
    except (TypeError, ValueError):
        raise ValidationError("baseRevision must be an integer")


def get_state(client, scope=""):
    row = _latest_state(client, scope)
    if row is None:
        return {"initialized": False, "revision": 0, "updatedAt": None, "state": None}
    return {"initialized": True, "revision": row["revision"],
            "updatedAt": row["updatedAt"], "state": row["state"]}


def save_state(client, scope, state, base_revision=None, allow_missing_base=False):
    validate_state(state)
    base_rev = _parse_base(base_revision)
    row = _latest_state(client, scope)
    initialized = row is not None
    cur_rev = row["revision"] if initialized else 0
    if initialized and not allow_missing_base:
        if base_rev is None or base_rev != cur_rev:
            raise ConflictError(cur_rev, row["updatedAt"], row["state"])
    new_rev = cur_rev + 1
    now = _now_iso()
    my_path, my_url = _write_state_version(client, scope, new_rev, now, state)
    is_winner, win_rev, win_blob, entries = _winner_check(client, scope, my_path, new_rev)
    if not is_winner:
        # Someone else committed the same revision first; treat as conflict.
        try:
            client.delete([my_url or ""] if my_url else [])
        except Exception:
            pass
        try:
            doc = _get_json(client, win_blob)
            raise ConflictError(int(doc.get("revision") or win_rev),
                                doc.get("updatedAt"), doc.get("state"))
        except ConflictError:
            raise
        except Exception:
            raise ConflictError(win_rev, None, None)
    _prune_state_versions(client, scope, my_path, new_rev, entries)
    if row is not None:
        try:
            _backup_state(client, scope, row["state"], cur_rev, "auto")
        except Exception:
            pass
    return {"ok": True, "revision": new_rev, "updatedAt": now}


def import_state(client, scope, state):
    validate_state(state)
    for _ in range(6):
        row = _latest_state(client, scope)
        cur_rev = row["revision"] if row else 0
        new_rev = cur_rev + 1
        now = _now_iso()
        my_path, my_url = _write_state_version(client, scope, new_rev, now, state)
        is_winner, _win_rev, _win_blob, entries = _winner_check(client, scope, my_path, new_rev)
        if not is_winner:
            try:
                if my_url:
                    client.delete([my_url])
            except Exception:
                pass
            continue
        _prune_state_versions(client, scope, my_path, new_rev, entries)
        if row is not None:
            try:
                _backup_state(client, scope, row["state"], cur_rev, "import")
            except Exception:
                pass
        return {"ok": True, "revision": new_rev, "updatedAt": now}
    raise RuntimeError("import could not be saved (concurrent writes)")


def clear_state(client, scope):
    row = _latest_state(client, scope)
    if row is not None:
        try:
            _backup_state(client, scope, row["state"], row["revision"], "reset")
        except Exception:
            pass
        entries = _state_entries(client, scope)
        urls = [b["url"] for _rev, b in entries]
        if urls:
            client.delete(urls)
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


def health(client, scope):
    row = _latest_state(client, scope)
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


# ---- auth (immutable user versions, session blobs, attempt blobs) ---------------
def hash_password(password):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return "pbkdf2_sha256${}${}${}".format(PBKDF2_ROUNDS, salt.hex(), dk.hex())


def verify_password(password, stored):
    try:
        algo, rounds, salt_hex, hash_hex = (stored or "").split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                                 bytes.fromhex(salt_hex), int(rounds))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (TypeError, ValueError):
        return False


def validate_username(username):
    u = (username or "").strip()
    if not USERNAME_RE.match(u):
        raise AuthError(400, "Username 3–32 characters, sirf letters, digits, _ . -")
    return u


def validate_password(password, confirm=None):
    p = password or ""
    if len(p) < MIN_PASSWORD_LEN:
        raise AuthError(400, "Password kam se kam %d characters" % MIN_PASSWORD_LEN)
    if confirm is not None and p != confirm:
        raise AuthError(400, "Password aur confirmation match nahi kar rahe")
    return p


def validate_role(role):
    r = (role or "").strip().lower()
    if r not in ROLES:
        raise AuthError(400, "Role admin / manager / user me se hona chahiye")
    return r


def user_public(row):
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "roleLabel": ROLE_LABELS.get(row["role"], row["role"]),
        "active": bool(row["active"]),
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
    }


def auth_require(role, permission):
    if permission not in PERMISSIONS.get(role, set()):
        raise AuthError(403, "Is role ke paas is action ki permission nahi hai")


# -- paths -----------------------------------------------------------------------
def _users_prefix():
    return _prefix() + "/auth/users/"


def _user_prefix(username_key):
    return _users_prefix() + username_key + "/"


def _sessions_prefix():
    return _prefix() + "/auth/sessions/"


def _attempt_base(username_key, ip):
    ip_hash = hashlib.sha256((ip or "-").encode("utf-8")).hexdigest()[:24]
    return _prefix() + "/auth/attempts/" + username_key + "/" + ip_hash + "/"


# -- user versions ---------------------------------------------------------------
def _parse_user_blob(blob):
    """Returns (username_key, version) for a user blob path, or None."""
    prefix = _users_prefix()
    path = blob.get("pathname") or ""
    if not path.startswith(prefix):
        return None
    rel = path[len(prefix):]
    parts = rel.split("/")
    if len(parts) != 2:
        return None
    key, name = parts
    m = re.match(r"^(\d{6})(?:-|\.json)", name)
    if not m:
        return None
    return key, int(m.group(1))


def _latest_user_blobs(client, key=None):
    """{username_key: (version, blob)} with the highest (version, pathname)."""
    prefix = _user_prefix(key) if key else _users_prefix()
    best = {}
    for blob in _list_all(client, prefix):
        parsed = _parse_user_blob(blob)
        if not parsed:
            continue
        k, ver = parsed
        if key is not None and k != key:
            continue
        cand = (ver, blob.get("pathname") or "", blob)
        cur = best.get(k)
        if cur is None or (cand[0], cand[1]) > (cur[0], cur[1]):
            best[k] = cand
    return {k: (v[0], v[2]) for k, v in best.items()}


def _user_version_entries(client, key):
    out = []
    for blob in _list_all(client, _user_prefix(key)):
        parsed = _parse_user_blob(blob)
        if parsed and parsed[0] == key:
            out.append((parsed[1], blob))
    out.sort(key=lambda e: (e[0], e[1].get("pathname") or ""))
    return out


def _read_user(client, blob):
    row = _get_json(client, blob)
    if not isinstance(row, dict):
        raise RuntimeError("user record is corrupted")
    return row


def _ensure_seeded(client):
    """Create the 3 default accounts on a brand-new store (idempotent)."""
    if _latest_user_blobs(client):
        return
    now = _now_iso()
    for idx, (username, password, role) in enumerate(DEFAULT_USERS, start=1):
        prefix = _user_prefix(username)
        row = {
            "id": idx, "username": username, "username_key": username,
            "password_hash": hash_password(password), "role": role, "active": 1,
            "created_at": now, "updated_at": now,
        }
        try:
            # Fixed first-version pathname + no-overwrite = atomic create/claim.
            client.put(prefix + "000001.json", _jdump(row).encode("utf-8"),
                       allow_overwrite=False)
        except PreconditionFailed:
            pass


def _all_users(client):
    latest = _latest_user_blobs(client)
    return {k: _read_user(client, b) for k, (_v, b) in latest.items()}


def _find_user_by_key(client, key):
    latest = _latest_user_blobs(client, key)
    if key not in latest:
        return None
    _ver, blob = latest[key]
    return _read_user(client, blob)


def auth_list_users(client):
    _ensure_seeded(client)
    users = list(_all_users(client).values())
    users.sort(key=lambda u: u.get("id", 0))
    return [user_public(u) for u in users]


def auth_get_user(client, uid):
    if isinstance(uid, bool) or not isinstance(uid, int):
        raise ApiError(404, "User not found")
    _ensure_seeded(client)
    for user in _all_users(client).values():
        if user.get("id") == uid:
            return user_public(user)
    raise ApiError(404, "User not found")


def _create_user(client, username, password, role):
    key = username.lower()
    prefix = _user_prefix(key)
    existing = _list_all(client, prefix)
    if existing:
        raise AuthError(409, "Ye username pehle se registered hai")
    # ID allocation: max existing id + 1 (small single-owner app).
    users = _all_users(client)
    next_id = max([int(u.get("id") or 0) for u in users.values()] or [0]) + 1
    now = _now_iso()
    row = {
        "id": next_id, "username": username, "username_key": key,
        "password_hash": hash_password(password), "role": role, "active": 1,
        "created_at": now, "updated_at": now,
    }
    try:
        client.put(prefix + "000001.json", _jdump(row).encode("utf-8"),
                   allow_overwrite=False)
    except PreconditionFailed:
        raise AuthError(409, "Ye username pehle se registered hai")
    return row


def auth_update_user(client, payload):
    uid = payload.get("id")
    if isinstance(uid, bool) or not isinstance(uid, int):
        raise ApiError(400, "id must be an integer")
    _ensure_seeded(client)
    for _attempt in range(6):
        users = _all_users(client)
        target_key = None
        target = None
        for key, user in users.items():
            if user.get("id") == uid:
                target_key, target = key, user
                break
        if target is None:
            raise AuthError(404, "User nahi mila")
        new_role = validate_role(payload.get("role")) if payload.get("role") is not None else target.get("role")
        active = payload.get("active")
        new_active = target.get("active") if active is None else (1 if active else 0)
        losing_admin = (target.get("role") == "admin" and target.get("active")
                        and (new_role != "admin" or not new_active))
        if losing_admin:
            other_admins = sum(1 for k, u in users.items()
                               if k != target_key and u.get("role") == "admin" and u.get("active"))
            if other_admins == 0:
                raise AuthError(400, "Kam se kam ek active admin chahiye")
        updated = dict(target)
        updated["role"] = new_role
        updated["active"] = new_active
        updated["updated_at"] = _now_iso()
        if payload.get("password"):
            updated["password_hash"] = hash_password(validate_password(payload.get("password")))
        entries = _user_version_entries(client, target_key)
        latest_ver = entries[-1][0] if entries else 0
        new_ver = latest_ver + 1
        path = _user_prefix(target_key) + "%06d-%s.json" % (new_ver, _unique())
        put = client.put(path, _jdump(updated).encode("utf-8"), allow_overwrite=False)
        my_path = put.get("pathname") or path
        my_url = put.get("url")
        after = _user_version_entries(client, target_key)
        win_ver, win_blob = after[-1]
        if win_blob.get("pathname") != my_path:
            # Lost a concurrent update race — drop ours and retry from latest.
            try:
                if my_url:
                    client.delete([my_url])
            except Exception:
                pass
            continue
        stale = [b["url"] for ver, b in after
                 if (ver, b.get("pathname") or "") < (new_ver, my_path)]
        if stale:
            try:
                client.delete(stale)
            except Exception:
                pass
        return user_public(updated)
    raise RuntimeError("user update conflict — please retry")


def _delete_user_sessions(client, user_id):
    blobs = _list_all(client, _sessions_prefix())
    doomed = []
    for blob in blobs:
        try:
            doc = _get_json(client, blob)
        except Exception:
            continue
        if doc.get("user_id") == user_id:
            doomed.append(blob["url"])
    if doomed:
        client.delete(doomed)


def auth_delete_user(client, uid):
    if isinstance(uid, bool) or not isinstance(uid, int):
        raise ApiError(404, "User not found")
    _ensure_seeded(client)
    users = _all_users(client)
    target_key, target = None, None
    for key, user in users.items():
        if user.get("id") == uid:
            target_key, target = key, user
            break
    if target is None:
        raise AuthError(404, "User nahi mila")
    if target.get("role") == "admin" and target.get("active"):
        other_admins = sum(1 for k, u in users.items()
                           if k != target_key and u.get("role") == "admin" and u.get("active"))
        if other_admins == 0:
            raise AuthError(400, "Last admin delete nahi ho sakta")
    blobs = _list_all(client, _user_prefix(target_key))
    if blobs:
        client.delete([b["url"] for b in blobs])
    _delete_user_sessions(client, uid)
    return {"ok": True, "deleted": uid}


# -- sessions --------------------------------------------------------------------
def _hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _find_session_blob(client, token):
    path = _sessions_prefix() + _hash_token(token) + ".json"
    for blob in client.list(path, limit=10):
        if blob.get("pathname") == path:
            return blob
    return None


def _new_session(client, user):
    token = secrets.token_urlsafe(32)
    now = _ts()
    doc = {
        "user_id": user["id"],
        "username_key": user["username_key"],
        "created_at": _now_iso(),
        "expires_at": now + SESSION_TTL_SEC,
        "last_seen": now,
    }
    client.put(_sessions_prefix() + _hash_token(token) + ".json",
               _jdump(doc).encode("utf-8"), allow_overwrite=False)
    return token


def session_user(client, token):
    """Return the active user dict for a session token, or None."""
    if not token:
        return None
    blob = _find_session_blob(client, token)
    if not blob:
        return None
    try:
        doc = _get_json(client, blob)
    except Exception:
        return None
    if int(doc.get("expires_at") or 0) <= _ts():
        return None
    user = _find_user_by_key(client, doc.get("username_key") or "")
    if not user or user.get("id") != doc.get("user_id") or not user.get("active"):
        return None
    return user


# -- login attempts (lockout) ------------------------------------------------------
def _attempt_entries(client, username_key, ip):
    prefix = _attempt_base(username_key, ip)
    out = []
    for blob in client.list(prefix, limit=500):
        name = (blob.get("pathname") or "").rsplit("/", 1)[-1]
        m = re.match(r"^(\d+)-", name)
        out.append((int(m.group(1)) if m else int(time.time() * 1000), blob))
    return out


def _check_lockout(client, username_key, ip):
    entries = _attempt_entries(client, username_key, ip)
    if len(entries) < MAX_LOGIN_FAILURES:
        return
    latest_ms = max(ts for ts, _b in entries)
    locked_until = latest_ms / 1000.0 + LOGIN_LOCK_SEC
    now = time.time()
    if now < locked_until:
        wait = int(locked_until - now)
        raise AuthError(429, "Bahut zyada galat attempts — %d minute baad try karein" % max(1, wait // 60 + (1 if wait % 60 else 0)))


def _record_failure(client, username_key, ip):
    ts_ms = int(time.time() * 1000)
    path = "%s%013d-%s.json" % (_attempt_base(username_key, ip), ts_ms, _unique())
    client.put(path, _jdump({"created_at": _now_iso()}).encode("utf-8"),
               allow_overwrite=False)


def _clear_failures(client, username_key, ip):
    blobs = client.list(_attempt_base(username_key, ip), limit=500)
    if blobs:
        client.delete([b["url"] for b in blobs])


def auth_login(client, payload, ip):
    username = (payload.get("username") or "").strip()
    password = payload.get("password")
    if not username:
        raise AuthError(400, "Username zaroori hai")
    if not isinstance(password, str) or not password:
        raise AuthError(400, "Password required")
    if not USERNAME_RE.match(username):
        raise AuthError(401, "Invalid username or password")
    username_key = username.lower()
    _ensure_seeded(client)
    _check_lockout(client, username_key, ip)
    user = _find_user_by_key(client, username_key)
    ok = bool(user and user.get("active") and verify_password(password, user.get("password_hash")))
    if not ok:
        _record_failure(client, username_key, ip)
        raise AuthError(401, "Invalid username or password")
    _clear_failures(client, username_key, ip)
    token = _new_session(client, user)
    return {"ok": True, "token": token, "user": user_public(user)}


def auth_register(client, payload):
    username = validate_username(payload.get("username"))
    password = validate_password(payload.get("password"), payload.get("confirm"))
    role = validate_role(payload.get("role") or "user")
    _ensure_seeded(client)
    user = _create_user(client, username, password, role)
    token = _new_session(client, user)
    return {"ok": True, "token": token, "user": user_public(user)}


def auth_logout(client, token, user):
    if not token:
        return {"ok": True, "loggedOut": True}
    blob = _find_session_blob(client, token)
    uid = None
    if blob:
        try:
            doc = _get_json(client, blob)
            uid = doc.get("user_id")
        except Exception:
            uid = None
        try:
            client.delete([blob["url"]])
        except Exception:
            pass
    if uid is None and user:
        uid = user.get("id")
    if uid is not None:
        # Single-owner app logout: all sessions of this user are revoked.
        _delete_user_sessions(client, uid)
    return {"ok": True, "loggedOut": True}


# ---- HTTP handler --------------------------------------------------------------
class handler(BaseHTTPRequestHandler):
    server_version = "EventBillingCloud/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        try:
            print("[event-billing] " + (fmt % args))
        except Exception:
            pass

    # ---- low level --------------------------------------------------------------
    def _is_https(self):
        proto = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        return proto == "https"

    def _send(self, status, body, content_type, headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, status, payload, headers=None):
        body = json.dumps(payload, ensure_ascii=False)
        hdrs = {"Cache-Control": "no-store"}
        hdrs.update(headers or {})
        self._send(status, body, "application/json; charset=utf-8", hdrs)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ApiError(400, "invalid Content-Length")
        if length <= 0:
            raise ApiError(400, "empty request body")
        if length > MAX_BODY:
            raise ApiError(413, "request body too large")
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ApiError(400, "invalid JSON: %s" % exc)

    # ---- auth helpers -------------------------------------------------------------
    def _cookie_token(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            part = part.strip()
            if part.startswith(SESSION_COOKIE + "="):
                return part.split("=", 1)[1]
        return None

    def _request_token(self):
        hdr = self.headers.get("Authorization") or ""
        if hdr.lower().startswith("bearer "):
            return hdr[7:].strip() or None
        return self._cookie_token()

    def _client_ip(self):
        xff = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        if xff:
            return xff
        try:
            return self.client_address[0] if self.client_address else "-"
        except Exception:
            return "-"

    def _current_user(self, client):
        if not hasattr(self, "_cached_user"):
            token = self._request_token()
            self._cached_user = session_user(client, token) if token else None
        return self._cached_user

    def _require_auth(self, client):
        user = self._current_user(client)
        if not user:
            raise ApiError(401, "Auth required")
        return user

    def _require_permission(self, user, permission):
        try:
            auth_require(user.get("role"), permission)
        except AuthError as exc:
            raise ApiError(exc.status, exc.message)

    def _set_session_cookie(self, token):
        val = "%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (
            SESSION_COOKIE, token, SESSION_TTL_SEC)
        if self._is_https():
            val += "; Secure"
        self._pending_cookie = val

    def _clear_session_cookie(self):
        val = "%s=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT" % SESSION_COOKIE
        if self._is_https():
            val += "; Secure"
        self._pending_cookie = val

    def _respond_json(self, status, payload, headers=None):
        hdrs = dict(headers or {})
        pending = getattr(self, "_pending_cookie", None)
        if pending:
            hdrs["Set-Cookie"] = pending
        self._json(status, payload, hdrs)

    def _respond_error(self, status, message):
        self._respond_json(status, {"ok": False, "error": message})

    # ---- routing -------------------------------------------------------------------
    def _route(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        route = (qs.get("route") or [""])[0]
        rid = (qs.get("id") or [""])[0]
        return parsed, qs, route, rid

    def _scope(self, user):
        return user["username_key"] if user.get("role") == "user" else ""

    def _run(self, method):
        self.__dict__.pop("_cached_user", None)
        self.__dict__.pop("_pending_cookie", None)
        _parsed, qs, route, rid = self._route()
        try:
            client = client_from_env()
            if method == "GET":
                return self._handle_get(client, route, rid)
            if method in ("PUT", "POST"):
                return self._handle_write(client, method, route, rid, qs)
            if method == "DELETE":
                return self._handle_delete(client, route, rid)
            raise ApiError(405, "method not allowed")
        except (ApiError, AuthError) as exc:
            return self._respond_error(exc.status, exc.message)
        except Exception as exc:  # pragma: no cover - defensive
            traceback.print_exc()
            return self._respond_error(500, "server error: %s" % exc)

    def do_GET(self):
        self._run("GET")

    def do_HEAD(self):
        self._run("GET")

    def do_POST(self):
        self._run("POST")

    def do_PUT(self):
        self._run("PUT")

    def do_DELETE(self):
        self._run("DELETE")

    def do_OPTIONS(self):
        self._send(204, b"", "text/plain; charset=utf-8", {
            "Allow": "GET, HEAD, POST, PUT, DELETE, OPTIONS",
        })

    # ---- GET ------------------------------------------------------------------------
    def _handle_get(self, client, route, rid):
        if route == "health":
            user = self._require_auth(client)
            return self._respond_json(200, health(client, self._scope(user)))
        if route == "state":
            user = self._require_auth(client)
            return self._respond_json(200, get_state(client, self._scope(user)))
        if route == "export":
            user = self._require_auth(client)
            self._require_permission(user, "data:export")
            data = get_state(client, self._scope(user))
            if not data["initialized"] or data["state"] is None:
                raise ApiError(404, "database is empty — export ke liye data nahi hai")
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            body = json.dumps(data["state"], ensure_ascii=False, indent=2).encode("utf-8")
            return self._send(200, body, "application/json; charset=utf-8", {
                "Content-Disposition": 'attachment; filename="event-billing-backup-%s.json"' % stamp,
                "Cache-Control": "no-store",
            })
        if route == "me":
            user = self._require_auth(client)
            return self._respond_json(200, {"ok": True, "user": user_public(user)})
        if route == "users":
            user = self._require_auth(client)
            self._require_permission(user, "users:read")
            return self._respond_json(200, {"ok": True, "users": auth_list_users(client)})
        if route == "user":
            user = self._require_auth(client)
            self._require_permission(user, "users:read")
            try:
                uid = int(unquote(rid))
            except (TypeError, ValueError):
                raise ApiError(404, "User not found")
            return self._respond_json(200, {"ok": True, "user": auth_get_user(client, uid)})
        if route in ("estimates", "estimate", "bills", "bill", "catalog", "customers"):
            user = self._require_auth(client)
            data = get_state(client, self._scope(user))
            state = data.get("state") or {}
            if route in ("estimates", "bills", "catalog", "customers"):
                return self._respond_json(200, {"ok": True, route: state.get(route, [])})
            key, oid = ("estimates", unquote(rid)) if route == "estimate" else ("bills", unquote(rid))
            for obj in state.get(key, []):
                if obj.get("id") == oid:
                    return self._respond_json(200, {"ok": True, key.rstrip("s"): obj})
            raise ApiError(404, "%s not found: %s" % (key.rstrip("s"), oid))
        raise ApiError(404, "not found")

    # ---- POST / PUT -----------------------------------------------------------------
    def _handle_write(self, client, method, route, rid, qs):
        if route == "login":
            if method != "POST":
                raise ApiError(405, "method not allowed")
            payload = self._read_json()
            if not isinstance(payload, dict):
                raise ApiError(400, "invalid payload")
            res = auth_login(client, payload, self._client_ip())
            self._set_session_cookie(res["token"])
            return self._respond_json(200, res)
        if route == "register":
            if method != "POST":
                raise ApiError(405, "method not allowed")
            payload = self._read_json()
            if not isinstance(payload, dict):
                raise ApiError(400, "invalid payload")
            res = auth_register(client, payload)
            self._set_session_cookie(res["token"])
            return self._respond_json(200, res)
        if route == "logout":
            if method != "POST":
                raise ApiError(405, "method not allowed")
            user = self._current_user(client)
            res = auth_logout(client, self._request_token(), user)
            self._clear_session_cookie()
            return self._respond_json(200, res)
        if route == "state":
            user = self._require_auth(client)
            payload = self._read_json()
            base_rev = None
            if isinstance(payload, dict) and "business" in payload and "state" not in payload:
                state = payload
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
                res = save_state(client, self._scope(user), state, base_revision=base_rev)
            except ValidationError as exc:
                raise ApiError(400, str(exc))
            except ConflictError as exc:
                return self._respond_json(409, {
                    "ok": False,
                    "error": "conflict",
                    "message": "Server par naya data save ho chuka hai (doosra tab?). Latest state diya gaya hai.",
                    "revision": exc.revision,
                    "updatedAt": exc.updated_at,
                    "state": exc.state,
                })
            return self._respond_json(200, res)
        if route == "import":
            if method != "POST":
                raise ApiError(405, "method not allowed")
            user = self._require_auth(client)
            self._require_permission(user, "data:import")
            payload = self._read_json()
            state = payload.get("state") if isinstance(payload, dict) and "state" in payload else payload
            try:
                res = import_state(client, self._scope(user), state)
            except ValidationError as exc:
                raise ApiError(400, str(exc))
            return self._respond_json(200, res)
        if route == "users":
            if method != "PUT":
                raise ApiError(405, "method not allowed")
            user = self._require_auth(client)
            self._require_permission(user, "users:write")
            payload = self._read_json()
            if not isinstance(payload, dict):
                raise ApiError(400, "invalid payload")
            return self._respond_json(200, {"ok": True, "user": auth_update_user(client, payload)})
        raise ApiError(404, "not found")

    # ---- DELETE ---------------------------------------------------------------------
    def _handle_delete(self, client, route, rid):
        if route == "state":
            user = self._require_auth(client)
            self._require_permission(user, "data:reset")
            return self._respond_json(200, clear_state(client, self._scope(user)))
        if route == "user":
            user = self._require_auth(client)
            self._require_permission(user, "users:write")
            try:
                uid = int(unquote(rid))
            except (TypeError, ValueError):
                raise ApiError(404, "User not found")
            return self._respond_json(200, auth_delete_user(client, uid))
        raise ApiError(404, "not found")
