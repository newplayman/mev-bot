#!/usr/bin/env python3
"""Build the fixed C020 batch1 fund config from pinned local evidence.

This helper is intentionally offline: quote bytes, nonce, templates, and auth
references are supplied by the caller. Secret files are references only and
are never opened. The policy is fixed to the C027 batch1 authorization.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse


EOA = "0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A"
KEY_FILE_REF = "/home/ubuntu/rh/secrets/probe_key"
RUNNER_SHA256 = "f3738b213a2b8beabf53c409eb1d42ebd0907661b863917f865bf3cf6249f974"
CANONICAL_ENDPOINT = "https://robinhood-mainnet.g.alchemy.com/v2"
TEMPLATE_SHA256 = "82c6ed01883f025b647e34a424bf2545028d9b1618c567984717d230944a2fbf"
REGISTRY_SHA256 = "407f9c8c47bbe571d19c809ec98f76c24931056777bf836b03ed48667f140a1f"
EVIDENCE_SHA256 = "f3c8a8a82bb34feeb0e36721aaf89aa4932dfadc6f737ab95dca1785d655d1bb"
GOLDEN_EVENT_SHA256 = "8ada22ada9ee381e85bd15389e2e67d93c1f5b1ddc943c8955802e9ccf00bf8a"

AUTHORIZED_POLICY = {
    "batch_id": "batch1",
    "trigger_source": "feed",
    "route_arms": ["rh_official"],
    "delay_arms_ms": [0],
    "extra_delay_ms": 0,
    "max_triggers": 20,
    "eoa": EOA,
    "recipient": EOA,
    "value_wei": 0,
    "daily_gas_cap_usd": "1",
    "cumulative_gas_cap_usd": "3",
    "window_seconds": 1800,
}
ROUTE_HOSTS = {
    "eira_az3": "send-use2-az3.eiranodes.dev",
    "blockrazor_us": "robinhood.blockrazor.io",
    "rh_official": "rpc.mainnet.chain.robinhood.com",
}
QUOTE_MAX_AGE_SECONDS = 3600


class ConfigError(ValueError):
    """Fail-closed C020 configuration error."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_json(path: Path, label: str) -> tuple[dict, bytes]:
    try:
        raw = path.read_bytes()
        value = json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"{label} is unavailable or invalid ({type(exc).__name__})") from None
    if not isinstance(value, dict):
        raise ConfigError(f"{label} must be a JSON object")
    return value, raw


def validate_authorized_policy(policy: dict) -> None:
    """Reject any runtime policy that differs from the user's C027 scope."""
    if not isinstance(policy, dict) or policy != AUTHORIZED_POLICY:
        raise ConfigError("batch policy differs from the authorized C027 batch1 scope")


def _absolute_reference(value: str, label: str) -> str:
    if (not isinstance(value, str) or not value or not Path(value).is_absolute()
            or "\x00" in value or "\n" in value or "\r" in value):
        raise ConfigError(f"{label} must be an absolute file reference")
    return value


