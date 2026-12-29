# Event Billing — Estimate & Bill

Single-file web app for event business owners: catalog & rate list, estimate builder, packages, GST invoice & simple bill PDFs, payments tracking, and a Design Studio to customise the document look.

Everything runs offline in the browser — data is stored in `localStorage` (single owner, no backend). Currency: INR (₹).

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

## Run

Open `index.html` directly in a browser, or serve the folder:

```bash
python -m http.server 8765
# then open http://localhost:8765/index.html
```

## Files

- `index.html` — the complete app (HTML + CSS + JS, watermark logo embedded as data URI, offline pure-JS QR generator for Instagram QR).
- `assets/watermark-logo.webp` (plus `.png` and original `.jpg`) — source copies of the estimate watermark logo.

## Notes

- State is stored under the `eventBilling.v1` key in `localStorage`. Use **Business Profile → Reset all data** to restore the demo set.
- Demo seed includes sample catalog items, packages, estimates and a bill with an advance payment.
