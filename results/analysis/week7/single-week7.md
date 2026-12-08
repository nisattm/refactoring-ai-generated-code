# Single in module mode (Week 7): failure analysis

Written by hand from the records of `sm02`–`sm05` and the code at their tags. The run of the analysis is `sm02`; `sm03`–`sm05` give Single's range (ADR 006, addendum of 8 December).

## Result in short

- **No failed stopper attempt** in any of the four main runs: every run passed 29 of 29 modules on attempt 1. `scripts/module_failures.py` gives an empty table for each of them.
- **One regression in four runs:** `sm05` fails the held-out case **T-ILL-25-b** (module 18, Interlibrary loans, type Error) in the final comparison and in both repetitions (confirmed, D18). The other three runs have no regression.
- **Cause:** a name collision introduced by the refactoring. A shared helper was imported under a name that the module already used for another function, so one error path now raises a `TypeError` instead of returning `409 INVALID_COPY_STATUS`.
- **Why the stopper did not catch it:** the failing path is covered only by a held-out case; the feedback cases of the requirement (T-ILL-25-a, T-ILL-25-c) never reach it.

## The regression of `sm05` (T-ILL-25-b)

**The requirement (LIB-ILL-25, `dataset/lms/requirements.md`).** Shipping an outgoing interlibrary loan checks, in order: the request's status, the partner, overdue requests of the partner, that the copy is of the requested book (`422`), and that the copy is `available` (`409 INVALID_COPY_STATUS`). T-ILL-25-b (held-out) checks the last two: a copy of another book gives `422`, a copy on loan gives `409 INVALID_COPY_STATUS`.

**What the refactoring changed (`lms/ill/outgoing.py`, tag `exp/single/sm05/final`).** The module had a private helper `_invalid_status(outgoing)` for `INVALID_ILL_STATUS`. Single moved it into `lms/ill/rules.py` as `invalid_status(status)` and imported it:

```python
from lms.catalog.status import invalid_status, set_status      # (copy, action) -> INVALID_COPY_STATUS
...
from lms.ill.rules import OUTGOING_DAYS, invalid_status        # (status) -> INVALID_ILL_STATUS
```

The second import replaces the first name. Four calls (`ship`, `decline`, `returned`, `report_lost`) use the new one-argument helper correctly, but the copy check in `ship` still calls the catalog version with two arguments:

```python
if copy.status != "available":
    raise invalid_status(copy, "shipping to a partner")      # now ill.rules.invalid_status(status)
```

This raises `TypeError` (one parameter, two arguments), so the request ends in an exception instead of `409 INVALID_COPY_STATUS`. The `422` part of the case still passes; the test fails at the second step.

**Why only `sm05`.** The other runs avoided the collision: `sm02` imported its helper under another name (`from lms.ill.common import invalid_status as invalid_ill_status`); `sm03` and `sm04` kept only the catalog import in this file.

**Why the stopper did not catch it.** The stopper of module 18 runs the feedback tests of the module and of the modules that import it (ADR 006, K3 and M-a). The feedback cases of LIB-ILL-25 cover the normal shipment (T-ILL-25-a) and the overdue partner (T-ILL-25-c); no feedback case ships a copy that is not available. The analyzer did not flag the shadowed import either: the only smell it reports for this file in the final measurement is S03 (long parameter list). The held-out set is not part of the stopper by design (K3), so the regression appears only in the final comparison, which is what the held-out set is for.

**For the paper.** One confirmed regression in four Single runs, from a refactoring that moved a helper into a shared module. It is an example of a behaviour change that passes every stopper because the feedback tests do not cover the path; it supports keeping a held-out set.

## Failed attempts

| Run | Modules passed / skipped | Failed stopper attempts | Regressions (final, confirmed) |
| --- | --- | ---: | --- |
| sm02 | 29 / 0 | 0 | 0 |
| sm03 | 29 / 0 | 0 | 0 |
| sm04 | 29 / 0 | 0 | 0 |
| sm05 | 29 / 0 | 0 | 1 (T-ILL-25-b, held-out) |

Single's earlier failures are in the pilots and in `sm01` (network error after 5 hours, #193) and are recorded in the addendum of 4 December to ADR 006.
