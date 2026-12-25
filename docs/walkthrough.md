# Walkthrough

Start with `make demo` and `make credentials`. The logins look like `dubai.manager`.
`make verify` reads the same amounts from the native records.

## 90 seconds

1. Log in as `dubai.manager`. Open Miqdar, Certificates, then C-002 of the completed example.
2. Press **Trace the figures**. The title asks where the 90,000 went.
3. Open "Pending variation": 30 screens at 1,000. V02 was not approved in October.
4. Open "Deferred": 50 m² at 400. Read the client's reason and open the measurement.
5. Open "Advance recovered": 90,000 to date less 60,000 before.
6. Open "Retained": 40,000 to date, which is the cap, less 30,000 before.
7. The last step says 130,000. Settlement below it shows 50,000 still open after a receipt of 80,000.

## Ten minutes

| Minute | Login | Do this | Expect |
|---|---|---|---|
| 0–2 | `dubai.manager` | The 90-second script | 220,000 becomes 130,000 |
| 2–4 | `dubai.client` | Open `/my/certificates` and the waiting C-002. Accept without a reason. | An error on F01. The note is still there. |
| 4–5 | `dubai.client` | Choose "Inspection evidence missing", explain, accept | Certified 170,000 |
| 5–6 | `dubai.controller` | Open the task, certify | Two PDFs, English and Arabic |
| 6–8 | `dubai.accountant` | Create the invoice, post it, receive 80,000 on the current installment | 140,000 in two due dates, 50,000 still current. Odoo mentions a possible duplicate, because the completed example has the same amount. |
| 8–9 | `dubai.manager` | Completed example, C-003, then back to C-002 | 50,000 new. C-002 is unchanged. |
| 9–10 | `dubai.cost` | Purchase exposure of the completed example | 20,000 = 8,000 billed + 12,000 committed |

Then log in as `dubai.stranger` and open the client's address. The answer is 404.

## Site device

The SAR contract has an open period. Log in as `riyadh.engineer`, open the contract and read its number in
the address. Then create a personal API key (Preferences, Account Security).

```sh
export MIQDAR_API_KEY=…
python3 clients/site_client.py add --contract 3 --scope F01 --quantity 5 --location "Level 1" --date 2026-09-01
python3 clients/site_client.py send --url http://127.0.0.1:48069 --database miqdar_demo
```

The client sends the batch twice. The first answer is `created`, the second is `existing`. A date after the
contract's demonstration date, 1 September 2026, is rejected with a message.
