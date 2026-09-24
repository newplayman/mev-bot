"""
tools/solc_resolver.py

Hermetic resolver for the solc compiler executable:
1. First inspects the SOLC_BIN environment variable.
2. If unset or invalid, falls back to shutil.which("solc").
3. Raises FileNotFoundError with explicit setup instructions if no compiler is located.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path


def resolve_solc() -> str:
    """
    Resolves the absolute path to the solc compiler executable.

    Priority:
    1. os.environ.get("SOLC_BIN")
    2. shutil.which("solc")

    Returns:
        str: Absolute or system path to the solc executable.

    Raises:
        FileNotFoundError: If solc is not found via SOLC_BIN or PATH.
    """
    solc_env = os.environ.get("SOLC_BIN")
    if solc_env:
        cand = Path(solc_env).expanduser()
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand.resolve())
        which_cand = shutil.which(solc_env)
        if which_cand:
            return which_cand
        raise FileNotFoundError(
            f"SOLC_BIN is set to '{solc_env}', but the file does not exist or is not executable."
        )

    which_solc = shutil.which("solc")
    if which_solc:
        return which_solc

    raise FileNotFoundError(
        "solc compiler executable not found. Please install solc 0.8.26 or set the SOLC_BIN environment variable."
    )
