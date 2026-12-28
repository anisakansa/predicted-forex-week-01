"""Sandbox entrypoint for predicted-forex-week-01.

The scored deliverable is PREDICTED.json (the bind-by-receipt file for
the live predicted.gg forex agent). Copy it from the bot directory into
MAKEFUN_OUTPUT_DIR (falling back to /output) byte-identically, then
verify the copy has the same size. The live bot itself runs outside the
sandbox; see python/main.py.
"""

import os
import shutil


def main() -> int:
    src = "/bot/PREDICTED.json"
    if not os.path.exists(src):
        src = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "PREDICTED.json")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "PREDICTED.json")
    shutil.copyfile(src, dst)
    assert os.path.getsize(dst) == os.path.getsize(src)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
