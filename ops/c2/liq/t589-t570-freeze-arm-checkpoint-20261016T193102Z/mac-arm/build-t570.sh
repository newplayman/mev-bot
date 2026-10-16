#!/bin/bash
set -euo pipefail
ROOT="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t525-first-round-20261016T161741Z/evidence-t570-20261016T184234Z"
PIPE="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/g2-live-aarch64-build-v31-universe-20261016T0355Z"
cd "$ROOT/source/worktree/rh_preexec"
export RUSTC_BOOTSTRAP=1
export CARGO_HOME="$PIPE/cargo-home"
export CARGO_TARGET_DIR="/Volumes/My Passport/Local-Migrations/codex-t2/cargo-target"
export TMPDIR="$ROOT/mac-arm/tmp"
export CARGO_NET_OFFLINE=true
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER="$PIPE/r040-zig-linker.sh"
export CC_aarch64_unknown_linux_musl="$PIPE/zig-cc.sh"
export AR_aarch64_unknown_linux_musl="$PIPE/zig-ar.sh"
export CARGO_PROFILE_RELEASE_PANIC=abort
exec nice -n 10 cargo -Z build-std=std,panic_abort build --release --locked --offline -j2 --target aarch64-unknown-linux-musl --bin g2-live-shadow
