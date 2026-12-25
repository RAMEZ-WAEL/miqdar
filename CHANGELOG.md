# Changelog

## 0.1.1

### Fixed

- One measurement dated before a variation took effect pushed all work on that variation out of the certificate, valid work included.
  If the variation had been certified before, it also stopped the next certificate of the whole contract, with a wrong reason. Now
  only the early part stays open, the client sees why, and an engineer hears at once that a date is too early.
- A certificate could be issued while the advance was still unpaid. When the client paid later, every further certificate was refused
  for ever. The first certificate now waits until the advance invoice is settled or reversed.
- After a partial release of retention, the payment window proposed the whole retained sum instead of the released part.
- A row without a task was refused in the bill of quantities, although the task is optional.
- The contract showed a step "Closed" that nothing could reach.

## 0.1.0

First version, never published: contract, measurements, evidence, client review, certificates, trace, native invoice with two due
dates, retention release, purchase exposure, Arabic and English.
