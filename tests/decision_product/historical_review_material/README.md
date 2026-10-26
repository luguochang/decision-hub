# Historical review material regression package

This package preserves the existing **20 Python cases, two Host cases and two event byte-guard cases**. It changes source/fixture/output plumbing only. It does not add product behavior or replace the earlier same-scope Main verification.

`D:/DecisionHub-legacy-incremental` is an incomplete incremental repair tree. These tests require a **complete source checkout and its installed dependencies**, currently the real Main at `E:/project/study/codex/dsh/decision-hub`. They do not make Drepair independently runnable as a product. `DECISION_HUB_TEST_SOURCE_ROOT` selects that checkout; without it the harness derives a complete repository root from the current working directory and rejects missing source dependencies.

Production modules are loaded with normal `importlib.import_module`. Their actual `__file__` and SHA are checked and recorded; no product dependency tree or production preimage is copied, no module filename is rewritten, and no `sys.modules` overlay is used. The Host config points to the selected checkout and records the real Vite-loaded source files. All output, caches and temporary data belong outside the source checkout under `DECISION_HUB_TEST_OUTPUT_ROOT`.

Run from the complete checkout using its Python/Node dependencies. The following Windows example selects Main but writes only into an owned D output directory:

```powershell
$testSource = 'E:/project/study/codex/dsh/decision-hub'
$testPackage = 'D:/DecisionHub-legacy-incremental/tests/decision_product/historical_review_material'
$testOutput = 'D:/DH-delivery-tests-package01/replay'
$env:DECISION_HUB_TEST_SOURCE_ROOT = $testSource
$env:DECISION_HUB_TEST_OUTPUT_ROOT = $testOutput
$env:DECISION_HUB_DATA_DIR = "$testOutput/runtime-data"
$env:PYTHONDONTWRITEBYTECODE = '1'
Set-Location $testSource
& "$testSource/.venv/Scripts/python.exe" -m pytest "$testPackage/tests/test_daily_review_material.py" -c "$testSource/pyproject.toml" --confcutdir 'D:/DecisionHub-legacy-incremental/tests/decision_product' -q -p no:cacheprovider --basetemp "$testOutput/pytest-temp"
& "$testSource/.venv/Scripts/python.exe" "$testPackage/harness/event_byte_guard.py"
& node --max-old-space-size=8192 "$testSource/extensions/dsh/decision-hub/node_modules/vitest/vitest.mjs" run --config "$testPackage/vitest.config.ts" --reporter=json --outputFile="$testOutput/historical_review_material/host.json"
& "$testSource/.venv/Scripts/python.exe" "$testPackage/harness/check_types.py"
```

The Python suite generates the public projection used by the Host suite; the event guard generates its before/after catalogs, so keep that order. The event guard compares against frozen canonical old-producer fixture values: legacy full `fa9388f6…a2a13` and V3 full `f44b49a4…6ac7`. These equal the earlier independently recorded results and remove the old private production-preimage dependency. Both original byte-equality assertions are retained.

Fixtures retain the exact raw90 response, coverage manifest and four immutable partitions. The actual review document was reduced to its public daily Evidence and computation receipt fields, removing unrelated findings, exit bodies, final submission and actual owner/account/PAPER context. Every retained excerpt/receipt string keeps its original UTF-8 bytes and provenance SHA. The original job's `requested_by` literal remains because the job request hash requires it. The two native preparation/event fixtures and the event baseline use controlled synthetic owner/account labels required by their typed contracts and canonical hashes; they are not actual12 account snapshots. `fixtures/provenance.json` records the source and extracted fixture hashes.

Scope remains ordinary V2 historical material. Event fresh scopes keep their legacy summary; full event raw material is not delivered. No test starts research, calls a model, fetches data, repeats the real readonly database proof or runs a normal build. The earlier original Main20/Host2/event/readonly results remain separate evidence; packaged regression results and provenance are written to the chosen output root.

The original physical Main terminal, event guard and Host results are preserved byte-for-byte in `evidence/original/`; their provenance also references the earlier readonly proof without repeating it. The packaged same-scope run at `D:/DH-delivery-tests-package01/regression` passed 42 combined Python cases in 32.67 seconds, both original event byte guards and both Host cases. Python provenance records genuine selected-source files and SHA values; Host provenance records the three actual Vite-loaded source files. After that run only top-level import ordering changed; the final static comparison preserves every original test name, assertion AST and parameterization. Final Main-config Ruff is zero. The explicit four-file Python type check has zero diagnostics (new source selector is strict); the existing two Host tests and config also pass strict TypeScript. These packaging results do not replace earlier product-scope or readonly proofs.
