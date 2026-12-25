# Architecture

```
miqdar_demo ──► miqdar_portal ──► miqdar_billing ──► miqdar_core ──► sale_project, mail
        └─────► miqdar_cost ─────────────────────────► miqdar_core
```

Dependencies point one way. A static test checks it.

## The calculation

`miqdar_core/engine` is plain Python with exact decimals. It imports neither Odoo nor the test oracle.
Previews, validation, certificates and documents all call the same `evaluate()`.

- The value of a line is `V(previous + accepted) − V(previous)`, where `V` rounds price × cumulative
  quantity half up. Small quantities therefore never gain or lose a fil over several periods.
- Recovery and retention are cumulative targets. A period takes the target now less the target before.
- The engine compares the recorded history with those targets. If they disagree it stops with
  `history_mismatch` and revalues nothing.

Odoo stores the decimal inputs as floats. They pass through a strict parser before any arithmetic, and
money is compared with the currency's own rounding.

## The certificate

`draft → submitted → accepted → certified`, with `referred`, `declined` and `withdrawn` on the side.
Submitting writes an immutable revision: a canonical JSON payload and its SHA-256. The client decides
on that digest, and the controller can certify only the revision that the client accepted.
Certifying stores a snapshot and both PDFs. Reprints return those bytes.

## The invoice

The bridge uses extension points that Odoo offers:

| Need | Native mechanism |
|---|---|
| Certified lines | `sale.order.line._prepare_invoice_line(quantity=…)` |
| Advance | The down payment wizard, fixed amount |
| Recovery | A −1 × amount line on the same down payment order line |
| Two due dates | A payment term with one fixed line and the balance |
| Receipts | The payment wizard, opened on one installment |
| Reversal | Odoo's reversal, then a linked replacement |

After creation the add-on compares the invoice with the certificate. Any difference raises an error,
and the transaction rolls back. The same comparison runs again when the invoice is posted and whenever
its state is shown.

## Consistency

| Invariant | Guard |
|---|---|
| Quantity within scope | Contract lock, then a fresh sum of the history |
| One current invoice for a certificate | Partial unique index |
| One open certificate for a contract | Partial unique index |
| One current revision of a measurement | Partial unique index |
| Decision on the latest revision | Revision number and digest |

The lock is an `UPDATE` of a counter on the contract. Odoo runs at REPEATABLE READ, where a plain
`SELECT … FOR UPDATE` can wait and then continue on an old snapshot. The update makes the second
transaction fail, and Odoo retries the request from a fresh one. `tools/runtime/contention.py`
exercises this with committed connections.

## Alternatives rejected

| Idea | Why not |
|---|---|
| A separate ledger of balances | Two sources of truth. Balances come from journal items. |
| Milestone or delivered-quantity invoicing alone | It has no client decision, no evidence rule and no frozen document. |
| Retention as a negative invoice line | It hides revenue, and the retained sum gets no due date of its own. |
| Record access for portal users | One wrong rule would expose costs or files. The portal gets a plain projection. |
| Storing the billing state | It goes stale after a reversal. It is derived from the invoice each time. |
