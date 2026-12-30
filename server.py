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

import db as store

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
INDEX_FILE = os.path.join(BASE_DIR, "index.html")
ASSETS_DIR = os.path.join(BASE_DIR, "assets")
MAX_BODY = 16 * 1024 * 1024  # 16 MB — logo data URLs ke liye kaafi
MIME = {
    ".html": "text/html; charset=utf-8",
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

    def _db(self):
        return store.connect(self.server.db_path)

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

    # ---- HTTP verbs -------------------------------------------------------------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path in ("/", "/index.html"):
                return self._serve_index()
            if path.startswith("/assets/"):
                return self._serve_asset(path[len("/assets/"):])
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            if path.startswith("/api/"):
                return self._api_get(path, parsed.query)
            raise ApiError(404, "not found")
        except ApiError as exc:
            if path.startswith("/api/"):
                return self._error(exc.status, exc.message)
            return self._send(exc.status, exc.message, "text/plain; charset=utf-8")
        except Exception as exc:  # pragma: no cover - defensive
            return self._error(500, f"server error: {exc}")

    def do_PUT(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/state":
                return self._api_put_state(parsed.query)
            raise ApiError(404, "not found")
        except ApiError as exc:
            return self._error(exc.status, exc.message)
        except Exception as exc:  # pragma: no cover
            return self._error(500, f"server error: {exc}")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/state":
                return self._api_put_state(parsed.query)
            if path == "/api/import":
                return self._api_import()
            raise ApiError(404, "not found")
        except ApiError as exc:
            return self._error(exc.status, exc.message)
        except Exception as exc:  # pragma: no cover
            return self._error(500, f"server error: {exc}")

    def do_DELETE(self):
        path = urlparse(self.path).path
        try:
            if path == "/api/state":
                return self._api_clear()
            raise ApiError(404, "not found")
        except ApiError as exc:
            return self._error(exc.status, exc.message)
        except Exception as exc:  # pragma: no cover
            return self._error(500, f"server error: {exc}")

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

    url = f"http://localhost:{args.port}/index.html"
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
