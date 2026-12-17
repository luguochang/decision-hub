"""Check execution scope and evidence references; this never tests the product."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path


def main() -> int:
    repo = Path(__file__).resolve().parents[2]
    folder = repo / "docs/design/market-risk-v1"
    contract = json.loads((folder / "execution-contract.json").read_text(encoding="utf-8"))
    checklist = (folder / "IMPLEMENTATION_CHECKLIST.md").read_text(encoding="utf-8")
    focus = (folder / "CURRENT_FOCUS.md").read_text(encoding="utf-8")
    items = re.findall(r"^\| (MR\d{2}) \|", checklist, re.MULTILINE)
    batches = contract["batches"]
    active = [batch["id"] for batch in batches if batch["status"] == "in_progress"]
    missing = []
    for name in contract["documentation"].values():
        if not (folder / name).is_file():
            missing.append(name)
    checks = {
        "authorized_active_goal": contract["mode"] == "implementation_authorized"
        and contract["new_goal_created"]
        and contract["new_goal_status"] == "active",
        "all_33_items_unique": len(items) == len(set(items)) == 33,
        "one_current_batch": active == [contract["current_batch"]],
        "focus_bounded": len(focus.splitlines()) <= 80,
        "documentation_exists": not missing,
        "pc_and_spot_identity": contract["scope"]["surface"] == "pc"
        and contract["scope"]["market"] == "spot"
        and contract["scope"]["instruments"] == ["BTC-USDT", "ETH-USDT"],
        "no_false_predictive_claim": not contract["gates"][
            "engineering_pass_implies_predictive_gain"
        ],
    }
    receipt = {
        "at": datetime.now(UTC).isoformat(),
        "scope": "plan consistency only",
        "checks": checks,
        "missing": missing,
        "document_hashes": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.iterdir()
            if p.suffix in (".md", ".json")
        },
    }
    output = repo / "artifacts/market-risk-implementation-20261007/B0/plan-consistency.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"checks": checks, "receipt": str(output)}, ensure_ascii=False))
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
