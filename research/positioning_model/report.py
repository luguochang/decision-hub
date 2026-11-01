"""Offline runner. Development locks code and selection before a single October read."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import pickle
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .dataset import HOLDOUT, POLICY, build, sha
from .statistics import monthly, paper, state_statistics
from .walk_forward import final_models, metrics, predict_locked, qualify, walk_forward


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def write(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def source_pins() -> dict[str, Any]:
    root = Path(__file__).resolve().parents[2]
    paths = sorted(Path(__file__).parent.glob("*.py")) + [
        root / "packages/kernel/decision_hub_kernel/application/positioning_probability.py",
        root / "tests/research/test_positioning_walk_forward.py",
    ]
    return {str(path): sha(path) for path in paths}


def registry(output: Path, phase: str, state: str, result: dict[str, Any] | None = None) -> None:
    root = Path("D:/DH-positioning-experiments")
    root.mkdir(exist_ok=True)
    path = root / "registry.csv"
    exists = path.exists()
    with path.open("a", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        if not exists:
            writer.writerow(
                (
                    "时间",
                    "实验id",
                    "模型",
                    "特征列表",
                    "k值",
                    "阈值",
                    "训练区间",
                    "是否碰了留出集",
                    "log-loss差",
                    "是否通过",
                    "报告路径",
                )
            )
        writer.writerow(
            (
                datetime.now(UTC).isoformat(),
                f"T4-{phase}-{state}-{output.parent.name}",
                "M1",
                "F3/F4/F2 univariate+pairwise train-only 1SE",
                "25/50/100 train-only",
                POLICY + ":dynamic; edge=.05/.10/.15",
                "2022-01..2026-09",
                phase == "holdout",
                result["pooled"]["difference"] if result else "pending",
                result["qualified"] if result else "pending",
                str(output / "REPORT.md"),
            )
        )


def development(args: argparse.Namespace) -> None:
    registry(args.output, "development", "started")
    rows, audit = _development_data(args)
    print(f"development dataset={len(rows)}", flush=True)
    predictions, selections = walk_forward(rows)
    models = final_models(rows)
    for symbol, entry in models.items():
        recent = [
            r
            for r in rows
            if r.symbol == symbol and (HOLDOUT - r.as_of).days < 90 and r.label_end <= HOLDOUT
        ]
        entry["base_tail"] = [
            (sum(r.tail4[i] for r in recent) + 1) / (len(recent) + 2) for i in range(4)
        ]
    state = {"rows": rows, "predictions": predictions}
    path = args.output / "development.pkl"
    with path.open("xb") as stream:
        pickle.dump(state, stream, protocol=5)
    result = qualify(predictions, [])
    write(args.output / "development-input-audit.json", audit)
    write(
        args.output / "development-walk-forward.json",
        {
            "months": monthly(predictions),
            "metrics": metrics(predictions),
            "selection": selections,
            "qualification": result,
        },
    )
    write(args.output / "development-states.json", state_statistics(rows))
    write(args.output / "development-paper.json", paper(predictions, False))
    lock = {
        "source_pins": source_pins(),
        "features_path": str(args.features),
        "features_sha256": args.features_sha256,
        "development_pickle_sha256": sha(path),
        "symbols": models,
        "parameter_sha256": digest(models),
        "threshold_policy_id": POLICY,
        "horizon_seconds": 14400,
        "created_at": datetime.now(UTC).isoformat(),
        "selection_locked": True,
        "development_gates": result,
        "final_holdout_executions": 0,
    }
    write(args.output / "selection-lock.json", lock)
    registry(args.output, "development", "completed", result)
    print(
        json.dumps(
            {
                "development_gates": result["gates"],
                "model_selection": {
                    s: {k: entry["parameters"][k] for k in ("features", "k")}
                    for s, entry in models.items()
                },
                "lock": str(args.output / "selection-lock.json"),
            }
        )
    )


def _development_data(args: argparse.Namespace):
    if args.reuse_dataset is None:
        return build(args.features, args.features_sha256, args.data)
    root = args.reuse_dataset
    lock = json.loads((root / "selection-lock.json").read_text(encoding="utf-8"))
    source = str(Path(__file__).parent / "dataset.py")
    if (
        sha(root / "development.pkl") != lock["development_pickle_sha256"]
        or args.features_sha256 != lock["features_sha256"]
        or sha(args.features) != lock["features_sha256"]
        or source_pins()[source] != lock["source_pins"][source]
    ):
        raise ValueError("reuse_dataset_provenance_changed")
    with (root / "development.pkl").open("rb") as stream:
        state = pickle.load(stream)
    audit = json.loads((root / "development-input-audit.json").read_text(encoding="utf-8"))
    audit["reused_dataset"] = {
        "path": str(root / "development.pkl"),
        "sha256": lock["development_pickle_sha256"],
        "lock_sha256": sha(root / "selection-lock.json"),
    }
    return state["rows"], audit


def freeze_matches(output: Path, lock: dict[str, Any]) -> bool:
    current = source_pins()
    if current == lock["source_pins"]:
        return True
    path = output / "interface-lock.json"
    if not path.exists():
        return False
    interface = json.loads(path.read_text(encoding="utf-8"))
    if (
        interface["parent_lock_sha256"] != sha(output / "selection-lock.json")
        or interface["source_pins"] != current
        or set(current) != set(lock["source_pins"])
    ):
        return False
    changed = {Path(path).name for path in current if current[path] != lock["source_pins"][path]}
    allowed = {"positioning_probability.py", "test_positioning_walk_forward.py", "report.py"}
    return changed <= allowed


def holdout(args: argparse.Namespace) -> None:
    lock = json.loads((args.output / "selection-lock.json").read_text(encoding="utf-8"))
    if (
        not freeze_matches(args.output, lock)
        or args.features_sha256 != lock["features_sha256"]
        or sha(args.output / "development.pkl") != lock["development_pickle_sha256"]
        or digest(lock["symbols"]) != lock["parameter_sha256"]
    ):
        raise ValueError("frozen_code_inputs_or_parameters_changed")
    marker = args.output / "holdout-started.json"
    write(
        marker,
        {
            "started_at": datetime.now(UTC).isoformat(),
            "lock_sha256": sha(args.output / "selection-lock.json"),
            "attempts": 1,
        },
    )
    registry(args.output, "holdout", "started")
    # This self-created pickle is authenticated above and never loaded by product code.
    with (args.output / "development.pkl").open("rb") as stream:
        state = pickle.load(stream)
    rows, audit = build(args.features, args.features_sha256, args.data, holdout=True)
    final = predict_locked(lock["symbols"], rows)
    result = qualify(state["predictions"], final)
    write(args.output / "holdout-input-audit.json", audit)
    write(
        args.output / "walk_forward.json",
        {
            "development": monthly(state["predictions"]),
            "holdout": monthly(final),
            "qualification": result,
            "development_metrics": metrics(state["predictions"]),
            "holdout_metrics": metrics(final),
        },
    )
    write(args.output / "states.json", state_statistics(state["rows"] + rows))
    write(
        args.output / "paper.json",
        {
            "development": paper(state["predictions"], result["qualified"]),
            "holdout": paper(final, result["qualified"]),
        },
    )
    _write_model(args, lock, result)
    conclusions(args.output, result, state["predictions"], final, audit)
    registry(args.output, "holdout", "completed", result)


def _write_model(args: argparse.Namespace, lock: dict[str, Any], result: dict[str, Any]) -> None:
    model = {
        "version": "positioning-model.v1",
        "horizon_seconds": 14400,
        "threshold_policy_id": POLICY,
        "dynamic_threshold": True,
        "symbols": lock["symbols"],
        "parameter_sha256": lock["parameter_sha256"],
        "qualification": result,
        "training_cutoff": HOLDOUT.isoformat(),
        "provenance": {
            "features_sha256": args.features_sha256,
            "selection_lock_sha256": sha(args.output / "selection-lock.json"),
        },
    }
    write(args.output / "model.v1.json", model)
    print(
        json.dumps(
            {
                "qualified": result["qualified"],
                "gates": result["gates"],
                "model_sha256": sha(args.output / "model.v1.json"),
            }
        )
    )


def conclusions(
    output: Path,
    result: dict[str, Any],
    development_rows: list[Any],
    final: list[Any],
    audit: dict[str, Any],
) -> None:
    lines = [
        "# T4 real offline validation",
        "",
        f"Qualified: {result['qualified']}",
        f"Five gates: {result['gates']}",
        f"Pooled bootstrap: {result['pooled']}",
        f"Symbol bootstraps: {result['by_symbol']}",
        f"Months better than M0: {result['months_won']}/{result['months']}",
        f"Final October (once): {result['holdout']}",
        f"Development: {metrics(development_rows)}",
        f"Holdout: {metrics(final)}",
        f"Holdout missing-data counts: {audit['gaps']}",
        "",
        "Threshold: original 24h consecutive 1m volatility formula, dynamic per decision.",
        "M0: previous90d completed nonoverlapping4h returns, Laplace1; "
        "reclassified at current theta.",
        "Prices and target formula use float at the documented offline boundary "
        "(not Decimal exact).",
        "M1 cuts: prior90d training features; cells: all completed training labels; min30.",
        "Inner selection: last training month, 1SE preference for one feature, minimum12mo fit.",
        "Macros revised/non-PIT, F8 missing, and F7 excluded; Binance-only funding disclosed.",
        "State C omits unavailable historical liquidation corroboration; reference proxy only.",
        "State thresholds remain candidates; protective flags require separate state RR rule.",
        "Paper uses 0.05% fee+0.02% slippage each side and actual funding; "
        "candidates are references.",
        "M2: not_executed because M1 failed qualification."
        if not result["qualified"]
        else "M2: not_executed; sequential prerequisite passed only at final holdout, "
        "requires new protocol.",
        "",
        "See walk_forward.json for every calibration bin and all monthly metrics.",
    ]
    (output / "REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("development", "holdout"), required=True)
    parser.add_argument("--features", type=Path, required=True)
    parser.add_argument("--features-sha256", required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reuse-dataset", type=Path)
    parser.add_argument("--threshold-policy", choices=(POLICY,), required=True)
    parser.add_argument("--horizon-seconds", type=int, choices=(14400,), required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True)
    (development if args.phase == "development" else holdout)(args)


if __name__ == "__main__":
    main()
