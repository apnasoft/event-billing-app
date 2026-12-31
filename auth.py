"""Role-based auth for Event Billing — pure stdlib (sqlite3 + hashlib + secrets).

Roles
  admin    full access — data + users (create/deactivate/change role) + data reset/import/export
  manager  full app data (estimates, bills, payments, catalog, design, profile); no user admin, no data reset/import
  user     self data only — estimates/bills/customers/catalog/design belong to that user's own DB file;
           cannot open Business Profile settings, cannot import/reset, cannot export whole DB

Storage: a single `auth.db` next to the app DB.
  users(id, username, password_hash, role, active, created_at, updated_at)
  sessions(token_hash, user_id, created_at, expires_at, last_seen)

Password hashing: PBKDF2-HMAC-SHA256, 200 000 iterations, per-user 16-byte salt.
Session token: 32 random bytes (base64url). Only its SHA-256 is stored, so
reading the DB does not hand out live sessions.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import secrets
import time
from datetime import datetime, timezone

ROLES = ("admin", "manager", "user")
ROLE_LABELS = {"admin": "Admin", "manager": "Manager", "user": "User"}
ROLE_DESCRIPTIONS = {
    "admin": "Poora access — data, users banane/badlne, reset aur import.",
    "manager": "Poora app data — estimates, bills, payments, catalog, design, profile.",
    "user": "Sirf apna data — doosre users ka data nahi dikhta.",
}

PBKDF2_ROUNDS = 200_000
SESSION_TTL_SEC = 60 * 60 * 12          # 12 hours
SESSION_REMEMBER_TTL_SEC = 60 * 60 * 24 * 30   # 30 days
MAX_LOGIN_FAILURES = 8
LOGIN_LOCK_SEC = 15 * 60

USERNAME_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
MIN_PASSWORD_LEN = 6

AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  username      TEXT NOT NULL UNIQUE,
  username_key  TEXT NOT NULL UNIQUE,      -- lowercase for case-insensitive login
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('admin','manager','user')),
  active        INTEGER NOT NULL DEFAULT 1,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  expires_at INTEGER NOT NULL,
  last_seen  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS login_attempts (
  key          TEXT PRIMARY KEY,           -- f"{username_key}|{ip}"
  failures     INTEGER NOT NULL DEFAULT 0,
  locked_until INTEGER NOT NULL DEFAULT 0
);
"""


