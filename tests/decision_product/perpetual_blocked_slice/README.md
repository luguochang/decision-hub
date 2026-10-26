# Perpetual blocked native-slice boundary tests

This package preserves the original five parameterized boundary cases in `tests/test_blocked_slice.py` and all three fixture files byte-for-byte. All `test_` function bodies, parameterization and assertion ASTs are unchanged. The only test formatting changes are top-level import ordering and the shared `branch_graph` helper's `timezone.utc` to the identical stdlib `UTC` singleton. The private candidate-overlay conftest is replaced with normal imports from one complete source checkout.

These are **bounded post-admission tests** using actual13's recorded typed Task/result/receipt. They explicitly substitute the slow authenticator at the test boundary. They verify the uncommitted-result error, one-slice termination, typed cause propagation and preservation of admission refusals. They do not verify complete native authentication or business publication, do not make an Artifact, and **do not count toward the 30 complete business replays**. Original full-admission regression evidence remains separate.

`D:/DecisionHub-legacy-incremental` is an incomplete repair tree, not an independently runnable product. Select a complete checkout and its installed dependencies with `DECISION_HUB_TEST_SOURCE_ROOT`; otherwise the harness derives the repository from the current working directory and rejects missing source markers. Current Main is `E:/project/study/codex/dsh/decision-hub`.

The conftest imports the Graph with ordinary `importlib.import_module`, verifies its real `__file__` and `__spec__.origin` under SourceRoot, and records actual first-party source paths/SHA values at collection and finish. It does not overlay modules, rewrite filenames, reload product classes, copy dependencies or accept a private candidate path. Fixtures use their own package-relative paths; no private SDK, database, Node plugin or baseline/candidate source is required.

Run from the complete checkout, writing all artifacts to a fresh owned output directory:

```powershell
$testSource = 'E:/project/study/codex/dsh/decision-hub'
$testPackage = 'D:/DecisionHub-legacy-incremental/tests/decision_product/perpetual_blocked_slice'
$testOutput = 'D:/DH-blocked-slice-tests-package01/replay02'
$env:DECISION_HUB_TEST_SOURCE_ROOT = $testSource
# Optional: omit this variable to use pytest's private tmp_path_factory directory.
$env:DECISION_HUB_TEST_OUTPUT_ROOT = $testOutput
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
$env:DECISION_HUB_LLM_ENABLED = 'false'
Set-Location $testSource
& "$testSource/.venv/Scripts/python.exe" -B -X utf8 -m pytest $testPackage `
  -c "$testSource/pyproject.toml" `
  --confcutdir 'D:/DecisionHub-legacy-incremental/tests/decision_product' `
  -q -p pytest_asyncio.plugin -p no:cacheprovider --import-mode=importlib `
  --basetemp "$testOutput/pytest-temp" --junitxml "$testOutput/pytest5.xml"
```

`--confcutdir` excludes the incomplete repair tree's common conftest while retaining this package's conftest. Source/output roots must be separate. Output is initialized only by a session fixture when tests execute: an explicit output environment variable is optional, and the default comes from pytest's `tmp_path_factory`. Collection does not require private output configuration. This purely bounded package does not set or constrain the global runtime data directory. With an explicit output, provenance is written create-only to `$testOutput/perpetual-blocked-slice/loaded-sources.json`; otherwise it is under pytest's private temporary directory. Use a fresh output for another execution.

The final packaged Main-source run recorded five passes in 4.44 seconds **without DECISION_HUB_TEST_OUTPUT_ROOT**, genuine Graph SHA `a811387b3862913ac766ca2c853c833e9676362e5728605a6bc033e5256fa7ea`, unchanged Main bytes and zero SQLite-connect attempts. Its terminal/import proof remains private under `D:/DH-blocked-slice-tests-package01/r2/regression`; this package does not copy private logs as tests. The full public package has Ruff zero under Main config after the two authorized formatting changes. The earlier r1 package/scope/run and its mandatory-output review finding remain separately preserved under the private evidence directory; no business assertion was edited.

`fixtures/provenance.json` records exact source hashes. A credential-key scan recursively checked object keys and embedded JSON strings without printing values; no credential keys matched in the three fixtures. Original typed round bytes were not trimmed, reserialized or redacted. Retained account/source identifiers are recorded research provenance, not execution authority. No model, Provider/API, SQL, new Run or normal build is part of this test package.
