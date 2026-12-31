# Event Billing — Estimate & Bill

Web app for event business owners: catalog & rate list, estimate builder, packages, GST invoice & simple bill PDFs, payments tracking, and a Design Studio to customise the document look.

Frontend is a single `index.html`; locally **all data is stored in a SQLite database** through a small zero-dependency Python server (`server.py` + `db.py` + `schema.sql`). Works fully offline. Currency: INR (₹).

## Live (cloud) deployment — Vercel

**Live app:** https://event-billing-app-ten.vercel.app (login page: `/login.html`)

- Static frontend served by Vercel CDN + one Python serverless function `api/index.py` (stdlib only, same REST contract as `server.py`).
- Serverless has no persistent disk, so cloud mode keeps app data in a **private Vercel Blob** store as JSON documents: shared state for `admin`/`manager`, separate state per `user` role, immutable versions (no stale CDN reads) and last 10 backups. Auth data (users, sessions, login attempts) also lives in Blob.
- Login/register set an HttpOnly `eb_session` cookie (plus return a Bearer token) so `/api/export` works from a normal download link.
- Local `server.py` + SQLite flow below is unchanged and still used for local/offline development (`python server.py`).
- Redeploy: `vercel --prod` from the project root (Vercel CLI logged in, project linked, `BLOB_READ_WRITE_TOKEN` from the linked Vercel Blob store). Optional `BLOB_STATE_PREFIX` env var isolates an environment's Blob prefix (default `event-billing`).
- ⚠️ Demo accounts (`admin/admin123`, `manager/manager123`, `user/user123`) are seeded on first use and public registration lets the user pick any role (`admin`/`manager`/`user`). On a public URL change the default passwords immediately.

## Features

- **Dashboard** — estimates, accepted value, billed, received, outstanding, recent estimates, bills to collect.
- **Estimates** — line items (Per day, Per event, One-time, Package, N/A not billed) with qty × days × rate override, fixed discount or final-amount override, notes/terms. Snapshot saved on Save; status flow Draft → Sent → Accepted / Declined. Revising creates a new version (old version stays locked).
- **Packages** — bundled at one customer price; the customer PDF lists each component as a sub-row (name + qty/days) with no separate rates ("In package" / "Included").
- **Bills & Payments** — create a bill from an accepted estimate (one bill per estimate number); GST Invoice (Tally-style, GST-inclusive, HSN/SAC, CGST/SGST or IGST, Tax Analysis, amount in words, bank details, declaration) or Simple Bill, per-bill format + payment terms; record payments (never more than balance).
- **Asset Catalog** — per day / per event / one-time / package / N/A items, optional price, HSN & GST rate, inactive items, delete.
- **Customers** — saved customer details with state & GSTIN.
- **Business Profile** (`#/settings`) — business name, **branch name** (optional — shows under the business name on estimate, simple bill and GST invoice, plus GST Dispatch From), owner, contact, address, GSTIN/state, bank details, logo, default bill format and default estimate terms.
- **Design Studio** (`#/design`) — **20 ready-made templates** (one-click colour + font + header + frame + table format; fine-tune any style afterwards without losing custom text or moved positions), colour presets + custom accent, **fonts (10: Segoe UI, Georgia, Times, Arial, Calibri, Cambria, Tahoma, Trebuchet, Verdana, Courier)**, **header styles (6: Classic, Centered, Banner, Minimal, Side bar, Boxed)**, **header size (70–130%) + line-gap (0–20px) sliders** to compact or enlarge the logo / business name / address / contact lines / title on estimate, simple bill and GST invoice, **document frame (7: none, single line, double line, rounded, dashed line, top accent bar, soft shadow)**, **table styles (7: soft header, accent header, lines only, striped rows, dark header, grid lines, plain)**, **page spacing (Compact / Normal / Roomy — page margin + section gaps)**, custom estimate/bill titles, footer note, **title colour + footer colour pickers** (apply to estimate / simple bill / GST invoice title & footer lines; ↺ Default returns to the theme colour; banner header keeps its title white), **Terms block styling** (box width 40–100%, padding 40–250%, font size 80–160%, text colour & background colour with ↺ Default reset), logo toggle, **header logo size slider (40–250%)** to resize the business logo on estimate / simple bill / GST invoice (combined with header size; live preview + drag if needed), estimate watermark (opacity/size, optional on bills), **signature logo + Instagram QR** (upload a signature image — PNG transparency preserved, resized automatically — with show/hide toggle and 40–200% size slider; it appears above "Authorised Signatory" on estimate, simple bill and GST invoice. Enter an Instagram username (`@yourbrand`) or full profile link to generate a scannable QR fully offline — no internet or external service — with show/hide toggle and 60–160% size slider; the QR appears on estimate/simple bill beside the signature and on GST invoice in the Declaration section), **custom text lines** (add any extra line — address, offer, bank details, note — with target document: all / estimate / bills / GST only / simple bill only, placement: below header / before items table / above footer, alignment left/center/right and bold; edit or delete anytime; each line renders in the PDF and is draggable in the preview), **divider lines** (add new horizontal lines anywhere in the format — target document, placement below header / before items table / above footer, alignment, width 20–100%, thickness 1–8px, style solid/dashed/dotted/double and colour with ↺ Default = theme accent; edit/delete anytime; draggable in the preview), and **per-item drag-to-move** in the live preview for estimate, GST invoice and simple bill — every visual block has its own position: logo, each business/customer/event line, document title, **the horizontal header divider line** (the line under the header can be dragged up/down/left/right like any other item), stamp, doc info lines, table header bar, **every item row & package sub-row**, tax rows, each totals/payment line, terms, bank/declaration/signatory lines, custom text lines, added divider lines, notes and both footer lines (use **↔ Move items** / **✋ Drag any item** above the preview; double-click any moved item to reset it, or reset all from the Move items card). An explicit **💾 Save** button sits beside **Reset to default** in the Design Studio toolbar (changes already auto-save; Save normalizes and confirms with a toast).
- **PDF** — browser print (A4) with automatic **single-page fit** (long estimates, simple bills and GST invoices automatically scale down at print time to fit neatly on one A4 page, keeping the watermark centered). Turn on "Background graphics" in the print dialog for colours/watermarks.
- **Themes** — Light / Dark / Night / Vivid for the app UI; documents always print as white paper.

