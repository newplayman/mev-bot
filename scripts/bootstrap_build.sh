#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$HOME/.cargo/bin:$PATH"
command -v cargo >/dev/null || { echo 'Install Rust from the official toolchain channel first.'; exit 2; }
mkdir -p reports/local
rustc -Vv | tee reports/local/rustc.txt
if [ ! -f rust/Cargo.lock ]; then
    cargo generate-lockfile --manifest-path rust/Cargo.toml
fi
cargo fmt --manifest-path rust/Cargo.toml -- --check 2>&1 | tee reports/local/cargo-fmt.log || cargo fmt --manifest-path rust/Cargo.toml
cargo check --manifest-path rust/Cargo.toml --locked --all-targets 2>&1 | tee reports/local/cargo-check.log
cargo test --manifest-path rust/Cargo.toml --locked --all-targets 2>&1 | tee reports/local/cargo-test.log
cargo clippy --manifest-path rust/Cargo.toml --locked --all-targets -- -D warnings 2>&1 | tee reports/local/cargo-clippy.log

if command -v cargo-audit >/dev/null 2>&1; then
    cargo audit --manifest-path rust/Cargo.toml 2>&1 | tee reports/local/cargo-audit.log || true
else
    echo "cargo-audit: NOT_RUN_TOOL_UNAVAILABLE" | tee reports/local/cargo-audit.log
fi

if command -v cargo-deny >/dev/null 2>&1; then
    cargo deny --manifest-path rust/Cargo.toml check 2>&1 | tee reports/local/cargo-deny.log || true
else
    echo "cargo-deny: NOT_RUN_TOOL_UNAVAILABLE" | tee reports/local/cargo-deny.log
fi

printf '
Bootstrap build complete. Logs recorded in reports/local/.
'
