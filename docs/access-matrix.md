# Access matrix

R read, C create, W change, – no access. Workflow fields never accept a direct write, whatever the role.
`tests/test_access.py` and `tests/test_portal.py` in `miqdar_demo` test these rules with real users of each role.

| Record | Engineer | QS | Controller | Accountant | Manager | Cost viewer | Employee | Client, portal |
|---|---|---|---|---|---|---|---|---|
| Contract | R assigned | R | R C W | R | R | R | – | page only |
| Scope and prices | R assigned | R, C W in draft variations | R | R | R | R | – | page only |
| Variation | R assigned | R C W draft | R, decides | R | R | R | – | page only |
| Measurement | C W own draft | R | R | R | R | R | – | – |
| Evidence | C own draft | R, validates | R | R | R | R | – | client-visible, validated files |
| Certificate | R assigned | R, prepares | R, certifies | R | R | R | – | page, decides |
| Settlement figures of a certificate | – | R | R | R, creates the invoice | R | R | – | number and balance |
| The Odoo invoice itself | – | – | R, from Sales | R W | – | R, from Accounting | – | own invoices in Odoo's portal |
| Retention release | – | R | R, releases | R | R | R | – | – |
| Estimated cost, purchase exposure | – | – | – | – | – | R | – | – |

All rows are limited to the allowed companies by a restriction that no group can widen. The trace shows a link only
if the user may open the record behind it. Give the manager a read-only accounting role to open invoices as well.

## Separation of duties

The check uses the person, so overlapping roles do not help.

| Step | Not allowed for |
|---|---|
| Validate evidence | The engineer who measured it |
| Submit a certificate | Anyone who measured work in it |
| Decide as client | Anyone but a named, active representative of the customer |
| Certify | Anyone who measured, submitted or reviewed |
| Approve a variation | Whoever priced or submitted it |
| Create the invoice | Whoever reviewed or certified |

## The portal

Portal users have no access row on any Miqdar model. Each request finds the certificate through the live
assignment, then passes plain values to the page. An unknown certificate and a forbidden one both
answer 404. Revoking the assignment works on the next request.
