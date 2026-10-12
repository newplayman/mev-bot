#!/usr/bin/env python3
"""Create a probe key locally on the intended target host; never overwrite."""
import argparse
import os
from pathlib import Path

from eth_account import Account


def create_key(path: Path) -> str:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    private_key = Account.create().key.hex()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(private_key + "\n")
        os.chmod(path, 0o600)
    except BaseException:
        raise
    return Account.from_key(private_key).address


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--key-path", type=Path, default=Path("~/base/secrets/probe_key").expanduser())
    args = ap.parse_args()
    try:
        print(create_key(args.key_path))
    except FileExistsError:
        ap.error("key file already exists; refusing to overwrite")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
