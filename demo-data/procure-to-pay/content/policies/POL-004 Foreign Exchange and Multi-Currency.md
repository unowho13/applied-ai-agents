# POL-004 Foreign Exchange and Multi-Currency

Owner: Treasury (Finance). Applies to every {{COMPANY}} entity.

## 1. Currencies

The group reports in US dollars (USD). Each entity keeps its books in its own currency: USD (United States), GBP (United Kingdom), EUR (Germany) and JPY (Japan). Vendors invoice in their own currency; a cross-border purchase is invoiced and paid in the vendor's currency.

## 2. Corporate daily rate

Treasury publishes one corporate rate per currency per business day, stored in the procurement database as units of currency per 1 USD (for example 0.7600 GBP or 152.30 JPY per USD). On weekends the last business day's rate applies. To convert to USD, divide the amount by the rate.

## 3. Which date's rate to use

| Purpose | Rate date |
|---|---|
| Approval limits and quote thresholds | PO date |
| Spend reporting and budgets | Invoice date |
| Payments | Payment date |
| Budgets | Budget rate set on the first business day of the fiscal year |

The difference between an invoice's USD value on the invoice date and on the payment date is a **realized FX gain or loss**, reported by Treasury monthly.

## 4. Live rates

Live market rates (for example the European Central Bank daily reference rates) may be used for estimates and "what would this cost today" questions only. Never use a live rate to approve a PO, book an invoice or report spend: use the corporate rate for the relevant date.