## Run (SQLite server — recommended)

Requires only **Python 3.8+** (standard library; koi `pip install` nahi).

```bash
python server.py
# http://localhost:8765/login.html pe login page khud khulegi
```

Windows par `start.bat` double-click bhi kar sakte ho. Options: `python server.py --port 9000`, `--host 0.0.0.0` (LAN/phone), `--no-browser`, `--db path`.

- Pehli baar khali DB ke saath: browser me pehle se pada data (localStorage) automatically SQLite me migrate ho jaata hai.
- Uske baad har save SQLite (`data/event_billing.db`) me jaata hai; har save se pehle DB ka backup `data/backups/` me banta hai (last 20). localStorage sirf mirror/offline fallback rehta hai.
- Sample data se start karna ho: `python server.py --seed-from data/sample-eventBilling-v1.json`.
- `index.html` direct kholo (`file://`) ya purana `python -m http.server 8765` chalao to app pehle ki tarah localStorage par chalti hai (sidebar me "Offline mode" dikhega).

### Login / roles (roll-based)

Server pe auth required hai — `/api/*` endpoints (data, state, import, reset, export) ko session cookie se protect karta hai. Login page (`/login.html`) mein login karo.

Default accounts (pehle run par auto-created, password ke saath):
- `admin` / `admin123` — poora access (data, users manage, import, reset, export)
- `manager` / `manager123` — app data + export; users manage nahi
- `user` / `user123` — sirf apna data (har `user` ke liye apna DB file `data/user-<username>/event_billing.db` hota hai)

Auth endpoints:

