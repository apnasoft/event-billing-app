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
- **Design Studio** (`#/design`) — colour presets + custom accent, fonts, header styles, document frame, table styles, custom estimate/bill titles, footer note, logo toggle, estimate watermark (opacity/size, optional on bills), and **drag-to-move text blocks** in the live preview for estimate, GST invoice and simple bill (use the **↔ Move text** button / **✋ Drag text to move** hint above the preview; double-click a moved block to reset it).
- **PDF** — browser print (A4). Turn on "Background graphics" in the print dialog for colours/watermarks.
- **Themes** — Light / Dark / Night / Vivid for the app UI; documents always print as white paper.

## Run

Open `index.html` directly in a browser, or serve the folder:

```bash
python -m http.server 8765
# then open http://localhost:8765/index.html
```

## Files

- `index.html` — the complete app (HTML + CSS + JS, watermark logo embedded as data URI).
- `assets/watermark-logo.webp` (plus `.png` and original `.jpg`) — source copies of the estimate watermark logo.

## Notes

- State is stored under the `eventBilling.v1` key in `localStorage`. Use **Business Profile → Reset all data** to restore the demo set.
- Demo seed includes sample catalog items, packages, estimates and a bill with an advance payment.
