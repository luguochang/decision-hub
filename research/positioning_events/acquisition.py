"""Explicit offline-preparation command. HTTP originals and receipts stay on D."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx


def acquire(url: str, target: Path, proxy: str | None = None) -> dict[str, Any]:
    target.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(url.encode()).hexdigest()[:20]
    if (target / f"{name}.json").exists():
        raise ValueError("source_already_attempted_use_frozen_original")
    receipt: dict[str, Any] = dict(url=url, fetched_at=datetime.now(UTC).isoformat())
    try:
        with httpx.Client(
            proxy=proxy, timeout=25, follow_redirects=True, trust_env=False
        ) as client:
            response = client.get(url, headers={"User-Agent": "Mozilla/5.0"})
        raw = response.content
        path = target / f"{name}.raw"
        path.write_bytes(raw)
        receipt.update(
            status=response.status_code,
            final_url=str(response.url),
            sha256=hashlib.sha256(raw).hexdigest(),
            path=str(path),
            bytes=len(raw),
        )
    except httpx.HTTPError as error:
        receipt["error"] = type(error).__name__
    (target / f"{name}.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return receipt


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--proxy")
    parser.add_argument("urls", nargs="+")
    args = parser.parse_args()
    for url in args.urls:
        receipt = acquire(url, args.output, args.proxy)
        print(json.dumps(receipt))


if __name__ == "__main__":
    main()
