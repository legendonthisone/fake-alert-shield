# Task: ContextCon Phase 4 run (Fake Alert Shield): pattern matcher and verdict agent

Written by the MHS Orchestrator, Thu 17 Dec 2026. Planned run: Fri 18 Dec 2026, 10 AM to 1 PM WAT, by the PowerShell Claude on Ayobami's laptop, inside this folder:
`C:\Users\User\Documents\Money Hunting\Contextcon`

Approved by Ayobami via Duet, 17 Dec 2026, 11:05 UTC ("Yes, write it").

Cost:
- Amazon Nova Lite on Bedrock: at most 25 calls, about USD 0.002. The code stops calling Bedrock once Shield's total Bedrock spend reaches USD 4.50 (the cap is USD 5).
- Meko Standard Tier: free.
- No other AWS service is used.

## Hard rules (stop and report if any step would break one)

1. Never open, print, cat, type or paste `.env`, and never echo any key, token or password. Scripts read `.env` themselves.
2. Never read `data/ground_truth.json`.
3. Touch only this folder. Don't change lgnd-api, lgnd-api-key-authorizer, the ghost-credit repo or any AWS resource. The only AWS call allowed is Bedrock `converse` on `amazon.nova-lite-v1:0` in us-east-1, plus the read-only identity check in Step 4.
4. Do not edit the code files. If a step fails, stop and report the exact output. The Orchestrator fixes the code.
5. Write each command first, then run it, one step at a time.
6. Nothing is deployed or sent. `data\local\shield.sqlite` stays gitignored and is never staged.
7. Don't print an em dash in any file or commit message.

## What Phase 4 adds (new files, already in the folder)

- `shield/matcher.py`: searches past checks for the same account, phone, reference or near-identical screenshot. Only payments a shop owner called fake count (Gate 1). A name alone is weak, and an identifier also seen in a genuine payment is "mixed" and ignored.
- `shield/verdict.py`: rules decide. A strong match turns UNVERIFIED into SUSPICIOUS. CONFIRMED is never changed, and the network never produces CONFIRMED.
- `shield/explain.py`: Nova Lite rewords the decided reasons in plain English. Its text is checked; if it fails, a fixed template is used. Spend is tracked in `day0_output\bedrock_spend.json`.
- `match_replay.py`: walks the 1,000 events in time order and decides each payment check using only the past. In a full run it also explains each changed verdict, writes one Meko conversation per changed check (the trace) with a knowledge-base passage, and saves all verdicts to the SQLite table `shield_verdicts`.
- `tests/test_phase4.py`: 18 offline tests.
- `requirements.txt`: adds `boto3[crt]`.
- `tasks/phase4.md`: this file.

## Steps

### Step 1: install the new library (about 1 min)

```powershell
python -m pip install -r requirements.txt
```

Expect it to finish without errors. `boto3` may already be installed.

### Step 2: offline tests (free, about 5 s)

```powershell
python -m pytest -q
```

Expect `59 passed` (41 from Phases 1 to 3 plus 18 new). If anything fails, stop and report.

### Step 3: dry run (free, no Meko, no Bedrock, about 2 s)

```powershell
python match_replay.py --dry-run
```

Expect:
- `"payment_claims": 302`
- `"changed_unverified_to_suspicious": 7`
- `"strong_evidence_checks": 14`
- `"confirmed_changed": 0`
- `"network_made_confirmed": 0`
- `"network_on"`: CONFIRMED 164, UNVERIFIED 97, SUSPICIOUS 37, NOT_FOUND 4

If any number differs, stop and report.

### Step 4: Ayobami signs in to AWS (his step, in his browser)

Ayobami runs this himself in a PowerShell window in this folder:

```powershell
aws login
```

His browser opens. He signs in as LegendAdmin and approves, then comes back and says "done". Claude never types or sees the password.

Then run this read-only check. It prints only the account number, nothing secret:

```powershell
python -c "import boto3; print(boto3.client('sts').get_caller_identity()['Account'])"
```

Expect `339494983682`. If it prints a different number or an error about expired or missing credentials, stop and ask Ayobami to run `aws login` again.

### Step 5: full run (about 1 to 2 min, at most 25 Nova Lite calls and about 21 Meko calls)

```powershell
python match_replay.py
```

Expect at the end:
- the same counts as Step 3;
- `"explain": {"bedrock_calls": 7, "traced": 7, ...}`
- `"model_fallbacks"`: a small number. 0 to 7 is fine; fallbacks are the safety net.
- `"bedrock_total_spend_usd"` well under 0.01
- `"verdict_rows_saved": 302`
- a `"meko"` block with 0 errors
- 5 example explanations, each ending "Confirm the money in your bank app before releasing goods."

If Bedrock says AccessDenied or the model is not enabled, stop and report. Don't change any AWS setting. If Meko errors on some checks, run once more; the cost is tiny.

### Step 6: check nothing secret is staged

```powershell
git status
git add shield/matcher.py shield/verdict.py shield/explain.py match_replay.py tests/test_phase4.py requirements.txt tasks/phase4.md
git status
```

Expect only those 7 files under "Changes to be committed". If `.env`, any `.pem`, `.sqlite`, `data/local`, `day0_output` or `data/ground_truth.json` appears as staged, STOP, run `git restore --staged <that file>` and report.

### Step 7: commit and push

```powershell
git commit -m "Phase 4: pattern matcher, verdict agent and Nova Lite explanations"
git push
git log --oneline -1
git status -sb
```

Expect `## main...origin/main` with no "ahead". Report the new commit hash.

## Report back to Duet (paste in full)

1. Step 2: the pytest summary line.
2. Step 3: the JSON block.
3. Step 4: the account number line only.
4. Step 5: the full JSON block, and the total time.
5. Steps 6 and 7: the staged file list, the commit hash and the `git status -sb` line.
6. Anything that went wrong, word for word.

## Note for the README (Phase 8)

Shield's tables (events, checks, verdicts) are in a local SQLite file. Meko holds the memories, the decision traces and the knowledge base. Don't claim Shield runs on Meko Postgres: Meko removed its AMP Postgres tools before Phase 3.
