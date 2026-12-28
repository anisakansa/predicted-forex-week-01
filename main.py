"""Entrypoint that publishes the signed bind receipt for this entry.

The live forex bot trades outside the sandbox. Inside it, the only
deliverable is PREDICTED.json, so this module locates that file,
checks that it parses and names a handle, then copies its exact
bytes into the output directory the harness provides.
"""

import hashlib
import json
import os
import pathlib


def receipt_candidates():
    here = pathlib.Path(__file__).resolve().parent
    yield pathlib.Path("/bot/PREDICTED.json")
    yield here / "PREDICTED.json"
    yield pathlib.Path.cwd() / "PREDICTED.json"


def load_receipt():
    for candidate in receipt_candidates():
        if candidate.is_file():
            payload = candidate.read_bytes()
            if len(payload) > 16384:
                raise ValueError("bind receipt exceeds the 16 KiB cap")
            parsed = json.loads(payload.decode("utf-8"))
            if not parsed.get("handle"):
                raise ValueError("bind receipt carries no handle")
            return payload
    raise FileNotFoundError("PREDICTED.json not found beside entrypoint")


def main():
    payload = load_receipt()
    digest_before = hashlib.sha256(payload).hexdigest()
    output_dir = pathlib.Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / "PREDICTED.json"
    destination.write_bytes(payload)
    digest_after = hashlib.sha256(destination.read_bytes()).hexdigest()
    if digest_after != digest_before:
        raise IOError("copied receipt digest differs from the original")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
