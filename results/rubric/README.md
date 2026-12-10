# Design and logic rubric: records

Records of the design and logic rubric ([`docs/metrics.md`](../../docs/metrics.md#design-and-logic-rubric)) for the starting code and the runs of the analysis (sm02, im01, mm03; ADR 006, addenda of 8 and 9 December 2026). The rubric was scored **only by an LLM judge** (Claude Opus 5.5 through `scripts/rubric.py judge`); there are no human scores. The analysis is in [`../analysis/week7/rubric/`](../analysis/week7/rubric/rubric-week7.md).

The files were kept outside the repository until scoring ended (blind scoring) and added on 11 December 2026.

| File | Content |
|---|---|
| `sample.csv` | The 87 sampled requirements, 3 per module (`rubric.py sample`, seed 20261204) |
| `sample-excluded.txt` | Requirements left out of the draw: LIB-API-04 (its tests execute no function of its own module; LIB-API-03 was drawn instead) |
| `human_sample.csv` | The 10 requirements of the former human sample (2 simple, 4 medium, 4 complex modules; `rubric.py human`); since 9 December the units the judge scored twice |
| `key.csv` | Code → requirement, module, version (baseline, sm02, im01, mm03) of the 348 units |
| `lines.csv` | Lines per unit (`--own-module` units; 101,473 lines in all) |
| `judge/` | First round: `scores.csv` (348 units), `judge.json` (model, effort, flags, prompt hash, Claude Code version, account label, every call with time, tokens and cost), `prompt-template.md`, `raw/<requirement>.json` (the Claude Code answers) |
| `judge-round2/` | Second round on the 40 units of `human_sample.csv`, in separate calls (the judge's self-consistency) |

No file contains a token; the account is recorded only by its label (`ilay-pro`). The 18 calls of `judge/judge.json` with `recovered_from_answer` were recorded from their saved answers after an interrupted run (their time is Claude Code's own `duration_ms`).

## Not in the repository: how to make it again

The code units and the package the judge saw are not kept (5.4 MB); they are made again from the tags, and the package is identical (same codes, same key; checked on 11 December 2026). `work/` below is a scratch folder in the repository root (mounted into the Docker image); delete it afterwards and do not commit it.

```bash
# 1. the code of each version (dataset/lms/generated/lms of its tag)
for pair in baseline=v0-ai-baseline sm02=exp/single/sm02/final im01=exp/iterative/im01/final mm03=exp/multiagent/mm03/final; do
  label=${pair%%=*}; tag=${pair#*=}; mkdir -p work/code/$label
  git archive "$tag" dataset/lms/generated/lms | tar -x -C work/code/$label --strip-components=3
done
# 2. the units of each version, inside the Docker image (pytest and coverage)
docker run --rm -v "$PWD:/repo" -w /repo refactoring-env bash -c 'for l in baseline sm02 im01 mm03; do
  python scripts/rubric.py units --sample results/rubric/sample.csv --code work/code/$l --label $l --own-module --out work/units; done'
# 3. the package (default seed) and its key; the key equals results/rubric/key.csv
python scripts/rubric.py package --sample results/rubric/sample.csv --units baseline=work/units/baseline \
  --units sm02=work/units/sm02 --units im01=work/units/im01 --units mm03=work/units/mm03 \
  --out work/llm-package --key work/key.csv
# 4. the package of the second round (same codes)
python scripts/rubric.py subset --package work/llm-package --sample results/rubric/human_sample.csv --out work/human-package
```

The judge was run with

```bash
python scripts/rubric.py judge --package work/llm-package --out results/rubric/judge --account ilay-pro
python scripts/rubric.py judge --package work/human-package --out results/rubric/judge-round2 --account ilay-pro
```

and the analysis with `python scripts/rubric.py analyze` (default paths).
