"""SQLite persistence layer for Event Billing — pure Python standard library.

Tables (see schema.sql):
  business / design             single-owner profile + Design Studio settings (1 row each)
  catalog_items / customers     master data
  estimates / estimate_items    estimates + line items (snapshots)
  bills / bill_items / payments bills + line items + payments
  meta                          key/value JSON: nextEst, nextBill, migration flags, revision

Every table also keeps an `extra_json` column so any new field added in the
frontend round-trips without a schema change. The frontend works on one JSON
`state` object; this module maps it to/from the normalised tables atomically.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "data", "event_billing.db")
SCHEMA_VERSION = 1
BACKUP_KEEP = 20
BACKUP_EVERY_SEC = 120

META_REVISION = "__revision"
META_UPDATED_AT = "__updatedAt"
META_SCHEMA_VERSION = "__schemaVersion"
_RESERVED_META = {META_REVISION, META_UPDATED_AT, META_SCHEMA_VERSION}
CORE_KEYS = ("business", "design", "catalog", "customers", "estimates", "bills")
TABLES = ("payments", "bill_items", "bills", "estimate_items", "estimates",
          "catalog_items", "customers", "business", "design", "meta")

# ---- field maps: (column name, state key, kind) --------------------------------
BUSINESS_FIELDS = [(k, k, "text") for k in (
    "name", "branch", "owner", "phone", "email", "address", "logo", "gstin", "state",
    "stateCode", "defaultInvoiceFormat", "bankHolder", "bankName", "bankAccount",
    "bankIfsc", "bankBranch", "terms")]

DESIGN_FIELDS = [
    ("preset", "preset", "text"), ("accent", "accent", "text"), ("font", "font", "text"),
    ("header", "header", "text"), ("frame", "frame", "text"), ("table_style", "table", "text"),
    ("pad", "pad", "text"), ("headSize", "headSize", "num"), ("headGap", "headGap", "num"),
    ("logoSize", "logoSize", "num"), ("titleEst", "titleEst", "text"),
    ("titleBill", "titleBill", "text"), ("footer", "footer", "text"),
    ("titleColor", "titleColor", "text"), ("footerColor", "footerColor", "text"),
    ("showLogo", "showLogo", "bool"), ("showWatermark", "showWatermark", "bool"),
    ("wmOpacity", "wmOpacity", "num"), ("wmSize", "wmSize", "num"), ("wmBills", "wmBills", "bool"),
    ("texts_json", "texts", "json"), ("lines_json", "lines", "json"),
    ("sign", "sign", "text"), ("sigSize", "sigSize", "num"), ("showSign", "showSign", "bool"),
    ("insta", "insta", "text"), ("showQr", "showQr", "bool"), ("qrSize", "qrSize", "num"),
    ("termsSize", "termsSize", "num"), ("termsColor", "termsColor", "text"),
    ("termsBg", "termsBg", "text"), ("termsWidth", "termsWidth", "num"),
    ("termsPad", "termsPad", "num"), ("mv_json", "mv", "json"),
]
DESIGN_JSON_DEFAULTS = {"texts": [], "lines": [], "mv": {}}

CATALOG_FIELDS = [
    ("name", "name", "text"), ("category", "category", "text"), ("unit", "unit", "text"),
    ("basis", "basis", "text"), ("rate", "rate", "num"), ("active", "active", "bool"),
    ("hsn", "hsn", "text"), ("gstRate", "gstRate", "num"),
]
CUSTOMER_FIELDS = [
    ("name", "name", "text"), ("phone", "phone", "text"), ("email", "email", "text"),
    ("address", "address", "text"), ("state", "state", "text"), ("gstin", "gstin", "text"),
]
ITEM_FIELDS = [
    ("catalogId", "catalogId", "text"), ("name", "name", "text"), ("category", "category", "text"),
    ("unit", "unit", "text"), ("basis", "basis", "text"), ("rate", "rate", "num"),
    ("qty", "qty", "num"), ("days", "days", "num"), ("hsn", "hsn", "text"),
    ("gstRate", "gstRate", "num"),
]
ESTIMATE_FIELDS = [
    ("groupId", "groupId", "text"), ("number", "number", "text"), ("version", "version", "num"),
    ("status", "status", "text"), ("customerId", "customerId", "text"),
    ("customerName", "customerName", "text"), ("customerPhone", "customerPhone", "text"),
    ("customerEmail", "customerEmail", "text"), ("customerAddress", "customerAddress", "text"),
    ("customerState", "customerState", "text"), ("customerGstin", "customerGstin", "text"),
    ("eventName", "eventName", "text"), ("venue", "venue", "text"),
    ("startDate", "startDate", "text"), ("endDate", "endDate", "text"),
    ("issueDate", "issueDate", "text"), ("validUntil", "validUntil", "text"),
    ("discount", "discount", "num"), ("notes", "notes", "text"), ("createdAt", "createdAt", "num"),
]
BILL_FIELDS = [
    ("number", "number", "text"), ("estimateId", "estimateId", "text"),
    ("estimateNumber", "estimateNumber", "text"), ("version", "version", "num"),
    ("customerId", "customerId", "text"), ("customerName", "customerName", "text"),
    ("customerPhone", "customerPhone", "text"), ("customerEmail", "customerEmail", "text"),
    ("customerAddress", "customerAddress", "text"), ("customerState", "customerState", "text"),
    ("customerGstin", "customerGstin", "text"), ("eventName", "eventName", "text"),
    ("venue", "venue", "text"), ("startDate", "startDate", "text"), ("endDate", "endDate", "text"),
    ("issueDate", "issueDate", "text"), ("discount", "discount", "num"), ("notes", "notes", "text"),
    ("total", "total", "num"), ("invoiceFormat", "invoiceFormat", "text"),
    ("paymentTerms", "paymentTerms", "text"), ("createdAt", "createdAt", "num"),
]
PAYMENT_FIELDS = [
    ("date", "date", "text"), ("amount", "amount", "num"), ("note", "note", "text"),
]

SPECIAL_KEYS = {
    "catalog_items": {"components"},
    "estimate_items": {"components"},
    "bill_items": {"components"},
    "estimates": {"items"},
    "bills": {"items", "payments"},
}

_last_backup = {}


class ValidationError(ValueError):
    """State JSON valid nahi hai (400)."""


class ConflictError(Exception):
    """Doosre tab/client ne pehle save kar diya (409)."""

    def __init__(self, revision, updated_at, state):
        super().__init__("revision mismatch")
        self.revision = revision
        self.updated_at = updated_at
        self.state = state


# ---- connection / schema --------------------------------------------------------
def connect(db_path):
    conn = sqlite3.connect(db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def init_db(db_path):
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        with open(SCHEMA_PATH, encoding="utf-8") as fh:
            schema = fh.read()
        conn.executescript(schema)
        conn.commit()
    finally:
        conn.close()
    return db_path


# ---- encoding helpers ------------------------------------------------------------
def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _jdump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _encode(kind, value, json_default=None):
    if kind == "json":
        if value is None:
            value = json_default if json_default is not None else []
        return _jdump(value)
    if value is None:
        return None
    if kind == "bool":
        return 1 if value else 0
    if kind == "text":
        if isinstance(value, str):
            return value
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
        return _jdump(value)
    return value  # num


def _decode(kind, value):
    if value is None:
        return None
    if kind == "bool":
        return bool(value)
    if kind == "json":
        return json.loads(value)
    return value


def _extra(obj):
    known = {c for c, _, _ in obj["fields"]} | set(obj.get("state_keys", ())) | {"id"}
    return {k: v for k, v in obj["data"].items() if k not in known}


def _row_to_obj(row, fields, state_keys=(), with_id=False):
    """Table row -> state object. Known fields proper columns se, baaki extra_json se."""
    known = {k for _, k, _ in fields} | set(state_keys)
    out = {}
    if with_id:
        out["id"] = row["id"]
    for col, key, kind in fields:
        out[key] = _decode(kind, row[col])
    extra = json.loads(row["extra_json"] or "{}")
    for k, v in extra.items():
        if k not in known and k != "id":
            out[k] = v
    return out


# ---- meta helpers -----------------------------------------------------------------
def _meta_set(conn, key, value):
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, _jdump(value)))


def _meta(conn):
    out = {}
    for row in conn.execute("SELECT key, value FROM meta"):
        try:
            out[row["key"]] = json.loads(row["value"])
        except (TypeError, ValueError):
            out[row["key"]] = row["value"]
    return out


def current_revision(conn):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (META_REVISION,)).fetchone()
    if not row:
        return 0
    try:
        return int(json.loads(row["value"]))
    except (TypeError, ValueError):
        return 0


def is_initialized(conn):
    return conn.execute("SELECT 1 FROM business WHERE id = 1").fetchone() is not None


def info(conn):
    meta = _meta(conn)
    initialized = is_initialized(conn)
    return {
        "initialized": initialized,
        "revision": current_revision(conn) if initialized else 0,
        "updatedAt": meta.get(META_UPDATED_AT) if initialized else None,
    }


# ---- validation -------------------------------------------------------------------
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
            raise ValidationError(f"{key} must be a list")
        seen = set()
        for i, obj in enumerate(arr):
            if not isinstance(obj, dict):
                raise ValidationError(f"{key}[{i}] must be an object")
            oid = obj.get("id")
            if not isinstance(oid, str) or not oid:
                raise ValidationError(f"{key}[{i}].id must be a non-empty string")
            if oid in seen:
                raise ValidationError(f"duplicate id in {key}: {oid}")
            seen.add(oid)
    for key in ("estimates", "bills"):
        for i, obj in enumerate(state.get(key, [])):
            items = obj.get("items", [])
            if not isinstance(items, list) or any(not isinstance(it, dict) for it in items):
                raise ValidationError(f"{key}[{i}].items must be a list of objects")
            if "components" in obj and obj["components"] is not None and not isinstance(obj["components"], list):
                raise ValidationError(f"{key}[{i}].components must be a list")
    for i, cat in enumerate(state.get("catalog", [])):
        if "components" in cat and cat["components"] is not None and not isinstance(cat["components"], list):
            raise ValidationError(f"catalog[{i}].components must be a list")
    for i, bill in enumerate(state.get("bills", [])):
        pays = bill.get("payments", [])
        if not isinstance(pays, list) or any(not isinstance(p, dict) for p in pays):
            raise ValidationError(f"bills[{i}].payments must be a list of objects")


# ---- write ----------------------------------------------------------------------
def _insert(conn, table, cols, values):
    sql = "INSERT INTO {} ({}) VALUES ({})".format(
        table, ", ".join(cols), ", ".join("?" for _ in cols))
    conn.execute(sql, values)


def _item_row(item, fields, parent_col, parent_id, pos):
    known = {k for _, k, _ in fields} | SPECIAL_KEYS["estimate_items"]
    vals = [_encode(kind, item.get(key)) for _, key, kind in fields]
    comps = item.get("components")
    comps_json = None if comps is None else _jdump(comps)
    extra = {k: v for k, v in item.items() if k not in known}
    cols = [parent_col, "position"] + [c for c, _, _ in fields] + ["components_json", "extra_json"]
    return cols, [parent_id, pos] + vals + [comps_json, _jdump(extra)]


def save_state(conn, state, base_revision=None, allow_missing_base=False):
    """Validate + atomically replace DB contents with `state`.

    Returns (revision, updatedAt). Raises ValidationError / ConflictError.
    Caller must hold the server write lock and be ready to commit.
    """
    validate_state(state)
    base_rev = None
    if base_revision is not None:
        try:
            if isinstance(base_revision, bool):
                raise ValueError
            base_rev = int(base_revision)
        except (TypeError, ValueError):
            raise ValidationError("baseRevision must be an integer")
    initialized = is_initialized(conn)
    cur_rev = current_revision(conn) if initialized else 0
    if initialized and not allow_missing_base:
        if base_rev is None or base_rev != cur_rev:
            latest_state, latest_info = get_state(conn)
            raise ConflictError(cur_rev, latest_info["updatedAt"], latest_state)

    now = _now_iso()
    new_rev = cur_rev + 1

    business = state.get("business") or {}
    design = state.get("design") or {}

    with conn:
        for table in TABLES:
            conn.execute(f"DELETE FROM {table}")

        # business
        b_cols = ["id"] + [c for c, _, _ in BUSINESS_FIELDS] + ["extra_json"]
        b_vals = [1] + [_encode(kind, business.get(key)) for _, key, kind in BUSINESS_FIELDS] + [
            _jdump(_extra({"fields": BUSINESS_FIELDS, "data": business}))]
        _insert(conn, "business", b_cols, b_vals)

        # design (only when provided; warna khaali row)
        d_cols = ["id"] + [c for c, _, _ in DESIGN_FIELDS] + ["extra_json"]
        d_vals = [1]
        for _, key, kind in DESIGN_FIELDS:
            d_vals.append(_encode(kind, design.get(key),
                                  DESIGN_JSON_DEFAULTS.get(key) if kind == "json" else None))
        d_vals.append(_jdump(_extra({"fields": DESIGN_FIELDS, "data": design})))
        _insert(conn, "design", d_cols, d_vals)

        # catalog
        for pos, item in enumerate(state.get("catalog") or []):
            known = {k for _, k, _ in CATALOG_FIELDS} | SPECIAL_KEYS["catalog_items"] | {"id"}
            vals = [_encode(kind, item.get(key)) for _, key, kind in CATALOG_FIELDS]
            comps = item.get("components")
            comps_json = None if comps is None else _jdump(comps)
            extra = {k: v for k, v in item.items() if k not in known}
            cols = ["id", "position"] + [c for c, _, _ in CATALOG_FIELDS] + ["components_json", "extra_json"]
            _insert(conn, "catalog_items", cols, [item["id"], pos] + vals + [comps_json, _jdump(extra)])

        # customers
        for pos, item in enumerate(state.get("customers") or []):
            vals = [_encode(kind, item.get(key)) for _, key, kind in CUSTOMER_FIELDS]
            extra = _extra({"fields": CUSTOMER_FIELDS, "data": item})
            cols = ["id", "position"] + [c for c, _, _ in CUSTOMER_FIELDS] + ["extra_json"]
            _insert(conn, "customers", cols, [item["id"], pos] + vals + [_jdump(extra)])

        # estimates + items
        for pos, est in enumerate(state.get("estimates") or []):
            known = {k for _, k, _ in ESTIMATE_FIELDS} | SPECIAL_KEYS["estimates"] | {"id"}
            vals = [_encode(kind, est.get(key)) for _, key, kind in ESTIMATE_FIELDS]
            extra = {k: v for k, v in est.items() if k not in known}
            cols = ["id", "position"] + [c for c, _, _ in ESTIMATE_FIELDS] + ["extra_json"]
            _insert(conn, "estimates", cols, [est["id"], pos] + vals + [_jdump(extra)])
            for ipos, it in enumerate(est.get("items") or []):
                icols, ivals = _item_row(it, ITEM_FIELDS, "estimate_id", est["id"], ipos)
                _insert(conn, "estimate_items", icols, ivals)

        # bills + items + payments
        used_pay_ids = set()
        for pos, bill in enumerate(state.get("bills") or []):
            known = {k for _, k, _ in BILL_FIELDS} | SPECIAL_KEYS["bills"] | {"id"}
            vals = [_encode(kind, bill.get(key)) for _, key, kind in BILL_FIELDS]
            extra = {k: v for k, v in bill.items() if k not in known}
            cols = ["id", "position"] + [c for c, _, _ in BILL_FIELDS] + ["extra_json"]
            _insert(conn, "bills", cols, [bill["id"], pos] + vals + [_jdump(extra)])
            for ipos, it in enumerate(bill.get("items") or []):
                icols, ivals = _item_row(it, ITEM_FIELDS, "bill_id", bill["id"], ipos)
                _insert(conn, "bill_items", icols, ivals)
            for ppos, pay in enumerate(bill.get("payments") or []):
                pvals = [_encode(kind, pay.get(key)) for _, key, kind in PAYMENT_FIELDS]
                pextra = _extra({"fields": PAYMENT_FIELDS, "data": pay})
                pid = pay.get("id")
                if not isinstance(pid, str) or not pid or pid in used_pay_ids:
                    pid = f"pay-{bill['id']}-{ppos}"
                used_pay_ids.add(pid)
                pcols = ["id", "bill_id", "position"] + [c for c, _, _ in PAYMENT_FIELDS] + ["extra_json"]
                _insert(conn, "payments", pcols, [pid, bill["id"], ppos] + pvals + [_jdump(pextra)])

        # meta: revision info + any non-core top-level keys (nextEst, nextBill, flags…)
        _meta_set(conn, META_REVISION, new_rev)
        _meta_set(conn, META_UPDATED_AT, now)
        _meta_set(conn, META_SCHEMA_VERSION, SCHEMA_VERSION)
        for key, value in state.items():
            if key in CORE_KEYS or key in _RESERVED_META:
                continue
            _meta_set(conn, key, value)

    return new_rev, now


def clear_state(conn):
    with conn:
        for table in TABLES:
            conn.execute(f"DELETE FROM {table}")


# ---- read -----------------------------------------------------------------------
def _items_by_parent(conn, table, parent_col):
    groups = {}
    rows = conn.execute(f"SELECT * FROM {table} ORDER BY {parent_col}, position").fetchall()
    for row in rows:
        obj = _row_to_obj(row, ITEM_FIELDS, {"components"})
        if row["components_json"] is not None:
            obj["components"] = json.loads(row["components_json"])
        groups.setdefault(row[parent_col], []).append(obj)
    return groups


def get_state(conn):
    """Return (state | None, info). Mirrors the frontend's JSON state shape."""
    meta = _meta(conn)
    if not is_initialized(conn):
        return None, {"initialized": False, "revision": 0, "updatedAt": None}

    business_row = conn.execute("SELECT * FROM business WHERE id = 1").fetchone()
    design_row = conn.execute("SELECT * FROM design WHERE id = 1").fetchone()

    state = {}
    state["business"] = _row_to_obj(business_row, BUSINESS_FIELDS)

    catalog = []
    for row in conn.execute("SELECT * FROM catalog_items ORDER BY position"):
        obj = _row_to_obj(row, CATALOG_FIELDS, {"components"}, with_id=True)
        if row["components_json"] is not None:
            obj["components"] = json.loads(row["components_json"])
        catalog.append(obj)
    state["catalog"] = catalog

    state["customers"] = [
        _row_to_obj(row, CUSTOMER_FIELDS, with_id=True)
        for row in conn.execute("SELECT * FROM customers ORDER BY position")
    ]

    est_items = _items_by_parent(conn, "estimate_items", "estimate_id")
    estimates = []
    for row in conn.execute("SELECT * FROM estimates ORDER BY position"):
        obj = _row_to_obj(row, ESTIMATE_FIELDS, {"items"}, with_id=True)
        obj["items"] = est_items.get(row["id"], [])
        estimates.append(obj)
    state["estimates"] = estimates

    bill_items = _items_by_parent(conn, "bill_items", "bill_id")
    pays = {}
    for row in conn.execute("SELECT * FROM payments ORDER BY bill_id, position"):
        pays.setdefault(row["bill_id"], []).append(_row_to_obj(row, PAYMENT_FIELDS, with_id=True))
    bills = []
    for row in conn.execute("SELECT * FROM bills ORDER BY position"):
        obj = _row_to_obj(row, BILL_FIELDS, {"items", "payments"}, with_id=True)
        obj["items"] = bill_items.get(row["id"], [])
        obj["payments"] = pays.get(row["id"], [])
        bills.append(obj)
    state["bills"] = bills

    state["design"] = _row_to_obj(design_row, DESIGN_FIELDS) if design_row else {}

    for key, value in meta.items():
        if key not in _RESERVED_META:
            state[key] = value

    return state, info(conn)


