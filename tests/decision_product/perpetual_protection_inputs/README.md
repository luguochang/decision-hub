# Perpetual protection-input regressions

These 25 offline cases cover explicit SWAP trade-price inputs, stable evidence identity, original capture traceability, close-only research statistics, prompt lookup/citation boundaries, and three inherited adapter regressions. They make no native-review, research-quality, fill, or execution claim.

Copy this directory to `tests/decision_product/perpetual_protection_inputs` in a complete delivery checkout. From the checkout root run:

```text
python -X utf8 -B -m pytest -q -p no:cacheprovider tests/decision_product/perpetual_protection_inputs
```

`PERPETUAL_INPUT_SOURCE_ROOT` optionally selects another complete checkout. Put that same checkout on `PYTHONPATH` when running the package from a separate staging directory. The default is inferred from this package's repository-relative location. An incomplete repair checkout is not a product dependency closure; do not copy product trees into this package to hide missing dependencies.

Imports are ordinary Python imports, checked against the selected physical source paths and hashes. The package does not change `sys.path`, reload modules, or replace entries in `sys.modules`. Its autouse fixture is scoped to this package. It has no global configure/session hooks. `PERPETUAL_INPUT_IMPORT_PROOF` optionally selects a fresh create-only JSON file for import provenance; the caller separately owns the pytest terminal. Evidence outputs default to pytest's temporary directories, or the existing test-specific output environment variables.

The BTC07 fixture contains exactly two historical public-market/rule catalog rows: confirmed BTC perpetual closes and instrument metadata. Their original canonical `body_json` strings, refs, times, and hashes remain unchanged. The outer provenance omits the original machine path and retains the source-report SHA. There is no owner/account/credential data in those rows. They are historical originals, not current quotes, ETH observations, or backfilled point-in-time history.

The other fixtures and HTTP response bodies are explicitly synthetic existing unit-test inputs. They are not captured exchange responses or authenticated native output. The tests use controlled HTTP transport, no live data calls, SQL, model, Host, Worker, or build. Close-only ranges are not ATR or first-touch probabilities. Snapshot references and capture receipts do not waive freshness, budgets, or financial/execution boundaries.
