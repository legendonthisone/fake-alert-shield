# Nigerian payment alert formats and bank SMS sender IDs (Shield reference)

Purpose: what genuine Nigerian credit alerts and transfer receipts usually look like, so Shield's agents can explain why a claim looks off. These are typical patterns observed in late 2026, not guarantees. Banks change formats, and the shop's bank app is always the final check.

## SMS credit alerts

A genuine bank credit alert SMS usually has:
- The bank's own SMS sender name.
- The word credit or CR, the amount with the currency (NGN or N), the account (usually masked, for example 012****789), a description or narration, the date and time.
- An available balance line (Avail Bal or Bal). A missing balance line is a common sign of a forged alert.

Usual SMS sender names by bank (as shown on the phone):

| Bank or fintech | Usual sender name |
|---|---|
| GTBank | GTBank |
| Access Bank | AccessBank |
| Zenith Bank | ZENITHBANK |
| First Bank | FirstBank |
| UBA | UBA |
| Wema Bank | WEMA |
| OPay | OPay |
| Moniepoint | Moniepoint |
| Kuda | Kuda |
| PalmPay | PalmPay |

A sender that is close but different (an extra word, a dash, a phone number instead of a name) is a red flag: SENDER_ID_MISMATCH.

## Transfer receipts (screenshots)

A transfer receipt from a mobile app usually shows: status, amount, sender name, beneficiary name, beneficiary bank and account (often masked), date and time, and a reference or session ID.

- "Transfer Request Successful" or similar wording means a transfer was requested, not that money arrived. Red flag: TRANSFER_REQUEST_WORDING.
- The beneficiary should be the shop's own account. If it is someone else: BENEFICIARY_NOT_MERCHANT.
- Signs of editing: SCREENSHOT_EDIT_SIGNS.

## Session IDs and references

- Many NIP interbank transfers carry a 30-digit session ID: a 6-digit institution code, then the date and time as yyMMddHHmmss, then 12 more digits.
- Examples of institution codes seen on genuine receipts: 000014 Access, 000004 UBA, 000015 Zenith, 090267 Kuda, 100004 OPay.
- The embedded date and time normally match the printed receipt time within a few seconds. Some apps embed UTC, so the embedded time can be exactly 1 hour behind Lagos time. Both are normal.
- An embedded date that is impossible, or far from the printed time (beyond the 1-hour offset), is a red flag: SESSION_ID_DATE_MISMATCH.
- Other formats exist and are not suspicious on their own: pipe-separated references (for example CR|XXX|YYY|ddMMyyHHmmss|digits), shorter IDs that start with letters, or no session ID at all.
- Paystack transaction references look like T followed by 12 to 18 digits. Only those can be checked against Paystack.

## Red flag codes used by checkers

| Code | Meaning |
|---|---|
| BALANCE_LINE_MISSING | The alert has no balance line |
| SENDER_ID_MISMATCH | The sender is not the bank's usual SMS sender |
| SCREENSHOT_EDIT_SIGNS | The screenshot shows signs of editing |
| TRANSFER_REQUEST_WORDING | The text says a transfer was requested, not received |
| BENEFICIARY_NOT_MERCHANT | The receipt's beneficiary is not the shop |
| SESSION_ID_DATE_MISMATCH | The session ID date does not match the receipt date |
| AMOUNT_FORMAT_ODD | The amount is written in an unusual way |
| DATE_ODD | The date looks wrong |
| PRESSURE_LANGUAGE | The message pushes the shop to hurry |
| CONTAINS_LINK | The message contains a link (possible phishing) |

## Money and identifiers in Shield

- Amounts are integers in kobo (NGN 45,000 = 4500000).
- Payer name, phone and account number reach Shield only as HMAC-SHA256 hashes, after normalising: name uppercase with single spaces and no punctuation; phone in +234 format; account number as 10 digits.