class AuthError(Exception):
    """Raised with an HTTP status + user-facing message."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


# ---- time helpers ---------------------------------------------------------------
def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.replace(microsecond=0).isoformat()


def _ts():
    return int(time.time())


# ---- db -------------------------------------------------------------------------
def connect(auth_db_path):
    conn = sqlite3.connect(auth_db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def init_db(auth_db_path):
    os.makedirs(os.path.dirname(os.path.abspath(auth_db_path)), exist_ok=True)
    conn = connect(auth_db_path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(AUTH_SCHEMA)
        conn.commit()
    finally:
        conn.close()
    return auth_db_path


# ---- password hashing -----------------------------------------------------------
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


# ---- validation -----------------------------------------------------------------
def validate_username(username):
    u = (username or "").strip()
    if not USERNAME_RE.match(u):
        raise AuthError(400, "Username 3–32 characters, sirf letters, digits, _ . -")
    return u


def validate_password(password, confirm=None):
    p = password or ""
    if len(p) < MIN_PASSWORD_LEN:
        raise AuthError(400, f"Password kam se kam {MIN_PASSWORD_LEN} characters")
    if confirm is not None and p != confirm:
        raise AuthError(400, "Password aur confirmation match nahi kar rahe")
    return p


def validate_role(role):
    r = (role or "").strip().lower()
    if r not in ROLES:
        raise AuthError(400, "Role admin / manager / user me se hona chahiye")
    return r


# ---- users ----------------------------------------------------------------------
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


def count_users(conn):
    return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def admin_count(conn, exclude_id=None):
    sql = "SELECT COUNT(*) FROM users WHERE role='admin' AND active=1"
    args = ()
    if exclude_id is not None:
        sql += " AND id<>?"
        args = (exclude_id,)
    return conn.execute(sql, args).fetchone()[0]


def get_user_by_id(conn, user_id):
    return conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()


def get_user_by_username(conn, username):
    return conn.execute("SELECT * FROM users WHERE username_key=?",
                        ((username or "").strip().lower(),)).fetchone()


def list_users(conn):
    return [user_public(r) for r in conn.execute("SELECT * FROM users ORDER BY id")]


def create_user(conn, username, password, role, active=True):
    username = validate_username(username)
    password = validate_password(password)
    role = validate_role(role)
    key = username.lower()
    if get_user_by_username(conn, key):
        raise AuthError(409, "Ye username pehle se registered hai")
    now = _iso(_now())
    with conn:
        cur = conn.execute(
            "INSERT INTO users(username, username_key, password_hash, role, active, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (username, key, hash_password(password), role, 1 if active else 0, now, now))
    return get_user_by_id(conn, cur.lastrowid)


def update_user(conn, user_id, role=None, active=None, password=None):
    row = get_user_by_id(conn, user_id)
    if not row:
        raise AuthError(404, "User nahi mila")
    new_role = validate_role(role) if role is not None else row["role"]
    new_active = row["active"] if active is None else (1 if active else 0)
    # last active admin ko demote/deactivate mat hone do
    losing_admin = (row["role"] == "admin" and row["active"]
                    and (new_role != "admin" or not new_active))
    if losing_admin and admin_count(conn, exclude_id=user_id) == 0:
        raise AuthError(400, "Kam se kam ek active admin chahiye")
    sets = ["role=?", "active=?", "updated_at=?"]
    args = [new_role, new_active, _iso(_now())]
    if password:
        sets.append("password_hash=?")
        args.append(hash_password(validate_password(password)))
    args.append(user_id)
    with conn:
        conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id=?", args)
    return get_user_by_id(conn, user_id)


def delete_user(conn, user_id):
    row = get_user_by_id(conn, user_id)
    if not row:
        raise AuthError(404, "User nahi mila")
    if row["role"] == "admin" and row["active"] and admin_count(conn, exclude_id=user_id) == 0:
        raise AuthError(400, "Last admin delete nahi ho sakta")
    with conn:
        conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    return True


# ---- brute-force guard ----------------------------------------------------------
def _attempt_key(username_key, ip):
    return f"{username_key}|{ip or '-'}"


def check_lockout(conn, username_key, ip):
    row = conn.execute("SELECT failures, locked_until FROM login_attempts WHERE key=?",
                       (_attempt_key(username_key, ip),)).fetchone()
    if row and row["locked_until"] > _ts():
        wait = row["locked_until"] - _ts()
        raise AuthError(429, f"Bahut zyada galat attempts — {max(1, wait // 60)} minute baad try karein")


def record_failure(conn, username_key, ip):
    key = _attempt_key(username_key, ip)
    now = _ts()
    with conn:
        row = conn.execute("SELECT failures, locked_until FROM login_attempts WHERE key=?",
                           (key,)).fetchone()
        failures = (row["failures"] if row else 0) + 1
        locked = now + LOGIN_LOCK_SEC if failures >= MAX_LOGIN_FAILURES else 0
        conn.execute(
            "INSERT INTO login_attempts(key, failures, locked_until) VALUES(?,?,?)"
            " ON CONFLICT(key) DO UPDATE SET failures=excluded.failures, locked_until=excluded.locked_until",
            (key, failures, locked))


def clear_failures(conn, username_key, ip):
    with conn:
        conn.execute("DELETE FROM login_attempts WHERE key=?", (_attempt_key(username_key, ip),))


# ---- sessions -------------------------------------------------------------------
def _hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn, user_id, remember=False):
    token = secrets.token_urlsafe(32)
    ttl = SESSION_REMEMBER_TTL_SEC if remember else SESSION_TTL_SEC
    now = _ts()
    with conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        conn.execute("INSERT INTO sessions(token_hash, user_id, created_at, expires_at, last_seen)"
                     " VALUES(?,?,?,?,?)",
                     (_hash_token(token), user_id, _iso(_now()), now + ttl, now))
    return token, now + ttl


def get_session(conn, token):
    if not token:
        return None
    row = conn.execute(
        "SELECT s.token_hash, s.expires_at, u.* FROM sessions s JOIN users u ON u.id = s.user_id"
        " WHERE s.token_hash=?", (_hash_token(token),)).fetchone()
    if not row:
        return None
    if row["expires_at"] <= _ts():
        with conn:
            conn.execute("DELETE FROM sessions WHERE token_hash=?", (row["token_hash"],))
        return None
    if not row["active"]:
        return None
    with conn:
        conn.execute("UPDATE sessions SET last_seen=? WHERE token_hash=?", (_ts(), row["token_hash"]))
    return row


def destroy_session(conn, token):
    if not token:
        return
    with conn:
        conn.execute("DELETE FROM sessions WHERE token_hash=?", (_hash_token(token),))


def destroy_user_sessions(conn, user_id, keep_token=None):
    with conn:
        if keep_token:
            conn.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
                         (user_id, _hash_token(keep_token)))
        else:
            conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))


# ---- permission matrix ----------------------------------------------------------
# What each role may do. Keep this in one place so server.py stays readable.
PERMISSIONS = {
    "admin":   {"data:read", "data:write", "data:import", "data:reset", "data:export",
                "users:read", "users:write", "settings:write", "design:write"},
    "manager": {"data:read", "data:write", "data:export",
                "settings:write", "design:write"},
    "user":    {"data:read", "data:write"},
}


def can(role, permission):
    return permission in PERMISSIONS.get(role, set())


def require(role, permission):
    if not can(role, permission):
        raise AuthError(403, "Is role ke paas is action ki permission nahi hai")
