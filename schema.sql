-- Event Billing — Estimate & Bill: SQLite schema
-- Single-owner app: ek hi business profile + design hota hai; baaki sab rows.
-- Har table me `extra_json` hai taaki app ka koi bhi naya field bina schema change
-- ke round-trip ho sake (known fields proper columns me rehte hain).

PRAGMA foreign_keys = ON;

-- App-level settings: nextEst / nextBill, migration flags, aur koi bhi extra top-level key.
CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL            -- JSON encoded
);

CREATE TABLE IF NOT EXISTS business (
  id                   INTEGER PRIMARY KEY CHECK (id = 1),
  name                 TEXT,
  branch               TEXT,
  owner                TEXT,
  phone                TEXT,
  email                TEXT,
  address              TEXT,
  logo                 TEXT,
  gstin                TEXT,
  state                TEXT,
  stateCode            TEXT,
  defaultInvoiceFormat TEXT,
  bankHolder           TEXT,
  bankName             TEXT,
  bankAccount          TEXT,
  bankIfsc             TEXT,
  bankBranch           TEXT,
  terms                TEXT,
  extra_json           TEXT NOT NULL DEFAULT '{}'
);

-- Design Studio settings (ek row). Nested lists/maps JSON columns me.
CREATE TABLE IF NOT EXISTS design (
  id           INTEGER PRIMARY KEY CHECK (id = 1),
  preset       TEXT,
  accent       TEXT,
  font         TEXT,
  header       TEXT,
  frame        TEXT,
  table_style  TEXT,              -- app key: `table`
  pad          TEXT,
  headSize     NUMERIC,
  headGap      NUMERIC,
  logoSize     NUMERIC,
  titleEst     TEXT,
  titleBill    TEXT,
  footer       TEXT,
  titleColor   TEXT,
  footerColor  TEXT,
  showLogo     INTEGER,
  showWatermark INTEGER,
  wmOpacity    NUMERIC,
  wmSize       NUMERIC,
  wmBills      INTEGER,
  texts_json   TEXT,              -- app key: `texts` (custom text lines)
  lines_json   TEXT,              -- app key: `lines` (divider lines)
  sign         TEXT,
  sigSize      NUMERIC,
  showSign     INTEGER,
  insta        TEXT,
  showQr       INTEGER,
  qrSize       NUMERIC,
  termsSize    NUMERIC,
  termsColor   TEXT,
  termsBg      TEXT,
  termsWidth   NUMERIC,
  termsPad     NUMERIC,
  mv_json      TEXT,              -- app key: `mv` (moved item offsets)
  extra_json   TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS catalog_items (
  id              TEXT PRIMARY KEY,
  position        INTEGER NOT NULL DEFAULT 0,
  name            TEXT,
  category        TEXT,
  unit            TEXT,
  basis           TEXT,
  rate            NUMERIC,
  active          INTEGER,
  hsn             TEXT,
  gstRate         NUMERIC,
  components_json TEXT,           -- packages: included component snapshots
  extra_json      TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS customers (
  id         TEXT PRIMARY KEY,
  position   INTEGER NOT NULL DEFAULT 0,
  name       TEXT,
  phone      TEXT,
  email      TEXT,
  address    TEXT,
  state      TEXT,
  gstin      TEXT,
  extra_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS estimates (
  id              TEXT PRIMARY KEY,
  position        INTEGER NOT NULL DEFAULT 0,
  groupId         TEXT,
  number          TEXT,
  version         NUMERIC,
  status          TEXT,
  customerId      TEXT,
  customerName    TEXT,
  customerPhone   TEXT,
  customerEmail   TEXT,
  customerAddress TEXT,
  customerState   TEXT,
  customerGstin   TEXT,
  eventName       TEXT,
  venue           TEXT,
  startDate       TEXT,
  endDate         TEXT,
  issueDate       TEXT,
  validUntil      TEXT,
  discount        NUMERIC,
  notes           TEXT,
  createdAt       NUMERIC,
  extra_json      TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS estimate_items (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  estimate_id     TEXT NOT NULL REFERENCES estimates(id) ON DELETE CASCADE,
  position        INTEGER NOT NULL DEFAULT 0,
  catalogId       TEXT,
  name            TEXT,
  category        TEXT,
  unit            TEXT,
  basis           TEXT,
  rate            NUMERIC,
  qty             NUMERIC,
  days            NUMERIC,
  hsn             TEXT,
  gstRate         NUMERIC,
  components_json TEXT,
  extra_json      TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_estimate_items_estimate ON estimate_items(estimate_id);

CREATE TABLE IF NOT EXISTS bills (
  id              TEXT PRIMARY KEY,
  position        INTEGER NOT NULL DEFAULT 0,
  number          TEXT,
  estimateId      TEXT,
  estimateNumber  TEXT,
  version         NUMERIC,
  customerId      TEXT,
  customerName    TEXT,
  customerPhone   TEXT,
  customerEmail   TEXT,
  customerAddress TEXT,
  customerState   TEXT,
  customerGstin   TEXT,
  eventName       TEXT,
  venue           TEXT,
  startDate       TEXT,
  endDate         TEXT,
  issueDate       TEXT,
  discount        NUMERIC,
  notes           TEXT,
  total           NUMERIC,
  invoiceFormat   TEXT,
  paymentTerms    TEXT,
  createdAt       NUMERIC,
  extra_json      TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS bill_items (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  bill_id         TEXT NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
  position        INTEGER NOT NULL DEFAULT 0,
  catalogId       TEXT,
  name            TEXT,
  category        TEXT,
  unit            TEXT,
  basis           TEXT,
  rate            NUMERIC,
  qty             NUMERIC,
  days            NUMERIC,
  hsn             TEXT,
  gstRate         NUMERIC,
  components_json TEXT,
  extra_json      TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_bill_items_bill ON bill_items(bill_id);

CREATE TABLE IF NOT EXISTS payments (
  id         TEXT PRIMARY KEY,
  bill_id    TEXT NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
  position   INTEGER NOT NULL DEFAULT 0,
  date       TEXT,
  amount     NUMERIC,
  note       TEXT,
  extra_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_payments_bill ON payments(bill_id);
