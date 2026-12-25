# Recovery

| Situation | What to do |
|---|---|
| `make demo` stops during installation | Read `.local/demo/logs/`, fix the cause, run it again. The story is created in one transaction. |
| The add-ons changed since the last run | `python3 tools/miqdarctl.py demo --upgrade` |
| The story was changed and you want a new one | `make sandbox` |
| The port is taken | The tool picks the next free one and prints it |
| A draft invoice was altered | The certificate shows "Needs review" and the invoice cannot be posted. Cancel it and replace it. |
| A posted invoice is wrong | Reverse it in Odoo, then "Replace invoice" with a reason. The certificate and its PDF stay. |
| The certificate itself was wrong | It never changes. Agree the correction in a later variation or certificate. |
| "The advance invoice still has … open" | Register the receipt, or reverse the invoice if the client will not pay an advance. Then certify. |
| "The issued certificates no longer agree with the contract terms" | A receipt or a term changed after the first certificate. Correct the source, nothing was revalued. |
| "Set the decimal accuracy of Product Unit" | Someone lowered it. Set it back to 3 under Settings, Technical, Decimal Accuracy. |
| Styles are missing in a PDF | Odoo fetches them through `report.url`. Point it at an address the server itself can reach. The amounts do not depend on it. |
| A client representative leaves | Deactivate the assignment |

## Operations

- Back up the database and the filestore together. The issued PDFs are attachments.
- A database administrator can change any row. The digests make a change visible, they do not prevent it.
- The advance must be received, or its invoice reversed, before the first certificate. Certifying is refused until then,
  because every recovery is calculated from the money received at that moment.
- `make verify` and `make rehearse` delete only the volumes of their own Compose projects.
