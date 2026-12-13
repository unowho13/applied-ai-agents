# POL-002 Accounts Payable and Three-Way Match

Owner: Global Finance Controller. Applies to every {{COMPANY}} entity.

## 1. Invoice receipt

- Vendors send invoices to the entity's AP mailbox. AP records each invoice within 5 business days of receipt.
- An invoice must show: vendor name and tax number, invoice number and date, our PO number, our legal entity, line items, net amount, tax rate and tax amount, total, and currency.
- Japan: invoices must also show the supplier's Qualified Invoice registration number (see POL-005).

## 2. Three-way match

AP matches the invoice to the PO and to the goods receipt (or service confirmation) before approval.

- **Tolerance:** an invoice may exceed the PO by the lesser of {{TOL_PCT}} or USD {{TOL_USD}} equivalent (converted at the invoice-date rate). Anything above that is put **on hold for price variance** until the requester gets a PO change or a credit note.
- No receipt yet: the invoice waits for the receipt.
- Invoices below the PO amount are paid as billed (partial billing is allowed).

## 3. Holds

AP puts an invoice on hold, and does not pay it, when:

- it exceeds PO tolerance (price variance);
- it has no PO and is not in a PO-exempt category (no purchase order);
- it looks like a duplicate: same vendor and same amount as an earlier invoice, with the same or a very similar invoice number;
- the tax rate is wrong for the country (incorrect tax rate);
- the vendor is On hold or Blocked in the vendor master.

Holds are released only by AP, after the cause is fixed. If a duplicate has already been paid, AP asks the vendor for a refund or credit note.

## 4. Payment terms

Standard terms by vendor country (the vendor master and contract can override):

| Vendor country | Standard terms |
|---|---|
| United States | Net 30 (some vendors Net 45 or 60) |
| United Kingdom | Net 30 (some vendors Net 45) |
| Germany | Net 30; many vendors offer 2% discount if paid within 14 days |
| Japan | End of the month following the invoice month |

**Early-payment discounts:** take a 2%/14-day discount whenever the invoice can be approved in time; it is worth about 37% a year.

## 5. Payment runs

Payments are released only in scheduled payment runs, at the entity's local time:

| Entity | Payment runs |
|---|---|
| United States (Chicago) | Tuesday and Thursday, 14:00 Central time |
| United Kingdom (Manchester) | Tuesday and Thursday, 14:00 UK time |
| Germany (Stuttgart) | Tuesday and Thursday, 14:00 German time |
| Japan (Osaka) | The 10th and the last business day of each month, 10:00 Japan time |

- AP pays on the last run on or before the due date (or the discount date when a discount is taken). Public holidays are not modelled in this demo.
- **Approval cutoff:** an invoice must be approved at least 24 hours before the run's release time to be included. Approvers in other time zones should convert the cutoff to their local time.
- Domestic payments use the local scheme (ACH, BACS, SEPA, Zengin). Cross-border payments use SWIFT in the invoice currency.

## 6. Late payments

Pay on time. Late payment damages vendor relationships and can trigger late-payment interest under the contract (typically 1% per month). AP reports late payments by vendor every month.
