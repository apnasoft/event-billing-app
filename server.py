#!/usr/bin/env python3
"""Event Billing — Estimate & Bill: local web server + SQLite backend.

Zero dependencies (Python 3.8+ standard library only).

    python server.py                      # http://localhost:8765  (browser khud khulta hai)
    python server.py --port 9000          # doosra port
    python server.py --host 0.0.0.0       # LAN / phone se kholne ke liye
    python server.py --seed-from state.json   # JSON state import karke exit
    python server.py --help

REST API (same origin as the app):
    GET    /api/health              server + DB status
    GET    /api/state               poora app state (revision ke saath)
    PUT    /api/state               state save  {state, baseRevision}  (stale baseRevision -> 409 + latest state)
    POST   /api/state               same as PUT
    DELETE /api/state               saara data clear (backup ke baad)
    GET    /api/export              JSON backup download
    POST   /api/import              JSON state import (backup ke baad replace)
    GET    /api/estimates[/<id>]    read-only normalized tables
    GET    /api/bills[/<id>]
    GET    /api/catalog
    GET    /api/customers
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import auth
import db as store

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INDEX_FILE = os.path.join(BASE_DIR, "index.html")
LOGIN_FILE = os.path.join(BASE_DIR, "login.html")
AUTH_DB_PATH = os.path.join(BASE_DIR, "data", "auth.db")
SESSION_COOKIE = "eb_session"
SESSION_TTL_SEC = auth.SESSION_TTL_SEC
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
STATIC_DIR = os.path.join(BASE_DIR, "static")
MAX_BODY = 16 * 1024 * 1024  # 16 MB — logo data URLs ke liye kaafi
SESSION_COOKIE = "eb_session"
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, db_path, quiet=False):
        super().__init__(addr, Handler)
        self.db_path = db_path
        self.write_lock = threading.Lock()
        self.quiet = quiet

    def handle_error(self, request, client_address):
        # Browser keep-alive connection band kare to shor na ho
        if isinstance(sys.exc_info()[1], (ConnectionResetError, ConnectionAbortedError,
                                          BrokenPipeError, TimeoutError)):
            return
        super().handle_error(request, client_address)


class Handler(BaseHTTPRequestHandler):
    server_version = "EventBilling/1.1"
    protocol_version = "HTTP/1.1"
    timeout = 60  # idle keep-alive connections band ho jaayein

    def handle_one_request(self):
        # HTTP/1.1 keep-alive: ek handler kai requests serve karta hai. Har request par
        # auth/cookie cache fresh karo, warna logout ke baad purana session/chip chalta rehta hai.
        self.__dict__.pop("_auth_user", None)
        self.__dict__.pop("_pending_headers", None)
        return super().handle_one_request()

    # ---- low level helpers -----------------------------------------------------
    def log_message(self, fmt, *args):
        if not getattr(self.server, "quiet", False):
            sys.stdout.write("[%s] %s\n" % (datetime.now().strftime("%H:%M:%S"), fmt % args))
            sys.stdout.flush()

    def _send(self, status, body, content_type, headers=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        hdrs = dict(headers or {})
        pending = getattr(self, "_pending_headers", None)
        if pending:
            for k, v in pending.items():
                hdrs.setdefault(k, v)
        for key, value in hdrs.items():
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

    def _error(self, status, message):
        self._json(status, {"ok": False, "error": message})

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
            raise ApiError(400, f"invalid JSON: {exc}")

    # ---- auth helpers ------------------------------------------------------------
    def _cookie_token(self):
        header = self.headers.get("Cookie") or ""
        for part in header.split(";"):
            part = part.strip()
            if part.startswith(SESSION_COOKIE + "="):
                return part.split("=", 1)[1]
        return None

    def _request_token(self):
        # Bearer token (JS localStorage) preferred — some embedded browsers dont replace HttpOnly cookies reliably
        hdr = self.headers.get("Authorization") or ""
        if hdr.lower().startswith("bearer "):
            return hdr[7:].strip() or None
        return self._cookie_token()

    def _auth_conn(self):
        if not hasattr(self, "_auth_conn_cached"):
            self._auth_conn_cached = auth.connect(AUTH_DB_PATH)
        return self._auth_conn_cached

    def _current_auth(self):
        if not hasattr(self, "_auth_user"):
            token = self._request_token()
            if token:
                try:
                    conn = self._auth_conn()
                    row = auth.get_session(conn, token)
                    if row:
                        self._auth_user = {"id": row["id"], "username": row["username"], "role": row["role"]}
                except Exception:
                    pass
        return getattr(self, "_auth_user", None)

    def _require_auth(self):
        user = self._current_auth()
        if not user:
            raise ApiError(401, "Auth required")
        return user

    def _db_path(self):
        user = self._current_auth()
        if user and user.get("role") == "user":
            return os.path.join(BASE_DIR, "data", "user-" + user["username"], "event_billing.db")
        return self.server.db_path

    def _db(self):
        path = self._db_path()
        user = self._current_auth()
        if user and user.get("role") == "user":
            base = os.path.dirname(path)
            if not os.path.isdir(base):
                os.makedirs(base, exist_ok=True)
            if not os.path.exists(path):
                store.init_db(path)
        return store.connect(path)

    def _set_session_cookie(self, token, max_age):
        val = f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={max_age}"
        self._pending_headers = {"Set-Cookie": val}

    def _clear_session_cookie(self):
        self._pending_headers = {"Set-Cookie": f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT"}

    # ---- static ----------------------------------------------------------------
    def _serve_file(self, path, cache="no-cache"):
        if not os.path.isfile(path):
            raise ApiError(404, "not found")
        ext = os.path.splitext(path)[1].lower()
        with open(path, "rb") as fh:
            body = fh.read()
        self._send(200, body, MIME.get(ext, "application/octet-stream"),
                   {"Cache-Control": cache})

    def _serve_index(self):
        self._serve_file(INDEX_FILE, cache="no-cache")

    def _serve_asset(self, rel):
        rel = unquote(rel)
        target = os.path.abspath(os.path.join(ASSETS_DIR, rel))
        if not target.startswith(ASSETS_DIR + os.sep) or not os.path.isfile(target):
            raise ApiError(404, "asset not found")
        # Asset names are stable; allow short browser cache.
        self._serve_file(target, cache="public, max-age=3600")

    def _serve_static(self, rel):
        rel = unquote(rel)
        target = os.path.abspath(os.path.join(STATIC_DIR, rel))
        if not target.startswith(STATIC_DIR + os.sep) or not os.path.isfile(target):
            raise ApiError(404, "static file not found")
        # CSS/JS iterate hoti rehti hain — browser cache par bharosa na karo.
        self._serve_file(target, cache="no-cache")

    # ---- HTTP verbs -------------------------------------------------------------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/auth/"):
                return self._api_auth_get(path)
            if path in ("/", "/index.html"):
                return self._serve_index()
            if path == "/login.html":
                return self._serve_file(LOGIN_FILE, cache="no-cache")
            if path.startswith("/assets/"):
                return self._serve_asset(path[len("/assets/"):])
            if path.startswith("/static/"):
                return self._serve_static(path[len("/static/"):])
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            if path.startswith("/api/"):
                self._require_auth()
                return self._api_get(path, parsed.query)
            raise ApiError(404, "not found")
        except (ApiError, auth.AuthError) as exc:
            if path.startswith("/api/"):
                return self._error(exc.status, exc.message)
            return self._send(exc.status, exc.message, "text/plain; charset=utf-8")
        except Exception as exc:  # pragma: no cover - defensive
            return self._error(500, f"server error: {exc}")

    def do_PUT(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/auth/"):
                return self._api_auth_put(path)
            if path == "/api/state":
                self._require_auth()
                return self._api_put_state(parsed.query)
            raise ApiError(404, "not found")
        except (ApiError, auth.AuthError) as exc:
            return self._error(exc.status, exc.message)
        except Exception as exc:  # pragma: no cover
            return self._error(500, f"server error: {exc}")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/auth/"):
                return self._api_auth_post(path)
            if path == "/api/state":
                self._require_auth()
                return self._api_put_state(parsed.query)
            if path == "/api/import":
                self._require_auth()
                auth.require(self._current_auth()["role"], "data:import")
                return self._api_import()
            raise ApiError(404, "not found")
        except (ApiError, auth.AuthError) as exc:
            return self._error(exc.status, exc.message)
        except Exception as exc:  # pragma: no cover
            return self._error(500, f"server error: {exc}")

    def do_DELETE(self):
        path = urlparse(self.path).path
        try:
            if path.startswith("/api/auth/"):
                return self._api_auth_delete(path)
            if path == "/api/state":
                self._require_auth()
                auth.require(self._current_auth()["role"], "data:reset")
                return self._api_clear()
            raise ApiError(404, "not found")
        except (ApiError, auth.AuthError) as exc:
            return self._error(exc.status, exc.message)
        except Exception as exc:  # pragma: no cover
            return self._error(500, f"server error: {exc}")

    # ---- API: auth ---------------------------------------------------------------
    def _api_auth_get(self, path):
        user = self._current_auth()
        if not user:
            return self._error(401, "Auth required")
        if path == "/api/auth/me":
            row = auth.get_user_by_id(self._auth_conn(), user["id"])
            return self._json(200, {"ok": True, "user": auth.user_public(row) if row else user})
        if path == "/api/auth/users":
            auth.require(user["role"], "users:read")
            conn = self._auth_conn()
            return self._json(200, {"ok": True, "users": auth.list_users(conn)})
        if path.startswith("/api/auth/users/"):
            auth.require(user["role"], "users:read")
            uid = unquote(path.split("/")[4])
            try:
                uid = int(uid)
            except ValueError:
                raise ApiError(404, "User not found")
            conn = self._auth_conn()
            row = auth.get_user_by_id(conn, uid)
            if not row:
                raise ApiError(404, "User not found")
            return self._json(200, {"ok": True, "user": auth.user_public(row)})
        raise ApiError(404, "unknown auth endpoint")

    def _api_auth_post(self, path):
        if path == "/api/auth/login":
            return self._api_auth_login()
        if path == "/api/auth/register":
            return self._api_auth_register()
        if path == "/api/auth/logout":
            return self._api_auth_logout()
        raise ApiError(404, "unknown auth endpoint")

    def _api_auth_login(self):
        payload = self._read_json()
        username = auth.validate_username(payload.get("username"))
        password = payload.get("password")
        if not isinstance(password, str) or not password:
            raise ApiError(400, "Password required")
        conn = self._auth_conn()
        ip = self.client_address[0] if self.client_address else "-"
        auth.check_lockout(conn, username.lower(), ip)
        row = auth.get_user_by_username(conn, username.lower())
        if not row or not row["active"] or not auth.verify_password(password, row["password_hash"]):
            auth.record_failure(conn, username.lower(), ip)
            raise ApiError(401, "Invalid username or password")
        auth.clear_failures(conn, username.lower(), ip)
        token, _ = auth.create_session(conn, row["id"])
        self._set_session_cookie(token, SESSION_TTL_SEC)
        return self._json(200, {"ok": True, "token": token, "user": auth.user_public(row)})

    def _api_auth_register(self):
        payload = self._read_json()
        username = auth.validate_username(payload.get("username"))
        password = auth.validate_password(payload.get("password"))
        confirm = payload.get("confirm")
        if confirm is not None:
            auth.validate_password(password, confirm)
        role = auth.validate_role(payload.get("role") or "user")
        conn = self._auth_conn()
        user = auth.create_user(conn, username, password, role)
        token, _ = auth.create_session(conn, user["id"])
        self._set_session_cookie(token, SESSION_TTL_SEC)
        return self._json(200, {"ok": True, "token": token, "user": auth.user_public(user)})

    def _api_auth_logout(self):
        token = self._request_token()
        user = self._current_auth()
        conn = self._auth_conn()
        if token:
            auth.destroy_session(conn, token)
        if user:
            # Local single-owner app: logout par us user ke saare sessions band — purana cookie bhi invalid
            auth.destroy_user_sessions(conn, user["id"])
        self._clear_session_cookie()
        return self._json(200, {"ok": True, "loggedOut": True})

    def _api_auth_put(self, path):
        user = self._require_auth()
        auth.require(user["role"], "users:write")
        conn = self._auth_conn()
        if path == "/api/auth/users":
            payload = self._read_json()
            uid = payload.get("id")
            if not isinstance(uid, int):
                raise ApiError(400, "id must be an integer")
            row = auth.update_user(conn, uid,
                                   role=payload.get("role"),
                                   active=payload.get("active"),
                                   password=payload.get("password"))
            return self._json(200, {"ok": True, "user": auth.user_public(row)})
        raise ApiError(404, "unknown auth endpoint")

    def _api_auth_delete(self, path):
        user = self._require_auth()
        auth.require(user["role"], "users:write")
        uid = unquote(path.split("/")[4])
        try:
            uid = int(uid)
        except ValueError:
            raise ApiError(404, "User not found")
        conn = self._auth_conn()
        auth.delete_user(conn, uid)
        return self._json(200, {"ok": True, "deleted": uid})

    # ---- API: read --------------------------------------------------------------
    def _api_get(self, path, query):
        if path == "/api/health":
            conn = self._db()
            try:
                inf = store.info(conn)
                counts = store.stats(conn) if inf["initialized"] else {}
            finally:
                conn.close()
            return self._json(200, {
                "ok": True,
                "app": "event-billing",
                "storage": "sqlite",
                "schemaVersion": store.SCHEMA_VERSION,
                "db": os.path.basename(self.server.db_path),
                "initialized": inf["initialized"],
                "revision": inf["revision"],
                "updatedAt": inf["updatedAt"],
                "counts": counts,
            })

        if path == "/api/state":
            conn = self._db()
            try:
                state, inf = store.get_state(conn)
            finally:
                conn.close()
            return self._json(200, {
                "initialized": inf["initialized"],
                "revision": inf["revision"],
                "updatedAt": inf["updatedAt"],
                "state": state,
            })

        if path == "/api/export":
            user = self._current_auth()
            auth.require(user["role"], "data:export")
            conn = self._db()
            try:
                state, inf = store.get_state(conn)
            finally:
                conn.close()
            if not inf["initialized"] or state is None:
                raise ApiError(404, "database is empty — export ke liye data nahi hai")
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            body = json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8")
            return self._send(200, body, "application/json; charset=utf-8", {
                "Content-Disposition": f'attachment; filename="event-billing-backup-{stamp}.json"',
                "Cache-Control": "no-store",
            })

        if path in ("/api/estimates", "/api/bills", "/api/catalog", "/api/customers"):
            key = path.split("/")[-1]
            conn = self._db()
            try:
                state, _inf = store.get_state(conn)
            finally:
                conn.close()
            return self._json(200, {"ok": True, key: (state or {}).get(key, [])})

        if path.startswith("/api/estimates/") or path.startswith("/api/bills/"):
            key, oid = path.split("/")[2], unquote(path.split("/")[3])
            conn = self._db()
            try:
                state, _inf = store.get_state(conn)
            finally:
                conn.close()
            for obj in (state or {}).get(key, []):
                if obj.get("id") == oid:
                    return self._json(200, {"ok": True, key.rstrip("s"): obj})
            raise ApiError(404, f"{key.rstrip('s')} not found: {oid}")

        raise ApiError(404, "unknown API endpoint")

    # ---- API: write -------------------------------------------------------------
    def _api_put_state(self, query=""):
        payload = self._read_json()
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

        conn = self._db()
        try:
            with self.server.write_lock:
                if store.is_initialized(conn):
                    store.backup_db(self.server.db_path, "auto")
                try:
                    rev, updated = store.save_state(conn, state, base_revision=base_rev)
                except store.ValidationError as exc:
                    raise ApiError(400, str(exc))
                except store.ConflictError as exc:
                    return self._json(409, {
                        "ok": False,
                        "error": "conflict",
                        "message": "Server par naya data save ho chuka hai (doosra tab?). Latest state diya gaya hai.",
                        "revision": exc.revision,
                        "updatedAt": exc.updated_at,
                        "state": exc.state,
                    })
        finally:
            conn.close()
        return self._json(200, {"ok": True, "revision": rev, "updatedAt": updated})

    def _api_import(self):
        payload = self._read_json()
        state = payload.get("state") if isinstance(payload, dict) and "state" in payload else payload
        conn = self._db()
        try:
            with self.server.write_lock:
                if store.is_initialized(conn):
                    store.backup_db(self.server.db_path, "import", force=True)
                try:
                    rev, updated = store.save_state(conn, state, allow_missing_base=True)
                except store.ValidationError as exc:
                    raise ApiError(400, str(exc))
        finally:
            conn.close()
        return self._json(200, {"ok": True, "revision": rev, "updatedAt": updated})

    def _api_clear(self):
        conn = self._db()
        try:
            with self.server.write_lock:
                if store.is_initialized(conn):
                    store.backup_db(self.server.db_path, "reset", force=True)
                store.clear_state(conn)
        finally:
            conn.close()
        return self._json(200, {"ok": True, "cleared": True})


def seed_default_users():
    """First run par 3 default accounts banao: admin / admin123, manager / manager123, user / user123."""
    conn = auth.connect(AUTH_DB_PATH)
    try:
        if auth.count_users(conn) == 0:
            auth.create_user(conn, "admin", "admin123", "admin")
            auth.create_user(conn, "manager", "manager123", "manager")
            auth.create_user(conn, "user", "user123", "user")
            print("Default accounts: admin/admin123, manager/manager123, user/user123")
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Event Billing — local server with SQLite storage (stdlib only).")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"),
                        help="bind address (default 127.0.0.1; LAN ke liye 0.0.0.0)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")),
                        help="port (default 8765)")
    parser.add_argument("--db", default=os.environ.get("EVENT_BILLING_DB", store.DEFAULT_DB_PATH),
                        help="SQLite database file (default data/event_billing.db)")
    parser.add_argument("--no-browser", action="store_true", help="browser auto-open na karo")
    parser.add_argument("--quiet", action="store_true", help="request logs band")
    parser.add_argument("--seed-from", metavar="STATE.json",
                        help="JSON state file SQLite me import karo aur exit (server start nahi hota)")
    args = parser.parse_args(argv)

    db_path = os.path.abspath(args.db)
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    store.init_db(db_path)
    auth.init_db(AUTH_DB_PATH)
    seed_default_users()

    if args.seed_from:
        with open(args.seed_from, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and "state" in data and "business" not in data:
            data = data["state"]
        conn = store.connect(db_path)
        try:
            if store.is_initialized(conn):
                store.backup_db(db_path, "seed", force=True)
            rev, _updated = store.save_state(conn, data, allow_missing_base=True)
        except store.ValidationError as exc:
            print(f"Invalid state file: {exc}", file=sys.stderr)
            return 2
        finally:
            conn.close()
        print(f"Imported {args.seed_from} -> {db_path} (revision {rev})")
        return 0

    try:
        srv = AppServer((args.host, args.port), db_path, quiet=args.quiet)
    except OSError as exc:
        print(f"Server start nahi hua ({args.host}:{args.port}): {exc}", file=sys.stderr)
        print("Shayad port pehle se busy hai — doosra port try karo: python server.py --port 8766",
              file=sys.stderr)
        return 1

    url = f"http://localhost:{args.port}/login.html"
    print(f"Event Billing server chal raha hai: {url}")
    print(f"SQLite database: {db_path}")
    print("Band karne ke liye Ctrl+C dabaiye.")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nServer band ho gaya.")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
