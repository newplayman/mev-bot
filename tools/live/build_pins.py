#!/usr/bin/env python3
"""
tools/live/build_pins.py -- R20-LIVE-RUN: the ONE place that reads the pinned ArbExecutorV1 build artifacts.

contracts/build/BUILD_INFO.json is the source of truth for the creation/runtime bytecode that micro-live may
deploy and may expect on chain. NO bytecode hash is hard-coded anywhere in tools/live: when the contract is
rebuilt (e.g. the FINDING-1 fix) only contracts/build/ changes and every consumer picks it up from here.

`load_build_pins` verifies, in this order, for BOTH the creation and the runtime artifact:
    1. the .hex FILE's sha256 equals BUILD_INFO[<kind>]["sha256_of_file"]
    2. the DECODED bytecode's sha256 equals BUILD_INFO[<kind>]["sha256_of_bytes"]
    3. the decoded length equals BUILD_INFO[<kind>]["bytes"]
and refuses (BuildPinError) on any mismatch, a malformed hex file, or an empty artifact. Pure file reads: no
network, no keys, no signing.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_BUILD_DIR = ROOT / "contracts" / "build"
_HEX = re.compile(r"^(0x)?([0-9a-fA-F]{2})+$")


class BuildPinError(RuntimeError):
    """The pinned build artifacts are missing, malformed, or do not match BUILD_INFO.json."""


@dataclass(frozen=True)
class BuildPins:
    build_dir: Path
    build_info_sha256: str
    solc_version: str
    creation: bytes
    runtime: bytes
    creation_sha256: str  # over the decoded bytes
    runtime_sha256: str  # over the decoded bytes


def _sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _load_artifact(build_dir: Path, info: Dict[str, Any], kind: str) -> bytes:
    meta = info.get(kind)
    if not isinstance(meta, dict):
        raise BuildPinError(f"BUILD_INFO.json has no '{kind}' section")
    try:
        file_name, want_file_sha, want_bytes_sha, want_len = (
            str(meta["file"]), str(meta["sha256_of_file"]), str(meta["sha256_of_bytes"]), int(meta["bytes"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise BuildPinError(f"BUILD_INFO.json '{kind}' section is incomplete: {exc!r}") from None
    path = build_dir / file_name
    if Path(file_name).name != file_name:
        raise BuildPinError(f"BUILD_INFO.json '{kind}.file' must be a bare file name")
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise BuildPinError(f"cannot read {path}: {exc}") from None
    if _sha256(raw) != want_file_sha.lower():
        raise BuildPinError(f"{kind}: file sha256 mismatch for {path.name}")
    text = raw.decode("ascii", errors="replace").strip()
    if not _HEX.match(text):
        raise BuildPinError(f"{kind}: {path.name} is not a hex string")
    code = bytes.fromhex(text[2:] if text.lower().startswith("0x") else text)
    if not code:
        raise BuildPinError(f"{kind}: empty bytecode")
    if _sha256(code) != want_bytes_sha.lower():
        raise BuildPinError(f"{kind}: bytecode sha256 mismatch")
    if len(code) != want_len:
        raise BuildPinError(f"{kind}: bytecode length {len(code)} != BUILD_INFO bytes {want_len}")
    return code


def load_build_pins(build_dir: Optional[Path] = None, version: str = "v1") -> BuildPins:
    build_dir = Path(build_dir) if build_dir is not None else DEFAULT_BUILD_DIR
    v = str(version).strip().lower()
    if v in ("v1", "1"):
        info_file = "BUILD_INFO.json"
    elif v in ("v2", "2"):
        info_file = "BUILD_INFO_V2.json"
    else:
        raise BuildPinError(f"unsupported executor version {version!r}; expected 'v1' or 'v2'")
    info_path = build_dir / info_file
    try:
        info_raw = info_path.read_bytes()
        info = json.loads(info_raw)
    except (OSError, ValueError) as exc:
        raise BuildPinError(f"cannot read/parse {info_path}: {exc}") from None
    if not isinstance(info, dict):
        raise BuildPinError(f"{info_file} is not an object")
    creation = _load_artifact(build_dir, info, "creation")
    runtime = _load_artifact(build_dir, info, "runtime")
    return BuildPins(
        build_dir=build_dir,
        build_info_sha256=_sha256(info_raw),
        solc_version=str(info.get("solc_version", "")),
        creation=creation,
        runtime=runtime,
        creation_sha256=_sha256(creation),
        runtime_sha256=_sha256(runtime),
    )
