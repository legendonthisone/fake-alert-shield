# Fake Alert Shield fraud playbook: fake payment tricks at Nigerian shops

Purpose: the common ways scammers fake a payment to a small Nigerian business, the trail each trick leaves, and what the shop should do. Shield's agents search this document when they explain a match. All examples are synthetic.

## The core rule for every shop

Money is only real when it shows in the shop's own bank app or payment dashboard. An SMS, a screenshot, a receipt or a WhatsApp message is a claim, not money. Release goods only after the credit shows in your account.

## Trick 1: forged credit alert SMS

What happens: the buyer "pays" and the shop receives an SMS that looks like a bank credit alert. The SMS comes from a spoofed or look-alike sender, not the bank's real sender name.

Typical signs:
- No available balance line (real bank credit alerts usually include the new balance).
- The sender name is close to, but not the same as, the bank's usual SMS sender (for example "GTB-Alert" instead of "GTBank").
- The amount, time or reference format looks slightly off.

Trail Shield can remember: the payer account and payer name the alert claims (as hashes), the claimed bank, the amount.

Shop action: check the bank app. Do not release goods on the SMS alone.

## Trick 2: edited or reused transfer receipt screenshot

What happens: the buyer sends a screenshot of a "successful transfer" from a mobile banking or fintech app (for example OPay, Moniepoint, Kuda, PalmPay). The screenshot is edited, or the same screenshot is reused at many shops.

Typical signs:
- Signs of editing: mismatched fonts, misaligned digits, odd spacing around the amount.
- The same image turns up at several shops. A perceptual hash (phash) of the image stays almost identical after re-cropping or re-compressing, so Shield compares hashes by Hamming distance (a small number of differing bits means the same picture).

Trail Shield can remember: the screenshot's perceptual hash, the payer name on it (hashed), the claimed bank and amount.

Shop action: never treat a screenshot as payment. Check the bank app.

## Trick 3: "overpayment" refund trick

What happens: the buyer claims to have paid, often by WhatsApp message, then says they sent too much and asks the shop to send the difference back quickly. The original payment never arrives, so the shop loses the goods and the "refund".

Typical signs:
- Pressure language: "urgent", "my rider is waiting", "send it now".
- A request to transfer money back before the original credit is confirmed.
- The same phone number appears behind different names at different shops.

Trail Shield can remember: the payer phone number (hashed), the claimed bank, the refund request that follows the claim.

Shop action: never refund until the original credit shows in your account, and refund only to the account it came from.

## Trick 4: replayed real reference

What happens: the scammer copies the reference or session ID from one genuine payment and shows it at several shops. The alert or receipt looks clean, so rules that check the document alone often pass it.

Typical signs:
- The same reference appears at more than one shop.
- The reference's embedded date (where the bank format has one) does not match the alert date.

Trail Shield can remember: the claimed reference, the payer account and name (hashed).

Shop action: a reference is not proof of payment to you. Check the bank app.

## Why shared memory matters

A single shop sees each trick once and may lose goods before learning. Shield connects the shops: when one shop's owner confirms a payment was fake, the trail becomes a candidate pattern. After approval it is promoted to shared memory, and the next shop's checker is warned before it releases goods. Tricks 3 and 4 are the strongest case: the document often looks fine, and only the repeat across shops gives the scammer away.

## What a warning means, and what it does not

- A Shield warning makes a checker's verdict stricter (for example UNVERIFIED becomes SUSPICIOUS). It never marks a payment as confirmed.
- A warning is about a trail seen before, not proof about this customer. Genuine customers can share a bank and an amount with a scammer. The owner still checks the bank app.
