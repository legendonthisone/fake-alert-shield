# Fake Alert Shield risk rules: what a network match may change, approval gates, retiring patterns

Purpose: the rules Shield's agents follow when they turn a match into a warning, when a trail may enter shared memory, and when a pattern is retired. The verdict agent and the curator agent search this document to explain their decisions.

## Rule 1: rules decide, the network only makes a verdict stricter

- The checker's own rules decide the verdict. Shield adds evidence.
- A match can turn UNVERIFIED into SUSPICIOUS. It can never produce CONFIRMED, and it never changes a CONFIRMED verdict (only the payment provider confirms money).
- Every warning ends with the same advice: confirm the money in your bank app before releasing goods.

## Rule 2: what counts as a match

- Exact match on a hashed identifier: payer account, payer phone or payer name, or the claimed reference.
- Screenshot match: perceptual hashes within a small Hamming distance (a few bits) count as the same image.
- A bank and an amount alone are never a match. Many genuine customers share a bank and a common amount.
- A name hash alone is weak evidence (names repeat). A match on account, phone, reference or screenshot is strong evidence.

## Rule 3: what is saved, and where

- Every raw event goes to the Postgres event table in the signals datapack.
- Only risky signals become memories (red flags, an owner answer of fake, a refund request after an unconfirmed claim).
- Only approved patterns are promoted to shared memory in the patterns datapack. Raw signals and confirmed patterns are kept apart.

## Rule 4: two approval gates before anything is shared

- Gate 1: the shop owner says the payment was fake (owner_outcome "fake", sent as a repeat report for the same check).
- Gate 2: the curator agent drafts a pattern from the trail, and a human network admin approves it. Only then is it promoted with memory_promote.
- One fake report from one shop never enters shared memory by itself. This protects against a mistaken or spiteful report branding an innocent customer.

## Rule 5: a pattern needs more than one sighting

- A draft pattern needs the same trail at two or more shops, or at one shop with an owner answer of fake plus at least one strong identifier.
- One-off fakes at a single shop stay in that shop's signals. They are not promoted.

## Rule 6: clearing and retiring patterns

- When an owner answers "real" for a check that matched a pattern, the curator lowers that pattern's confidence and flags it for review.
- A pattern that leads to two confirmed genuine payments is retired. The trace is kept, the warning stops.
- Patterns with no new sighting for 30 days are marked stale and weigh less.
- The admin can retire any pattern at once, for example when a customer shows they were wrongly flagged.

## Rule 7: privacy

- Shield receives only hashes of names, phones and account numbers. Screenshots stay with the shop; Shield keeps only the perceptual hash.
- No shop's identity is shared with another shop. Each shop has an opaque merchant reference and a broad category.

## Rule 8: every decision has a trace

- Each check is one Meko conversation. Each agent step adds a message with its reasoning: the signals received, what was searched and in which datapack, the rule applied, the result, and who approved the pattern involved and when.
