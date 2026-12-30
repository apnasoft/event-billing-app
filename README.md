# Event Billing — Estimate & Bill

Web app for event business owners: catalog & rate list, estimate builder, packages, GST invoice & simple bill PDFs, payments tracking, and a Design Studio to customise the document look.

Frontend is a single `index.html`; **all data is stored in a SQLite database** through a small zero-dependency Python server (`server.py` + `db.py` + `schema.sql`). Single owner, no login, works fully offline. Currency: INR (₹).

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
# http://localhost:8765/index.html khud khul jayega
```

Windows par `start.bat` double-click bhi kar sakte ho. Options: `python server.py --port 9000`, `--host 0.0.0.0` (LAN/phone), `--no-browser`, `--db path`.

- Pehli baar khali DB ke saath: browser me pehle se pada data (localStorage) automatically SQLite me migrate ho jaata hai.
- Uske baad har save SQLite (`data/event_billing.db`) me jaata hai; har save se pehle DB ka backup `data/backups/` me banta hai (last 20). localStorage sirf mirror/offline fallback rehta hai.
- Sample data se start karna ho: `python server.py --seed-from data/sample-eventBilling-v1.json`.
- `index.html` direct kholo (`file://`) ya purana `python -m http.server 8765` chalao to app pehle ki tarah localStorage par chalti hai (sidebar me "Offline mode" dikhega).

### Storage: SQLite

`data/event_billing.db` — tables: `business`, `design` (1 row each), `catalog_items`, `customers`, `estimates` + `estimate_items`, `bills` + `bill_items` + `payments`, `meta` (nextEst/nextBill, migration flags, revision). Har table me `extra_json` bhi hai taaki naya field bina schema change ke round-trip ho. Schema: `schema.sql`.

### REST API (`server.py`)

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

## Deploy on Vercel (cloud, Vercel Blob storage)

Live app: **https://event-billing-app.vercel.app** (team `sonutech`).

Serverless function ke paas disk nahi hoti, isliye cloud par SQLite ki jagah wahi app state **Vercel Blob** (private store) me ek JSON document ke roop me rehta hai. Frontend ka API contract bilkul same hai, koi code change nahi:

- `api/index.py` — ek hi serverless function (Python stdlib only). `vercel.json` ke rewrites `/api/state`, `/api/health`, `/api/export`, `/api/import` ko `/api/index?route=...` par bhejte hain.
- Blob layout: `event-billing/state.json` = `{revision, updatedAt, state}`, aur `event-billing/backups/<revision:012d>-<timestamp>.json` (har save par, last 20 rakhe jaate hain).
- Concurrency: Blob ETag (`x-if-match`) + monotonic `revision` — purana `baseRevision` aaye to `409` + latest state, bilkul local server jaisa.
- Store private hai, isliye har request (content read included) `Authorization: Bearer $BLOB_READ_WRITE_TOKEN` ke saath jaati hai.

### Deploy kaise karein

```bash
vercel link                 # project se link (ya naya project)
vercel storage create event-billing-state --type blob --access private
vercel storage connect event-billing-state --yes   # project me env vars add karta hai
vercel deploy --prod
```

Required env vars (storage connect khud set karta hai): `BLOB_READ_WRITE_TOKEN`, `BLOB_STORE_ID`. Optional: `BLOB_STATE_PREFIX` (default `event-billing`, tests ise badalte hain).

Cloud tests (mock Blob API, koi network nahi):

```bash
python -m unittest tests.test_cloud -v
```

`.vercelignore` ki wajah se sirf `index.html`, `assets/` aur `api/` upload hote hain — local server, tests aur asli DB (`data/`) kabhi cloud par nahi jaate.

## Files

- `index.html` — the complete frontend (HTML + CSS + JS, localStorage mirror + SQLite API sync, watermark logo embedded as data URI, offline pure-JS QR generator for Instagram QR).
- `server.py` — local server: static app + JSON API (`ThreadingHTTPServer`, stdlib only).
- `db.py` — SQLite layer: normalized tables ↔ app state, revisions/conflicts, backups.
- `schema.sql` — SQLite schema.
- `start.bat` — Windows one-click start (`python server.py`).
- `api/index.py` — Vercel serverless API (Vercel Blob cloud storage, same contract as `server.py`); `vercel.json` rewrites + `.vercelignore` upload rules.
- `tests/` — `test_db.py`, `test_server.py`, `test_cloud.py`.
- `assets/watermark-logo.webp` (plus `.png` and original `.jpg`) — source copies of the estimate watermark logo.
- `data/sample-eventBilling-v1.json` — sample data (`--seed-from` ke liye). Real DB (`data/event_billing.db`, `data/backups/`) git me commit nahi hoti.

## Notes

- Data SQLite me: `data/event_billing.db`. **Business Profile → Data** se JSON backup download ya demo reset.
- Do tabs me kaam karne par: jo pehle save karega uska data rahega; doosra tab latest server state load kar lega (purana local edit `eventBilling.v1.backup` me safe rehta hai).
- Demo seed includes sample catalog items, packages, estimates and a bill with an advance payment.
