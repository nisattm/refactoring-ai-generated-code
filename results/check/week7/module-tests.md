# Module-to-test mapping check for the stopper (K9)

Week 7, decision K9 of 29 November: the behavior check is never skipped. After each module the stopper runs the
feedback tests of that module; a module without own feedback tests uses its characterization tests, and without those
the full feedback set. This note checks the automatic selection of `experiments/modules.py` (`stopper_tests`) and
adds a small mapping file for `--module-tests`.

## Result in short

- **Every one of the 29 modules has its own feedback tests.** No module falls back to characterization tests or to
  the full set; the API layer (module 14) gets the full set by design.
- The six characterization tables (`char_*`, PR #142) are attached to their modules by the automatic selection.
- **The stopper's tests reach at least 97.3% of what the full feedback set reaches in every module**, 100% in 18 of 29 (20 with the mapping file).
  Search (15 cases) and Reports (39 cases) looked thin by case count but reach 100%.
- Four modules are reached by test files that the automatic selection does not pick, because the call does not go
  through an import edge. `module-tests.json` adds them: Loans + `access`, Purchasing + `donations`,
  Members + `auth`, Study rooms + `suggestions`. With the file, every remaining gap is a path that only the web
  interface tests reach (lowest: Preservation 97.6%, Purchase suggestions 97.8%, Events 98.6%).
- What is still missing is reached **only by the web interface tests** (`ui_*`). They are not added: they drive a
  browser, are slow, and fail at random from time to time (seen in every full run so far), so a sound module could be
  skipped. The final full feedback and held-out runs (K3) still cover these paths.

## Method

1. One run of the full feedback set (905 cases, all passed) on `v0-ai-baseline` under coverage with branch data and
   one context per test (`dynamic_context = test_function`), in the Docker image, network off, 30 November.
2. For each module (files from `modules.csv`/`files.csv` of `results/baseline/final/v0-ai-baseline-ct`): the code
   paths (coverage arcs) of its files reached by the stopper's test files, divided by those reached by the full
   feedback set. 100% means the stopper sees every path of the module that any feedback test sees. Import-time code
   (no test context) counts for both.
3. The same with `module-tests.json` loaded through `modules.read_mapping` (the engine's own reader).

This is a relative measure: it says whether the stopper loses anything compared with the full feedback set, not how
much of a module the feedback tests reach at all (branch coverage of the whole suite: 90.22%, `v0-ai-baseline-ct`).
The coverage data itself is not committed (`results/baseline/**/raw/`).

## Per module

Stems = number of test files the stopper runs. Before = automatic selection, after = with `module-tests.json`.

| No | Module | Level | Selection | Stems | Before | After |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Core | simple | automatic | 36 | 100.0% | 100.0% |
| 2 | Identity and access | complex | automatic | 33 | 100.0% | 100.0% |
| 3 | Members | complex | mapping file | 27 | 99.7% | 100.0% |
| 4 | Catalog | complex | automatic | 24 | 100.0% | 100.0% |
| 5 | Loans and returns | complex | mapping file | 21 | 97.3% | 99.5% |
| 6 | Reservations | complex | automatic | 15 | 100.0% | 100.0% |
| 7 | Fines and payments | complex | automatic | 22 | 100.0% | 100.0% |
| 8 | Notifications | medium | automatic | 23 | 99.8% | 99.8% |
| 9 | Search | simple | automatic | 3 | 100.0% | 100.0% |
| 10 | Reports | medium | automatic | 6 | 100.0% | 100.0% |
| 11 | Branches and transfers | medium | automatic | 29 | 100.0% | 100.0% |
| 12 | Purchasing | medium | mapping file | 8 | 99.0% | 100.0% |
| 13 | Audit log, import, export | complex | automatic | 35 | 100.0% | 100.0% |
| 14 | API layer | medium | full set | all | 100.0% | 100.0% |
| 15 | Study rooms | complex | mapping file | 17 | 99.7% | 99.9% |
| 16 | Equipment loans | complex | automatic | 11 | 100.0% | 100.0% |
| 17 | Digital resources | complex | automatic | 6 | 100.0% | 100.0% |
| 18 | Interlibrary loans | complex | automatic | 9 | 100.0% | 100.0% |
| 19 | Staff and shifts | complex | automatic | 15 | 99.9% | 99.9% |
| 20 | Events | complex | automatic | 12 | 98.6% | 98.6% |
| 21 | Course reserves | complex | automatic | 11 | 100.0% | 100.0% |
| 22 | Donations | complex | automatic | 9 | 100.0% | 100.0% |
| 23 | Preservation | complex | automatic | 7 | 97.6% | 97.6% |
| 24 | Inventory counts | complex | automatic | 7 | 100.0% | 100.0% |
| 25 | Purchase suggestions | complex | automatic | 9 | 97.8% | 97.8% |
| 26 | Reading programs | complex | automatic | 10 | 100.0% | 100.0% |
| 27 | Announcements and messages | complex | automatic | 7 | 99.7% | 99.7% |
| 28 | Member cards and building access | complex | automatic | 8 | 100.0% | 100.0% |
| 29 | Printing and copying | complex | automatic | 6 | 99.7% | 99.7% |

## What still only the web interface tests reach

| Module | Arcs | Files | Test file |
| --- | --- | --- | --- |
| 23 Preservation | 26 | `preservation/jobs.py`, `preservation/reports.py` | `ui_community` |
| 25 Purchase suggestions | 26 | `suggestions/service.py` | `ui_community` |
| 20 Events | 20 | `events/registrations.py`, `events/events.py` | `ui_services` |
| 27 Announcements and messages | 4 | `messaging/reports.py`, `messaging/announcements.py` | `ui_community` |
| 29 Printing and copying | 3 | `printing/printers.py` | `ui_printing` |
| 5 Loans and returns | 2 | `loans/schemas.py` | `ui_core` |
| 15 Study rooms, 19 Staff and shifts | 2 each | `rooms/…`, `staff/shifts.py` | `ui_services` |
| 8 Notifications | 1 | `notifications/service.py` | `ui_core` |

Open question for the team: should the stopper of Preservation, Purchase suggestions and Events also run the one UI
test file that reaches them (about 25 browser tests each)? Recommendation: no, for the reasons above; decide before
the main runs so that all approaches use the same mapping.

## Use

```
--module-tests results/check/week7/module-tests.json
```

The run records `source: mapping` for these four modules (K9: which way was used is written to the record).

## Reproduce

Coverage with one context per test (Docker image, from the repository root; the data goes to a `raw/` folder that is
not committed):

```
docker run --rm --network none -v "$PWD:/work" -w /work/dataset/lms/tests -e PYTHONPATH=/work/dataset/lms/generated \
  -e PYTHONDONTWRITEBYTECODE=1 refactoring-env sh -c 'D=/work/results/baseline/trial/ct-map/raw; mkdir -p $D &&
  printf "[run]\nbranch = True\nsource = lms\ndynamic_context = test_function\n" > $D/covrc &&
  python -m coverage run --rcfile=$D/covrc --data-file=$D/feedback.data -m pytest feedback --rootdir .
  --import-mode=importlib -p no:cacheprovider -q'
```

Analysis: for every module, `modules.stopper_tests` gives the selected test files; the context of each arc in the
coverage database (`feedback.test_<stem>.<case>`) gives its test file. Arcs of the module's files reached by the
selected files are divided by arcs reached by any feedback test.
