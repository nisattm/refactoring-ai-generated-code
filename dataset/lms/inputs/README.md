# Inputs of the resource workloads W1–W3

`generate_inputs.py` writes the input data of the resource measurement ([`docs/metrics.md`](../../../docs/metrics.md), "Workloads"; [`scripts/resources/`](../../../scripts/resources/)) in three sizes:

| File | Books | Copies | Members | Loans | Size |
| --- | ---: | ---: | ---: | ---: | ---: |
| `books-100.json` | 100 | 199 | 20 | 131 | 84 KB |
| `books-10000.json` | 10,000 | 19,974 | 2,000 | 13,420 | 8.7 MB |
| `books-100000.json` | 100,000 | 199,917 | 20,000 | 135,276 | 88 MB |

The files are in the import format of the requirements (section 22.1) and are loaded with `lms.import_dataset`. They are **not in git** (`.gitignore`; the largest is 88 MB). The generator, its seed and `checksums.sha256` are: everyone builds byte-identical files.

## Build and check

Inside the Docker image (the same Python version on every machine):

```
docker run --rm --network none -v "$PWD:/work" -w /work refactoring-env \
  python dataset/lms/inputs/generate_inputs.py --check
```

The command writes the three files into this folder, prints their SHA-256 and compares them with `checksums.sha256` (`checksums OK`, otherwise exit code 1). `--sizes 100` builds one size only. `--write-checksums` replaces `checksums.sha256`; use it only when the generator is changed on purpose, and in the same PR.

## Same bytes on every machine

- Seed `20261102`; each size has its own `random.Random(seed * 1000003 + books)`. Nothing iterates over a set or uses `hash()`, the clock or uuid.
- JSON: `json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))`, UTF-8, one `\n` at the end, written as bytes (no `\r\n` on Windows).
- `scripts/tests/test_inputs.py` builds the 100-book file twice in fresh processes with different hash seeds and compares both with `checksums.sha256`.

## Proportions

| What | Proportion |
| --- | --- |
| Branches | 3 (`MERKEZ`, `KAMPUS`, `TIP`) |
| Authors | books × 0.25 (at least 10); 1–3 authors per book (80 / 15 / 5 %) |
| Publishers | books ÷ 50 (at least 5) |
| Books | Titles of 2–5 words, often with "the", "data" and "history" (W1 searches for them); language `en` 50 %, `tr` 35 %, `de` 8 %, `fr` 7 %; publication year 1900–2026, most around 2015 |
| Copies | 1, 2 or 3 per book (30 / 40 / 30 %, 2 on average), at a random branch; 1 % `damaged`, 1 % `withdrawn`, the rest `available` (or `on_loan`, below) |
| Members | books × 0.2 (at least 20); `student` 60 %, `academic` 15 %, `staff` 10 %, `guest` 15 %; 10 % `passive` |
| Closed loans | 0, 1 or 2 per copy (50 / 33 / 17 %), between 2025-11-03 and 2026-11-01, never overlapping on one copy; 15 % returned late (1–30 days after the due date) |
| Open loans | 2 % of the copies, lent between 2026-10-05 and 2026-10-30, **only to passive members**, within the loan limit of the type |

Due dates follow LIB-LOAN-03 (loan period of the type, then the next working day, holidays of LIB-COM-06). The borrower of a loan was already a member on the loan date.

## Why the data looks like this

- **Start day 2026-11-02.** The workloads run with the clock at 2026-11-02 09:00 (`workloads.py`, `START`); the data is "as of" that day.
- **W3** (1,000 borrow–return cycles) lends to the active members in turn, with the available copies. Every active membership is valid until at least 2026-12-18, so it is still valid after W3 moves the clock 40 days ahead for a late return (members renewed every year, LIB-MEM-09; guests registered after 2026-09-20).
- **Open loans only for passive members.** An active member with an overdue loan cannot borrow (LIB-LOAN-05, `MEMBER_HAS_OVERDUE`), so W3 would stop. The import allows open loans of passive members (LIB-IO-06).
- **W2** (monthly summary for 12 months, most-borrowed report) needs closed loans in each of the 12 months before the start day.
- The import creates no fees (LIB-IO-06), so every member starts with a debt of 0.
