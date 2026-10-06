#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

for manifest in rh_engine/Cargo.toml rh_submit/Cargo.toml rh_hotpath/Cargo.toml; do
    feature_tree="$(cargo tree --offline --manifest-path "$repo_root/$manifest" -e features)"
    if printf '%s\n' "$feature_tree" | grep -q 'lprobe'; then
        printf 'unexpected lprobe feature in %s\n' "$manifest" >&2
        printf '%s\n' "$feature_tree" | grep -n 'lprobe' >&2
        exit 1
    fi
done

tmp_dir="$(mktemp -d "${TMPDIR:-/tmp}/lprobe-feature-guard.XXXXXX")"
trap 'rm -rf "$tmp_dir"' EXIT
mkdir -p "$tmp_dir/src"
cat > "$tmp_dir/Cargo.toml" <<EOF
[package]
name = "lprobe-feature-guard"
version = "0.0.0"
edition = "2021"

[dependencies]
rh_sender = { path = "$repo_root/rh_sender", default-features = false }
rh_signer = { path = "$repo_root/rh_signer", default-features = false }
EOF
cat > "$tmp_dir/src/main.rs" <<'EOF'
fn compile_guard(sender: &mut rh_sender::Sender, key: &rh_signer::key::RedactedKey) {
    let _ = sender.send_probe_raw(&[], "0x");
    key.with_signing_key_for_lprobe(|_| ());
}

fn main() {}
EOF

if cargo check --offline --manifest-path "$tmp_dir/Cargo.toml" >"$tmp_dir/check.log" 2>&1; then
    printf 'lprobe-only methods unexpectedly compile without the lprobe feature\n' >&2
    exit 1
fi
for method in send_probe_raw with_signing_key_for_lprobe; do
    if ! grep -Fq "no method named \`$method\`" "$tmp_dir/check.log"; then
        cat "$tmp_dir/check.log" >&2
        printf 'expected compile failure for %s was not observed\n' "$method" >&2
        exit 1
    fi
done

printf 'lprobe feature isolation checks passed\n'
