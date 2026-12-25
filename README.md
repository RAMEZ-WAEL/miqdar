# Miqdar | مِقدار

Miqdar is an Odoo 20 Community add-on suite for contractors who bill measured work.
It answers one question: the site asked for AED 220,000 this month, so why is the current
installment 130,000?

Every difference opens the record that caused it: the pending variation, the area without an
inspection, the recovered advance, the retained sum. The invoice, its two due dates and the
receipts are ordinary Odoo documents.

> **Status of this version.** It was installed and tested locally on the official Odoo 20.0-20261215 image.
> [docs/verification.md](docs/verification.md) lists each check, its result and what is still open. No
> contractor uses it, and it was never tested in production.

All companies, people, projects and amounts are invented. The story excludes tax on purpose.

![The trace of certificate C-002, from 220,000 requested to 130,000 due now](docs/images/trace-en-desktop.png)

The same page in Arabic, and the client's review page, on a phone:

<img src="docs/images/trace-ar-phone.png" width="260" alt="The trace in Arabic on a phone"> <img src="docs/images/client-review-en-phone.png" width="260" alt="The client reviews each line on a phone">

## The story in numbers

| Certificate C-002, AED | |
|---|---:|
| The site requested | 220,000 |
| Variation V02, not approved yet | − 30,000 |
| 50 m² without an inspection | − 20,000 |
| **Certified** | **170,000** |
| Advance recovered | − 30,000 |
| **Invoice** | **140,000** |
| Retained, due later | − 10,000 |
| **Current installment** | **130,000** |

## Quick start

You need Linux, Python 3.12 or newer, Docker with Compose, about 4 GB of free memory and 12 GB of
free disk for Docker. The first run downloads the Odoo and PostgreSQL images.

```sh
make doctor        # looks at the machine, changes nothing
make demo          # builds, installs, creates the story, prints the address
make credentials   # shows the generated local logins
make stop          # stops it and keeps the data
```

The site listens on 127.0.0.1 only. Follow [docs/walkthrough.md](docs/walkthrough.md) next.

| Command | Purpose |
|---|---|
| `make sandbox` | A separate story that you may break. Run it again to reset it, `make sandbox-clean` deletes it. |
| `make test-fast` | Unit and static checks, no container |
| `make verify` | Install, upgrade, issued documents, uninstall, module tests, races and browser journeys on a disposable stack |
| `make package` | A reproducible archive built from an allowlist |
| `make rehearse` | Unpacks that archive elsewhere, installs it and checks it |

To install the add-ons in an Odoo 20 of your own, copy the folders under `addons/` to your add-ons
path and install `miqdar_portal` and `miqdar_cost`. Leave `miqdar_demo` out.

## What is inside

| Add-on | Owns |
|---|---|
| `miqdar_core` | Contract terms, scope, variations, measurements, evidence, certificates, the trace view, issued documents |
| `miqdar_billing` | The advance, the certificate invoice, reissue, retention release, opening balance check |
| `miqdar_portal` | Review by a named client representative |
| `miqdar_cost` | Internal purchase exposure of a project |
| `miqdar_demo` | The invented story and the integration tests |

Read more: [architecture](docs/architecture.md), [fit with standard Odoo](docs/odoo-fit.md),
[access matrix](docs/access-matrix.md), [data lineage](docs/data-lineage.md),
[migration](docs/migration.md), [recovery](docs/recovery.md), [case study](docs/case-study.md).

## Limits

- One company currency per contract, no tax, no foreign currency. Other setups are refused before any
  document exists.
- The commercial terms are examples. This is not legal, tax or accounting advice, and it has no
  e-invoicing.
- The site client queues measurements in a file. The browser interface does not work offline.
- The Arabic text has had no review by a second native speaker.

## How this was built

decisions, the measurements and the checks are written down in [docs](docs/), so you can judge the result yourself.

## Copyright

Copyright (c) 2026 Ramez Wael. All rights reserved. The code is published for viewing as a portfolio project. The tools it runs
with keep their own licenses and are not part of this repository, see [THIRD_PARTY.md](THIRD_PARTY.md).
