#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
test -f rust/Cargo.lock || { echo 'Run scripts/bootstrap_build.sh first.'; exit 2; }
cargo run --manifest-path rust/Cargo.toml --locked -- demo --config config/demo.toml
cargo run --manifest-path rust/Cargo.toml --locked -- serve --config config/demo.toml
