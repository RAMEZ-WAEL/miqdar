# Case study: where did the 90,000 go?

This is a portfolio project with invented data. No contractor uses it.

**Problem.** A site team reports 220,000 of work. The client pays 130,000 now. The explanation usually
lives in a spreadsheet, a chat and someone's memory. A month later the variation is approved, and nobody
can say whether last month's figure already included it.

![The trace of certificate C-002, from 220,000 requested to 130,000 due now](images/trace-en-desktop.png)

**Approach.** Keep each decision next to the work it concerns, freeze it, and let Odoo keep the money.
The site sends increments with a stable identity. The client decides on an exact revision. A certificate
becomes one native invoice with two due dates. A new period can resubmit deferred work, and it points back
to the decision that deferred it.

**What was tested**

| Claim | Where to check | State |
|---|---|---|
| The arithmetic matches an independent calculation | `make test-fast`, 400 random contracts and the published cases | PASS |
| The native invoice totals 140,000 with 130,000 and 10,000 due | `test_story.py`, `test_second_invoice_is_native` | PASS |
| Approving V02 leaves C-002 untouched | `test_third_adds_only_the_new_work` | PASS |
| Two simultaneous requests make one invoice | `tools/runtime/contention.py` | PASS |
| A stranger learns nothing | `test_portal.py`, `test_access.py` | PASS |
| A browser script opens the certificate and reads the explained amounts in under 90 seconds | `e2e/journeys.mjs` records the time | PASS |

**An attractive mistake.** Taking 10% of each invoice as retention looks right for C-001. In C-002 it would
retain 17,000, although only 10,000 is left under the cap. Taking the difference between two cumulative
targets avoids it, and the C-002 test catches it.

**What the first real runs changed.** The arithmetic was right from the start. The connection to Odoo was not.

| Seen on a running Odoo | Cause | Change |
|---|---|---|
| Approved work could not be invoiced while another variation was pending | The order was compared with all scope, not with approved scope | Compare approved lines only |
| 100.125 m² became 100.13 on the order | Product Unit keeps two decimals by default | Raise it to three on installation, refuse to invoice if it is lowered |
| Certification failed on a site without Arabic | Both documents were always rendered | Issue the languages that are installed |
| The advance appeared as income | No down payment account was set in the demonstration | A liability account, with a test |
| The error on the client page did not get the focus | The script waited for an event that had already passed | Use Odoo's own page interactions |
| Brackets and dates were reversed in the Arabic page | Mixed text without direction marks | Isolate each amount, date and formula |

Each one has a test or a browser check now.

**What a second review found.** Before publishing, the code was read again with one question: can a normal working day end in a
dead end? All tests were green, and there were still two.

| A normal day | What happened | Change |
|---|---|---|
| The site sends one measurement dated two days before a variation took effect | All work on that variation left the certificate. If it had been certified before, no further certificate was possible, and the message blamed a "pending" variation that was approved | Only the early part stays open. The client sees the reason and the limit, the engineer is stopped at entry |
| The client pays the advance after the first certificate | Every later certificate was refused, because the earlier recovery would have been different | The first certificate waits until the advance invoice is settled or reversed |

Both came from a rule that was correct on its own. Nobody had asked what a person can still do after it refuses. The new
tests ask exactly that: the next certificate has to be possible.