| Method | Path | Kaam |
| --- | --- | --- |
| POST | `/api/auth/login` | `{username, password}` → session cookie set karta hai |
| POST | `/api/auth/register` | `{username, password, confirm, role}` — role: `admin` / `manager` / `user`; register ke baad login bhi hota hai |
| POST | `/api/auth/logout` | session destroy karta hai |
| GET | `/api/auth/me` | current user |
| GET | `/api/auth/users` | user list (admin only) |
| PUT | `/api/auth/users` | `{id, role?, active?, password?}` update (admin only) |
| DELETE | `/api/auth/users/<id>` | user delete (admin only) |

Permission matrix:
- **admin** — data (read/write/import/reset/export), users manage, settings.
- **manager** — data (read/write/export), settings; users manage nahi.
- **user** — sirf apna data (own DB file).

Brute-force guard: 8 galat login attempts ke baad 15 minute lock.

### Storage: SQLite

`data/event_billing.db` — tables: `business`, `design` (1 row each), `catalog_items`, `customers`, `estimates` + `estimate_items`, `bills` + `bill_items` + `payments`, `meta` (nextEst/nextBill, migration flags, revision). Har table me `extra_json` bhi hai taaki naya field bina schema change ke round-trip ho. Schema: `schema.sql`.

### REST API (`server.py`) — auth required (session cookie)

| Method | Path | Kaam |
| --- | --- | --- |
| GET | `/api/health` | server + DB status, row counts |
| GET | `/api/state` | poora state + `revision`, `updatedAt` |
| PUT / POST | `/api/state` | `{state, baseRevision}` save; purana `baseRevision` ho to `409` + latest state (doosre tab se conflict) |
| DELETE | `/api/state` | sab data clear (backup ke baad) |
| GET | `/api/export` | JSON backup download |
| POST | `/api/import` | JSON state import (backup ke baad replace) |
| GET | `/api/estimates[/<id>]`, `/api/bills[/<id>]`, `/api/catalog`, `/api/customers` | read-only normalized data |

### Tests

```bash
python -m unittest discover -s tests -v   # db + API tests (stdlib unittest)
```

## Files

```
event-billing-app/
├── index.html        — app shell (styles/JS static/ me)
├── login.html        — login / register shell (styles/JS static/ me)
├── server.py         — local server: static app + JSON API (ThreadingHTTPServer, stdlib only)
├── api/index.py      — Vercel serverless API (same REST contract, Vercel Blob storage)
├── vercel.json       — `/api/*` rewrites → `api/index.py`
├── .vercelignore     — cloud upload se local DB/tests/docs/secrets exclude
├── auth.py           — roll-based auth: users, PBKDF2, sessions, permissions
├── db.py             — SQLite layer: normalized tables ↔ app state, revisions, backups
├── schema.sql        — SQLite schema
├── start.bat         — Windows one-click start (python server.py)
├── static/
│   ├── css/          — app.css (index), login.css (login page)
│   └── js/           — app.js (poora frontend logic), login.js (login/register logic)
├── assets/           — watermark logo images (source copies)
├── data/             — event_billing.db, auth.db (users + sessions), backups/, sample JSON
└── tests/            — test_db.py, test_server.py (stdlib unittest)
```

- `index.html` — app shell; styles `static/css/app.css`, logic `static/js/app.js` (localStorage mirror + SQLite API sync, watermark logo embedded as data URI, offline pure-JS QR generator for Instagram QR).
- `login.html` — login / register shell; styles `static/css/login.css`, logic `static/js/login.js` (served at `/login.html`).
- `auth.db` — ab `data/auth.db` me hai (users + sessions; git me commit nahi hota).
- `data/sample-eventBilling-v1.json` — sample data (`--seed-from` ke liye). Real DB (`data/*.db`, `data/backups/`) git me commit nahi hoti.

## Notes

- Data SQLite me: `data/event_billing.db`. **Business Profile → Data** se JSON backup download ya demo reset.
- Do tabs me kaam karne par: jo pehle save karega uska data rahega; doosra tab latest server state load kar lega (purana local edit `eventBilling.v1.backup` me safe rehta hai).
- Demo seed includes sample catalog items, packages, estimates and a bill with an advance payment.
