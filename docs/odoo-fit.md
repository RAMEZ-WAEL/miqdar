# Fit with standard Odoo

Designed against the Odoo 20.0 source at commit `c70d4835f0672b97cb903715a68aa2ec37660dfd` and run on the
official image, Odoo Server 20.0-20261215.

| Need | Standard Odoo 20 Community | Configured here | Added in Python |
|---|---|---|---|
| Quotation, order, project, tasks | Yes | Service products on delivered quantity | Link to the measured contract |
| Priced scope | Order lines | – | Stable codes, CSV preview, frozen baseline |
| Variation | Edit the order | – | Separate approval, effective date, evidence |
| Site quantities | Delivered quantity, one number | – | Increments, evidence, revisions, replay |
| Client approval | Portal signature on a quotation | – | Decision for each line of an exact revision |
| Advance | Down payment | Fixed amount | Check of amount and role |
| Retention | Payment terms | One term for each certificate | Cumulative target with a cap, release |
| Invoice, receipt, reversal | Yes | – | Comparison with the certificate |
| Purchase commitment | Purchase orders with analytic distribution | – | Project share of ordered, billed and open |
| Documents | QWeb | Paper format | Snapshot and stored bytes |

Construction and milestone features exist in Odoo's own offer and in published modules. This project
does not replace them. It adds review history, reconciliation and reproducible evidence.

## Behaviour that other modules keep

- Invoicing an ordinary order is unchanged. A batch that contains a measured contract is refused as a
  whole, with the order names, so nothing is skipped silently.
- Posting an ordinary customer invoice costs two extra indexed searches.
- `miqdar_core` raises the native accuracy of Product Unit from two to three decimals when it is installed, and
  never lowers it. With two, Odoo would bill 100.125 m² as 100.13. Lowering it later stops new invoices with a
  message.
- A manual invoice without a link to the order cannot be recognised. That limit is deliberate.

## Native settings worth choosing

- **Downpayment Account** (Sales settings). The demonstration points it at a liability account, so the advance is
  owed to the customer until certified work recovers it. Without the setting Odoo books it as income. The totals
  and the two due dates are the same either way.
- **Languages.** Each certificate stores one PDF for every installed language of English and Arabic. A site with
  one of them issues that one only.
