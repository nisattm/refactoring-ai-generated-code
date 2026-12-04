# mm01: Multi-Agent module run, stopped by hand (no result)

Written by hand. The other files in this folder are the engine's records and are not edited.

## State

- Start: `v0-ai-baseline`, account `nisa-max`, started 2026-12-03 22:58 (+03:00).
- Stopped by hand on 2026-12-04, during call 34 (module 28, attempt 3).
- `run.json` still says `"status": "running"` and has no `finished_at`: the engine was stopped from outside and could not write the end of the run.
- There is no final measurement and no row in `runs.csv`. `mm01` is not a result of the Multi-Agent approach and is not compared with the other approaches.

## What was reached

| | Count |
|---|---|
| Modules reached (of 29) | 14 |
| Modules passed | 6 |
| Modules skipped after 3 attempts | 7 |
| Module unfinished (28) | 1 |
| Measured attempts | 31 |
| Failed attempts, all "API changed" | 25 |
| of these: real API change | 19 |
| of these: schema names only | 3 |
| of these: descriptions only | 3 |

## Why it was stopped

The failed attempts all changed the OpenAPI schema, and the module-mode prompts did not say what the schema includes. The change to the prompts is described in the addendum of 2026-12-04 to `docs/decisions/005-week6-multiagent.md` (branch `fix/multiagent-module-openapi-rule`).

## Interruption during the run

The engine's last record before the gap is at 04:50:25 on 2026-12-04; it was resumed by hand at 11:47:57. Call 23 was not measured and was discarded. The Claude desktop app on the same computer updated itself at 04:50:57 (Windows deployment log), and the engine had been started from a session of that app; from this timing, the update is the likely cause.

## Cost

`metrics/cost-log.csv` has 33 rows with `run_id` `mm01` (calls 1 to 33), together 46.34 USD at list price (column `usd`). Call 34 was interrupted and has no row; its usage is not included.

## Not in the repository

The raw logs (`stream.jsonl`, `stderr.txt`) and the unit-level detail files are not committed (ADR 003). The code of the attempts is kept as the tags `exp/multiagent/mm01/*`.
