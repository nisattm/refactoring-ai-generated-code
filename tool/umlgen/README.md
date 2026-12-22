# UML'den kod: the engine (#295)

Python code from a UML class diagram, for the screen "UML'den kod" (`tool/ui/uml.js`, #299) and the service's `POST /api/uml-jobs` (docs/tool-api.md 2.3, Işıl #291).

```
python tool/umlgen/generate.py tool/umlgen/samples/library.mmd --out .work/uml/library --filename library.py
```

Options: `--model sonnet|haiku|opus` (default `sonnet`), `--filename` (the module to write, default `generated.py`), `--env-file` (default `.env`), `--image` (default `refactoring-env`), `--effort`, `--job-id`. Needs Docker and the image `refactoring-env`, like the refactoring engine; on Windows nothing more (no test generation here).

## What it does

1. Reads the diagram: a Mermaid `classDiagram` or a PlantUML class diagram (`@startuml … @enduml`), classes only (`diagram.py`, the same rules as the screen's parser).
2. Claude Code writes one module from it (`prompts/generate.md`), in a container, through the refactoring engine's call (`engine.Job.call`: model and tool check, usage limit, network retries, cancel).
3. The engine checks the file without Claude:
   - it is there and parses (`ast`);
   - it imports, in a container without network;
   - it matches the diagram (`conformance.py`): classes, fields, methods, inheritance and relations, by name, the same count as the screen.
4. If something is missing, the same session is told what (`prompts/retry.md`: the missing items, public items that are not in the diagram, a parse or import error); at most 3 attempts. A failed call starts the next attempt in a new session.
5. The result is the best attempt that parses and imports (highest conformance, the earlier on a tie), also when it does not match fully: the screen lists what is missing.

The model is never shown anything but the diagram and the check's findings (no metrics, no tests).

## Output (`--out`)

| File | Content |
|---|---|
| `result.json` | written after every attempt; the `UmlJob` fields of 2.3 and more (below) |
| `generated/<filename>` | the chosen module (when `done`) |
| `events.jsonl` | `step` (`generate`, `check`, `retry`; `module` is `uml`, `attempt`), `run_done` (`status`) |
| `attempts/a<n>/` | the import check of attempt n, and its code if it was the best so far |
| `claude/calls/call-<n>/` | prompt, stream and stderr of every call |
| `cancel` | written **by the service**: an empty file stops the job |

`result.json`:

- 2.3 fields: `job_id`, `status` (`running`, `done`, `failed`, `waiting_quota`, `cancelled`), `attempt` (of the chosen code), `uml`, `format`, `model`, `generated` (`filename`, `code`), `architecture` (3.4.1, of the generated code), `conformance` (`score`, `found`, `expected`, `parts`, `missing`, `extra`), `error` (`code`, `message`).
- Added: `diagram` (the diagram in 3.4.1), `diagram_problems` (lines the parser ignored), `attempts[]` (per attempt: `call_status`, `usable`, `syntax_error`, `import_error`, `score`, `missing`, `extra`), `cost` (`usd` list price, tokens), `seconds`, `resets_at` (usage limit).
- `error.code`: `invalid_input` (no class diagram, no class, a file name that is not a module name, longer than 50,000 characters), `no_valid_code` (no attempt parsed and imported), `limit`, `cancelled`, `internal`.

Exit codes: 0 done, 2 input error, 3 error in the engine, 4 no usable code, 5 usage limit, 6 cancelled.

## For the service (#291)

Start it as a child process like the refactoring engine (`tool/server/engine_runner.py`): the diagram in a file, `--out <job folder>`, `--job-id`. Read `result.json` for the state (it is rewritten after each attempt) or `events.jsonl` for the steps; pass a cancel on as the file `cancel`. "Değerlendir ve refactor et" sends `generated.code` to the usual `POST /api/submissions`.

## Not yet

- One module per diagram; packages, `namespace` blocks and sequence or other diagrams are not read.
- Conformance by names only (not parameter types or multiplicities); İlay's score (#294) replaces `conformance.py`, her architecture (#292) replaces `codearch.py`.
- No behavior check of the generated code here. `tool/testgen/uml_tests.py` (#296) checks it against the diagram, one test per element; its behaviour is pinned by the usual test generation once it goes into the refactoring flow (`generated/<filename>` goes to `tool/testgen` as any file). More sample diagrams: `samples/shop.puml`, `samples/parking.mmd`.
- Not yet run with Docker and the real Claude (18 tests with the engine's fake toolkit and the screen's sample).
