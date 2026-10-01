#!/usr/bin/env python3
"""Reproducible build of contracts/ArbExecutorV1.sol -> contracts/build/ArbExecutorV1.*

Pinned compiler: solc 0.8.26+commit.8a97fa7a, flags `--via-ir --optimize --optimize-runs 200`
(the exact invocation recorded in contracts/ArbExecutorV1_NOTES.md; 200 is solc's default runs).

The compiler binary is located via tools.solc_resolver.resolve_solc() (SOLC_BIN env or PATH) and its
sha256 is checked against the OFFICIAL list.json digests (binaries.soliditylang.org) before use.
Run from the repo root:  python3 contracts/build/build_executor.py
Nothing here deploys, signs, or sends anything.
"""
from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from tools.solc_resolver import resolve_solc  # noqa: E402

SOLC_VERSION = "0.8.26+commit.8a97fa7a"
# sha256 from https://binaries.soliditylang.org/<platform>/list.json (v0.8.26+commit.8a97fa7a)
OFFICIAL_SOLC_SHA256 = {
    "macosx-amd64": "0ff016aef2396b12d1fc65429d8ea6cf53c2ee4b041bb8925644615ee1c30ab9",
    "linux-amd64": "d5f23436f443edb85d8e76906d12f0a86ce0490e7663a9e608efeb7a93f149ef",
}
SOURCE = "contracts/ArbExecutorV1.sol"
FLAGS = ["--via-ir", "--optimize", "--optimize-runs", "200"]
OUT = REPO / "contracts" / "build"


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def main() -> int:
    solc = resolve_solc()
    solc_bytes = Path(solc).read_bytes()
    solc_sha = sha256_bytes(solc_bytes)
    if solc_sha not in OFFICIAL_SOLC_SHA256.values():
        print(f"FATAL: solc sha256 {solc_sha} is not an official 0.8.26 digest", file=sys.stderr)
        return 2
    ver = subprocess.run([solc, "--version"], capture_output=True, text=True, check=True).stdout
    if SOLC_VERSION not in ver:
        print(f"FATAL: solc version mismatch: {ver!r}", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory() as td:
        cmd = [solc, *FLAGS, "--bin", "--bin-runtime", "--abi", SOURCE, "-o", td, "--overwrite"]
        subprocess.run(cmd, cwd=REPO, check=True)
        creation = (Path(td) / "ArbExecutorV1.bin").read_text().strip()
        runtime = (Path(td) / "ArbExecutorV1.bin-runtime").read_text().strip()
        abi = json.loads((Path(td) / "ArbExecutorV1.abi").read_text())

    cb, rb = bytes.fromhex(creation), bytes.fromhex(runtime)
    (OUT / "ArbExecutorV1.creation.hex").write_text("0x" + creation + "\n")
    (OUT / "ArbExecutorV1.runtime.hex").write_text("0x" + runtime + "\n")
    (OUT / "ArbExecutorV1.abi.json").write_text(json.dumps(abi, indent=2) + "\n")
    info = {
        "contract": "ArbExecutorV1",
        "solc_version": SOLC_VERSION,
        "solc_binary_platform_used": platform.system() + "-" + platform.machine(),
        "solc_binary_sha256_used": solc_sha,
        "solc_official_sha256": OFFICIAL_SOLC_SHA256,
        "optimizer": {"enabled": True, "runs": 200, "via_ir": True},
        "evm_version": "solc 0.8.26 default (cancun)",
        "command": ["solc", *FLAGS, "--bin", "--bin-runtime", "--abi", SOURCE],
        "source_path": SOURCE,
        "source_sha256": sha256_bytes((REPO / SOURCE).read_bytes()),
        "imports_sha256": {
            "contracts/ExecSimArbV4.sol": sha256_bytes((REPO / "contracts/ExecSimArbV4.sol").read_bytes())
        },
        "creation": {
            "file": "ArbExecutorV1.creation.hex",
            "bytes": len(cb),
            "sha256_of_bytes": sha256_bytes(cb),
            "sha256_of_file": sha256_bytes((OUT / "ArbExecutorV1.creation.hex").read_bytes()),
        },
        "runtime": {
            "file": "ArbExecutorV1.runtime.hex",
            "bytes": len(rb),
            "sha256_of_bytes": sha256_bytes(rb),
            "sha256_of_file": sha256_bytes((OUT / "ArbExecutorV1.runtime.hex").read_bytes()),
        },
        "note": "hex files carry a 0x prefix + trailing newline; sha256_of_bytes is over the decoded bytecode.",
    }
    (OUT / "BUILD_INFO.json").write_text(json.dumps(info, indent=2) + "\n")
    print(json.dumps({k: info[k] for k in ("creation", "runtime")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