def stats(conn):
    """Row counts (health endpoint / debugging ke liye)."""
    counts = {}
    for table in ("business", "design", "catalog_items", "customers", "estimates",
                  "estimate_items", "bills", "bill_items", "payments"):
        counts[table] = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    return counts


# ---- backups ----------------------------------------------------------------------
def backup_db(db_path, reason="auto", force=False):
    """SQLite backup under data/backups/ (throttled; last BACKUP_KEEP kept)."""
    if not os.path.exists(db_path):
        return None
    now = time.time()
    if not force and now - _last_backup.get(db_path, 0.0) < BACKUP_EVERY_SEC:
        return None
    conn = connect(db_path)
    try:
        if not is_initialized(conn):
            return None
    finally:
        conn.close()
    bdir = os.path.join(os.path.dirname(os.path.abspath(db_path)), "backups")
    os.makedirs(bdir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(bdir, f"event_billing-{stamp}-{reason}.db")
    n = 2
    while os.path.exists(dest):
        dest = os.path.join(bdir, f"event_billing-{stamp}-{reason}-{n}.db")
        n += 1
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    _last_backup[db_path] = now
    files = sorted(f for f in os.listdir(bdir) if f.endswith(".db"))
    for old in files[:-BACKUP_KEEP]:
        try:
            os.remove(os.path.join(bdir, old))
        except OSError:
            pass
    return dest
