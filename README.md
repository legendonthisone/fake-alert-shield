# Fake Alert Shield

Shared scam memory for Nigerian payment checkers, built on Meko (ContextCon, Theme 3 "Remember the Attacker").

When one shop is hit with a fake bank alert, Shield remembers the attacker's trail (hashed account, phone, name, reused screenshot or reference) so the next shop's checker is warned before it releases goods. Checkers plug in through the pattern network contract v1.0 (`POST /v1/patterns/lookup` and `POST /v1/patterns/report`). Ghost Credit is one such checker; it is a separate project and none of its code is in this repo.

Status: in development for ContextCon (December 2026). All data in this repo is synthetic.

## Synthetic event stream (Phase 1)

`generator/generate_events.py` makes a fixed, repeatable stream of 1,000 events with no real people or shops in it:

- 10 made-up shops (spa, printing, boutique, phone shop, food vendor, pharmacy, salon, electronics, bakery, laundry), 1 to 14 Dec 2026, Lagos time.
- Event types: `payment_claim`, `owner_outcome_update`, `bank_credit_posted`, `goods_released`, `refund_request`, `new_customer_contact`.
- 4 planted scam campaigns, each hitting 3 to 5 shops with the same trail:
  - forged GTBank SMS (same account and name),
  - one edited OPay screenshot reused (near-identical perceptual hash),
  - Access Bank "overpayment" trick (same phone, different names, then a refund request),
  - one Zenith Bank reference replayed (looks clean to the rules).
- 20 genuine look-alike customers (same bank and amount as a scam hit), 8 one-off fakes that are not a pattern, and 3 honest customers who buy at several shops, so false positives can be measured.
- Every check carries the contract v1.0 `signals` and `verdict` objects as a checker would send them with the network off. `reported` says whether the checker would call `report` (every verdict except CONFIRMED). Payer details are HMAC-SHA256 hashes only (normalised first; demo key, synthetic data only). Money is in kobo.

Outputs:

| File | Read by |
|---|---|
| `data/events.jsonl` | Shield agents (the stream) |
| `data/ground_truth.json` | Tests and the eval harness only, never the agents |

Run:

```
python -m generator.generate_events
python -m pytest -q
```

The same seed always gives the same files.

## Licence

MIT
