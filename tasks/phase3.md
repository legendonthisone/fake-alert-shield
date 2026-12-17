# Task: ContextCon Phase 3 run (Fake Alert Shield)

Written by the MHS Orchestrator, Thu 17 Dec 2026. Run by the PowerShell Claude on Ayobami's laptop, inside this folder:
`C:\Users\User\Documents\Money Hunting\Contextcon`

Approved by Ayobami: 14 Dec 2026 (scope), reconfirmed 17 Dec 2026, 10:44 AM WAT via Duet. Cost: USD 0 (Meko Standard Tier plus a local SQLite file; no Bedrock, no AWS).

## Hard rules (stop and report if any step would break one)

1. Never open, print, cat, type or paste `.env`, and never echo any key or password. Scripts read `.env` themselves.
2. Touch only this folder. No changes to lgnd-api, lgnd-api-key-authorizer, the ghost-credit repo or anything on AWS.
3. Do not edit the code files. If a step fails, stop and report the exact output. The Orchestrator fixes the code.
4. Run the steps in order and write each command first, then run it. Never run two steps at once.
5. Nothing is deployed or sent. The only network calls allowed are the ones these scripts make (mcp.mekodata.ai) and the final `git push`.
6. Never read `data/ground_truth.json`.
7. Don't print an em dash in any file or commit message.

## What Phase 3 adds (new files, already in the folder)

- `shield/contract.py`: checks every event against pattern network contract v1.0
- `shield/store.py`: the two tables (`shield_events`, `shield_checks`) with lookup indexes, in a local SQLite file (a Postgres version is kept for later)
- `shield/intake.py`: the intake agent. It stores every event, updates one row per check, and writes a Meko memory (signals datapack) only for risky events, with one conversation per check
- `replay.py`: replays the 1,000 synthetic events through intake
- `meko_tools.py`: lists Meko's current tools (read only)
- `tests/test_intake.py`: 22 offline tests
- `tasks/phase3.md`: this file

## Steps

### Step 1: offline tests (free, about 5 s)

```powershell
python -m pytest -q
```

Expect: `41 passed` (19 old plus 22 new). If anything fails, stop and report the full output.

### Step 2: dry run (free, no database, no Meko, about 2 s)

```powershell
python replay.py --dry-run
```

Expect, near the end:
- `"stored": 1000`
- `"risky": 72`
- `"risk_reasons": {"red_flags": 38, "owner_says_fake": 24, "refund_after_unconfirmed_claim": 10}`
- `"checks": 302`
- `"risky_checks": 49`
- `"repeat_reports": 102`
- `"rejected": []`

If any number differs, stop and report.

### Step 3: remove the two dead scripts

Meko removed its AMP Postgres tools (checked 17 Dec with meko_tools.py), so the old database and its allow-list are no longer used. The tables now live in a local SQLite file, `data\local\shield.sqlite`, which is gitignored. Delete the two scripts that only served the old database (both were written today and were never committed):

```powershell
Remove-Item ip_check.py, fix_allowlist.py
```

### Step 4: full replay (about 5 to 8 minutes, about 193 Meko calls)

```powershell
python replay.py
```

What it does:
- creates the tables in `data\local\shield.sqlite` if they are missing;
- stores all 1,000 events;
- writes 72 memories in 49 conversations in the signals datapack.

It is safe to rerun, because stored events are skipped and no memory is written twice.

Expect at the end:
- `"stored": 1000`
- `"memories": 72`
- `"meko_calls": 193`
- `"database_counts": {"events": 1000, "checks": 302, "risky_checks": 49}` (from the SQLite file)
- a `"meko"` block with the call count and timings
- the line `Saved to day0_output\phase3_replay.json`

If it stops early (for example "3 Meko failures in a row" or "Langfuse is unavailable"):
- wait 2 minutes;
- run `python replay.py` once more;
- if it fails again, stop and report.

### Step 5: check nothing secret is staged

```powershell
git status
git add shield/contract.py shield/store.py shield/intake.py replay.py meko_tools.py tests/test_intake.py tasks/phase3.md
git status
```

Expect only those 7 files under "Changes to be committed". If `.env`, any `.pem`, `day0_output`, `data/local` or any `.sqlite` file appears as staged, STOP and run `git restore --staged <that file>`, then report.

### Step 6: commit and push

```powershell
git commit -m "Phase 3: intake agent, event and check tables, 1,000-event replay"
git push
git log --oneline -1
git status -sb
```

Expect `## main...origin/main` with no "ahead". Report the new commit hash.

## Report back to Duet (paste in full)

1. Step 1: the pytest summary line.
2. Step 2: the JSON block.
3. Step 3: confirm the two files were removed.
4. Step 4: the full JSON block printed at the end, and the total time.
5. Steps 5 and 6: the staged file list, the commit hash and the `git status -sb` line.
6. Anything that went wrong, word for word.
