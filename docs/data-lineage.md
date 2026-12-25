# Data lineage

How each amount on the page leads back to a record.

| Amount | Calculated from | Stored in | Native proof |
|---|---|---|---|
| Site request | Submitted measurements of the period | Certificate line | – |
| Pending variation | Lines whose variation is not effective on the work date | Certificate line | – |
| Deferred | Requested less accepted, with a reason | Certificate line | – |
| Certified | Accepted quantity at the frozen price | Certificate, snapshot | Order line, delivered quantity |
| Advance recovered | 20% of certified to date, up to the advance received | Certificate, snapshot | Down payment line of the invoice |
| Invoice total | Certified less recovered | Certificate, snapshot | `account.move.amount_total` |
| Retained | 10% of certified to date, up to the cap | Certificate, snapshot | Second receivable line |
| Current installment | Invoice less retained | Certificate, snapshot | First receivable line |
| Received, open | – | Never stored | Reconciliation of each receivable line |
| Purchase exposure | Analytic share of the project | Never stored | Purchase lines and posted vendor bills |

## Dates

- A certificate collects submitted measurements dated up to the end of its period, late ones included.
- A resubmission belongs to the period in which the work was inspected again. It points to the earlier
  certificate line, and the open deferral limits its quantity.
- A variation counts from its effective date. That date must fall after the last certificate period. Once it is approved,
  an engineer cannot send work dated earlier. Work that was sent before stays in the request and is never accepted.
- "Today" is the date in the contract's time zone. The demonstration sets a fixed date.
- An installment is due today on its date and overdue from the next day.

## What the snapshot keeps

Terms, quantities, prices, decisions, actors, times, file digests and the digest that the client
reviewed. Settlement is not in it. The trace view and the portal show settlement with its own date.
