# Miqdar | مِقدار

[![checks](https://github.com/RAMEZ-WAEL/miqdar/actions/workflows/ci.yml/badge.svg)](https://github.com/RAMEZ-WAEL/miqdar/actions/workflows/ci.yml)

Miqdar is an Odoo 20 Community add-on suite for contractors who bill measured work.
It answers one question: the site asked for AED 220,000 this month, so why is the current
installment 130,000?

Every difference opens the record that caused it: the pending variation, the area without an
inspection, the recovered advance, the retained sum. The invoice, its two due dates and the
receipts are ordinary Odoo documents.

![A certificate is opened, and each step from 220,000 requested to 130,000 due now is explained and opened down to the native invoice](docs/images/walkthrough.gif)

> **Status of this version.** A portfolio project. It is installed and tested on the official Odoo 20 image, on every push.
> [docs/verification.md](docs/verification.md) lists each check, its result and what is still open. No
> contractor uses it, and it was never tested in production.

All companies, people, projects and amounts are invented. The story excludes tax on purpose.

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

## Arabic and English, desktop and phone

The trace in Arabic, and the client's review page, on a phone:

<img src="docs/images/trace-ar-phone.png" width="260" alt="The trace in Arabic on a phone"> <img src="docs/images/client-review-en-phone.png" width="260" alt="The client reviews each line on a phone">

The issued certificate is one stored PDF for each language. A reprint returns the same bytes:

| English | Arabic |
|---|---|
| ![Issued certificate in English](docs/images/issued-pdf-en.png) | ![Issued certificate in Arabic](docs/images/issued-pdf-ar.png) |

The invoice is an ordinary Odoo invoice, with the recovered advance as a line of its own and two due dates:

![Native Odoo invoice over 140,000 with the advance recovered](docs/images/invoice-en-desktop.png)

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

The add-ons need nothing but Odoo 20 Community. `miqdar_portal` and `miqdar_cost` bring the other two along, and `miqdar_demo`
holds only the story and its tests.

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
[migration](docs/migration.md), [recovery](docs/recovery.md), [case study](docs/case-study.md), [changelog](CHANGELOG.md).

## Limits

- One company currency per contract, no tax, no foreign currency. Other setups are refused before any
  document exists.
- The advance has to be received, or its invoice reversed, before the first certificate.
- The commercial terms are examples. This is not legal, tax or accounting advice, and it has no
  e-invoicing.
- The site client queues measurements in a file. The browser interface does not work offline.
- The Arabic text has had no review by a second native speaker.

## How this was built

decisions, the measurements and the checks are written down in [docs](docs/), so you can judge the result yourself.

## Copyright

Copyright (c) 2026 Ramez Wael. All rights reserved. The code is published for viewing as a portfolio project. The tools it runs
with keep their own licenses and are not part of this repository, see [THIRD_PARTY.md](THIRD_PARTY.md).