def _validate_auth_reference(auth: dict) -> dict:
    if not isinstance(auth, dict):
        raise ConfigError("canonical auth must be a file or environment reference")
    kind = auth.get("type")
    if kind == "bearer_file":
        if set(auth) != {"type", "path"}:
            raise ConfigError("bearer_file auth may contain only its file reference")
        return {"type": kind, "path": _absolute_reference(auth.get("path"), "canonical bearer file")}
    if kind == "bearer_env":
        name = auth.get("env_var")
        if set(auth) != {"type", "env_var"} or not isinstance(name, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
            raise ConfigError("bearer_env auth must name one environment variable")
        return {"type": kind, "env_var": name}
    raise ConfigError("canonical auth must be bearer_file or bearer_env")


def _quote(raw_path: Path, asof_utc: str, now: datetime) -> tuple[str, str, str]:
    try:
        raw = raw_path.read_bytes()
        doc = json.loads(raw)
        price = Decimal(str(doc["data"]["amount"]))
        asof = datetime.fromisoformat(asof_utc.replace("Z", "+00:00"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError,
            InvalidOperation, TypeError, ValueError) as exc:
        raise ConfigError(f"quote evidence is unavailable or invalid ({type(exc).__name__})") from None
    if not price.is_finite() or price <= 0 or asof.tzinfo is None:
        raise ConfigError("quote amount or timestamp is invalid")
    age = (now.astimezone(timezone.utc) - asof.astimezone(timezone.utc)).total_seconds()
    if age < 0 or age > QUOTE_MAX_AGE_SECONDS:
        raise ConfigError("quote evidence is future-dated or older than 3600 seconds")
    return format(price, "f"), sha256_bytes(raw), asof.astimezone(timezone.utc).isoformat()


def _validate_template(template: dict, template_raw: bytes,
                       registry: dict, evidence: dict) -> None:
    if sha256_bytes(template_raw) != TEMPLATE_SHA256:
        raise ConfigError("R028 template SHA does not match the accepted C020 input")
    if template.get("chain_id") != 4663 or template.get("eoa", "").lower() != EOA.lower():
        raise ConfigError("chainId or probe EOA differs from the accepted batch1 identity")
    if template.get("key_file") != KEY_FILE_REF:
        raise ConfigError("signer key must remain the accepted file reference")
    if template.get("execution_enabled") is not True:
        raise ConfigError("accepted R028 template is not execution-enabled")
    if evidence.get("schema") != "r037-g018-router-selector-evidence-v1" or evidence.get("status") != "PASS":
        raise ConfigError("target-pool evidence schema/status is not accepted")
    pools = evidence.get("candidate_pools")
    if (not isinstance(pools, list) or not pools
            or [str(x).lower() for x in pools] != [str(x).lower() for x in template.get("candidate_pools", [])]
            or evidence.get("trusted_router_selectors") != registry.get("trusted_router_selectors")
            or template.get("trusted_router_selectors") != registry.get("trusted_router_selectors")
            or template.get("target_pool") not in pools):
        raise ConfigError("template pool/selector fields do not bind to accepted evidence")
    if set(template.get("routes", {})) != set(ROUTE_HOSTS):
        raise ConfigError("template must define the three accepted route identities")
    for name, expected_host in ROUTE_HOSTS.items():
        route = template["routes"][name]
        endpoint = route.get("endpoint", "") if isinstance(route, dict) else ""
        if urlparse(endpoint).hostname != expected_host:
            raise ConfigError(f"route host mismatch for {name}")
        auth = route.get("auth", {})
        if not isinstance(auth, dict) or auth.get("type") not in {
                "none", "bearer_file", "header_file", "bearer_env", "header_env"}:
            raise ConfigError(f"route {name} must use an auth reference")
        if auth.get("type") in {"bearer_file", "header_file"}:
            _absolute_reference(auth.get("path"), f"{name} auth path")
        if auth.get("type") in {"bearer_env", "header_env"}:
            env_var = auth.get("env_var")
            if not isinstance(env_var, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]*", env_var):
                raise ConfigError(f"route {name} auth env reference is invalid")
        if any(k in auth for k in ("token", "api_key", "secret", "value")):
            raise ConfigError(f"route {name} auth must contain references only")


def build_config(*, template_path: Path, registry_path: Path,
                 evidence_path: Path, quote_raw_path: Path,
                 quote_asof_utc: str, starting_nonce: int,
                 canonical_auth: dict,
                 policy: dict = AUTHORIZED_POLICY,
                 now: datetime | None = None) -> dict:
    """Build, but do not write or activate, the immutable-scope C020 batch1 config."""
    validate_authorized_policy(policy)
    if type(starting_nonce) is not int or starting_nonce < 0:
        raise ConfigError("starting nonce must be a nonnegative integer")
    template, template_raw = _read_json(template_path, "R028 template")
    registry, registry_raw = _read_json(registry_path, "selector registry")
    evidence, evidence_raw = _read_json(evidence_path, "target-pool evidence")
    if sha256_bytes(registry_raw) != REGISTRY_SHA256:
        raise ConfigError("selector registry SHA does not match the accepted C020 input")
    if sha256_bytes(evidence_raw) != EVIDENCE_SHA256:
        raise ConfigError("target-pool evidence SHA does not match the accepted C020 input")
    _validate_template(template, template_raw, registry, evidence)
    now = now or datetime.now(timezone.utc)
    price, quote_sha, asof = _quote(quote_raw_path, quote_asof_utc, now)

    cfg = copy.deepcopy(template)
    cfg.update({
        "canonical_rpc": {"endpoint": CANONICAL_ENDPOINT,
                          "auth": _validate_auth_reference(canonical_auth)},
        "starting_nonce": starting_nonce,
        "trigger_source": "feed",
        "extra_delay_ms": 0,
        "delay_arms_ms": [0],
        "route_arms": ["rh_official"],
        "max_triggers": 20,
        "run_timeout_seconds": 1800,
        "budget_usd": "1",
        "eth_usd": price,
        "eth_usd_upper_bound": str((Decimal(price) * Decimal("1.1")).quantize(Decimal("0.0001"))),
        "eth_usd_sha256": quote_sha,
        "eth_usd_asof_utc": asof,
        "eth_usd_max_age_seconds": QUOTE_MAX_AGE_SECONDS,
        "usd_source": f"Coinbase ETH-USD spot; raw evidence SHA-256: {quote_sha}",
        "target_pool_evidence_path": str(evidence_path.resolve()),
        "target_pool_evidence_sha256": sha256_bytes(evidence_raw),
        "trusted_router_selectors": registry["trusted_router_selectors"],
        "candidate_pools": evidence["candidate_pools"],
        "c020_batch_policy": copy.deepcopy(AUTHORIZED_POLICY),
    })
    # The immutable R028 runner builds every transaction as EOA -> EOA, value=0,
    # calldata=0x. These metadata fields make that authorized intent reviewable.
    return cfg


def write_new_config(path: Path, config: dict) -> None:
    """Create a new config file exclusively; never overwrite an existing config."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(config, indent=2, sort_keys=True) + "\n").encode()
    try:
        raw_fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ConfigError("refusing to overwrite an existing config") from None
    with os.fdopen(raw_fd, "wb") as fd:
        fd.write(payload)
        fd.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--template", type=Path, required=True)
    parser.add_argument("--registry", type=Path, required=True)
    parser.add_argument("--target-pool-evidence", type=Path, required=True)
    parser.add_argument("--quote-raw-json", type=Path, required=True)
    parser.add_argument("--quote-asof-utc", required=True)
    parser.add_argument("--starting-nonce", type=int, required=True)
    auth = parser.add_mutually_exclusive_group(required=True)
    auth.add_argument("--canonical-bearer-file")
    auth.add_argument("--canonical-bearer-env")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    canonical_auth = ({"type": "bearer_file", "path": args.canonical_bearer_file}
                      if args.canonical_bearer_file is not None else
                      {"type": "bearer_env", "env_var": args.canonical_bearer_env})
    try:
        cfg = build_config(template_path=args.template, registry_path=args.registry,
                           evidence_path=args.target_pool_evidence,
                           quote_raw_path=args.quote_raw_json,
                           quote_asof_utc=args.quote_asof_utc,
                           starting_nonce=args.starting_nonce,
                           canonical_auth=canonical_auth)
        write_new_config(args.output, cfg)
    except ConfigError as exc:
        print(f"C020_CONFIG_BLOCKED: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"status": "CONFIG_CREATED_NOT_ACTIVATED",
                      "output": str(args.output),
                      "batch_id": "batch1", "route": "rh_official",
                      "trigger_source": "feed", "triggers": 20, "delay_ms": 0,
                      "config_sha256": sha256_bytes(args.output.read_bytes())}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
