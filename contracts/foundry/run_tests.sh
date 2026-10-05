#!/usr/bin/env bash
# Runs the ArbExecutorV1 Foundry suite with the pinned solc 0.8.26 (sha256 verified against the official list).
# Usage:  SOLC_BIN=/path/to/solc-0.8.26 ./run_tests.sh [extra forge test args]
# Never deploys / signs / sends transactions: forge test runs entirely in the local EVM.
set -euo pipefail
cd "$(dirname "$0")"
SOLC="${SOLC_BIN:-$(command -v solc || true)}"
[ -x "$SOLC" ] || { echo "set SOLC_BIN to a solc 0.8.26 binary" >&2; exit 2; }
SHA=$(shasum -a 256 "$SOLC" | cut -d' ' -f1)
case "$SHA" in
  0ff016aef2396b12d1fc65429d8ea6cf53c2ee4b041bb8925644615ee1c30ab9|d5f23436f443edb85d8e76906d12f0a86ce0490e7663a9e608efeb7a93f149ef) ;;
  *) echo "solc sha256 $SHA is not an official 0.8.26 digest" >&2; exit 2;;
esac
export FOUNDRY_SOLC="$SOLC"

if [ $# -gt 0 ]; then
  exec forge test "$@"
else
  echo "=== Step 1/2: Standard Unit & Invariant Test Suite ==="
  forge test --no-match-contract "(GasReal|GasBurn)"
  echo "=== Step 2/2: Gas Benchmark & Burn Test Suite (--isolate / profile.gas) ==="
  FOUNDRY_PROFILE=gas forge test --match-contract "(GasReal|GasBurn)"
fi
