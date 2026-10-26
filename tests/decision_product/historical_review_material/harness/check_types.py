"""Type-check the packaged harness/tests using the selected source toolchain."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / "tests"))
from historical_test_runtime import OUTPUT_ROOT, SOURCE_ROOT  # noqa: E402

python_files = sorted((PACKAGE / "tests").glob("*.py")) + sorted((PACKAGE / "harness").glob("*.py"))
python_config = {
    "include": [],
    "typeCheckingMode": "basic",
    "pythonVersion": "3.12",
    "extraPaths": [str(SOURCE_ROOT), str(PACKAGE / "tests")],
    "venvPath": str(SOURCE_ROOT),
    "venv": ".venv",
}
pyconfig = OUTPUT_ROOT / "pyrightconfig.json"
pyconfig.write_text(json.dumps(python_config, indent=2), encoding="utf-8")
python_tool = SOURCE_ROOT / ".venv/Scripts/pyright.exe"
with (OUTPUT_ROOT / "pyright.json").open("w", encoding="utf-8") as report:
    py = subprocess.run(
        [str(python_tool), "--project", str(pyconfig), "--outputjson", *map(str, python_files)],
        stdout=report,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
if py.stderr:
    (OUTPUT_ROOT / "pyright.stderr.log").write_text(py.stderr, encoding="utf-8")
python_result = json.loads((OUTPUT_ROOT / "pyright.json").read_text(encoding="utf-8"))
if python_result["summary"]["filesAnalyzed"] != len(python_files):
    raise RuntimeError("Pyright did not analyze the complete explicit packaged Python file scope")

extension = SOURCE_ROOT / "extensions/dsh/decision-hub"
host_config = {
    "compilerOptions": {
        "target": "ES2022",
        "lib": ["ES2022", "DOM"],
        "module": "ESNext",
        "moduleResolution": "Bundler",
        "strict": True,
        "noEmit": True,
        "skipLibCheck": True,
        "esModuleInterop": True,
        "allowSyntheticDefaultImports": True,
        "allowJs": True,
        "checkJs": False,
        "types": ["node"],
        "typeRoots": [str(extension / "node_modules/@types")],
        "baseUrl": str(SOURCE_ROOT),
        "paths": {
            "@main/preparation": [str(extension / "src/perpetual-preparation.ts")],
            "@main/protocol": [str(extension / "src/perpetual-synthesis-protocol.ts")],
            "@decision-hub/contracts-ts": [str(SOURCE_ROOT / "packages/contracts_ts/src/index.ts")],
            "vitest": [str(extension / "node_modules/vitest/dist/index.d.ts")],
        },
    },
    "include": [
        str(PACKAGE / "tests/historical-material-flow.spec.ts"),
        str(PACKAGE / "vitest.config.ts"),
    ],
}
tsconfig = OUTPUT_ROOT / "tsconfig.json"
tsconfig.write_text(json.dumps(host_config, indent=2), encoding="utf-8")
with (OUTPUT_ROOT / "tsc.log").open("w", encoding="utf-8") as report:
    ts = subprocess.run(
        [
            "node",
            "--max-old-space-size=8192",
            str(extension / "node_modules/typescript/lib/tsc.js"),
            "--project",
            str(tsconfig),
            "--noEmit",
            "--pretty",
            "false",
        ],
        stdout=report,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
receipt = {
    "source_root": str(SOURCE_ROOT),
    "python_exit": py.returncode,
    "host_exit": ts.returncode,
    "python_scope": "migrated tests/basic; new source selector/strict",
    "host_scope": "existing two Host tests and package config/strict; actual source exports",
}
(OUTPUT_ROOT / "types-terminal.json").write_text(
    json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
)
print(json.dumps(receipt))
raise SystemExit(py.returncode or ts.returncode)
