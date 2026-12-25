# Migration

## Priced scope

`addons/miqdar_demo/data/boq_creek_house.csv` is a valid example.

| Column | Rule |
|---|---|
| `key` | Capital letters, digits, `-` or `_`. Unique and stable. |
| `description`, `description_ar` | The Arabic text is optional |
| `unit` | A measured unit of the company |
| `quantity` | Up to 3 decimals, whole numbers for countable items |
| `unit_price` | Up to the decimals of the currency |
| `task` | Name of a task in the project, optional |

Preview lists new, changed, equal and wrong rows, and changes nothing. Apply takes all rows or none. It
refuses a file whose preview is out of date. `boq_conflicts.csv` shows the errors.

## Opening balances

Migrate the open invoices with Odoo's own import and give each one an external ID. Then compare the
legacy figures with a file like `opening_good.csv`. The check lists every difference and never posts an
entry. Only a file without differences can be confirmed, once.

`opening_bad.csv` contains one wrong assumption: 50,000 recovered in place of 60,000. The comparison
should report three figures: recovered, invoice total and current installment.
