#!/usr/bin/env python3
"""tools/live/mutation_check_node_provider.py -- mutation experiments for the node provider (engine --node-read-* switches).

Copies ``tools/`` (+ config/contracts) to a temp dir (the working tree is NEVER modified), weakens ONE guard at a time in the COPY, runs the
node-provider tests (+ the engine / submitter suites for the default-behaviour mutants) against it and requires every mutant to be KILLED.
Exit code 0 only if every mutant is killed and the unmutated control passes.

    python3 -m tools.live.mutation_check_node_provider [--only NP01,NP02] [--jobs 3]

Groups: NP0x allow-host / address rules, NP1x "a node can never be a send target", NP2x startup self-check, NP3x read routing,
NP4x config validation, NP5x fail-closed engine gate, NP6x shadow session wiring (provider + RU limit).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
NODE = "tools/live/node_provider.py"
SUB = "tools/live/live_submitter.py"
RUN = "tools/live/live_runner.py"
ENG = "tools/live/engine.py"
SHR = "tools/shadow/runner.py"
SHP = "tools/shadow/provider.py"
TESTS = ["tools/live/test_node_provider.py", "tools/live/test_live_submitter.py", "tools/live/test_engine.py"]

# (id, file, old text (must occur exactly once), new text, description)
MUTANTS: List[Tuple[str, str, str, str, str]] = [
    # ---- allow-host / address rules ----
    ("NP01", NODE, "    if not is_rfc1918_ipv4(clean_allow_host):", "    if False:", "allow-host: the RFC1918 check is dropped (a public host may be allowed)"),
    ("NP02", NODE, "    return any(ip in net for net in RFC1918_NETWORKS)", "    return True", "is_rfc1918_ipv4: every IPv4 is private"),
    ("NP03", NODE, 'ipaddress.ip_network("172.16.0.0/12")', 'ipaddress.ip_network("172.0.0.0/8")', "RFC1918: 172.16/12 widened to 172/8"),
    ("NP04", NODE, "    if http_host != clean_allow_host.lower():", "    if False:", "node http URL host need not be the allow-host"),
    ("NP05", NODE, "    if ws_host != clean_allow_host.lower():", "    if False:", "node ws URL host need not be the allow-host"),
    ("NP06", NODE, '    if u_http.scheme not in ("http", "https"):', "    if False:", "node http URL: any scheme accepted"),
    ("NP07", NODE, '    if u_ws.scheme not in ("ws", "wss"):', "    if False:", "node ws URL: any scheme accepted"),
    ("NP08", NODE, '    if u.path not in ("", "/") or u.params or u.query or u.fragment:', "    if False:", "node URL: path / query / fragment accepted"),
    ("NP09", NODE, "    if has_http != has_ws:", "    if False:", "node http and ws need not come together"),
    ("NP11", SUB, '    if host not in allowed_hosts or not is_rfc1918_ipv4(host):', "    if host not in allowed_hosts:",
     "validate_endpoint(allow_rfc1918): a PUBLIC allow-listed host passes the plain-http carve-out"),
    ("NP12", SUB, "    if allow_rfc1918:\n        return _validate_node_endpoint(url, allowed_hosts, what)", "    if False:\n        return _validate_node_endpoint(url, allowed_hosts, what)",
     "validate_endpoint: the private-host rule is never used"),
    # ---- a node can never be a send target ----
    ("NP13", NODE, "    if is_rfc1918_ipv4(host):\n        raise NodeConfigError(f\"sequencer send target cannot be an RFC1918 private IP", "    if False:\n        raise NodeConfigError(f\"sequencer send target cannot be an RFC1918 private IP",
     "send target: a private IP is accepted"),
    ("NP14", NODE, "    if allow_host is not None and host == str(allow_host).strip().lower():", "    if False:", "send target: the node allow-host is accepted"),
    ("NP15", NODE, "        if nhost and host == nhost:", "        if False:", "send target: a node URL host is accepted"),
    ("NP16", NODE, '    if scheme != "https" or host not in OFFICIAL_SEQUENCER_HOSTS:', "    if False:", "send target: no positive https + official-sequencer check"),
    ("NP17", SUB, "            _assert_official_send_target(self.url)  # a read/node transport", "            pass  # a read/node transport",
     "HttpTransport.post: a node / read transport may carry eth_sendRawTransaction"),
    ("NP18", SUB, "        _assert_official_send_target(self.cfg.sequencer_url)\n        if self._send_transport is None:", "        if self._send_transport is None:",
     "LiveSubmitter._send_raw: no send-target assertion on the sequencer URL"),
    ("NP19", NODE, "    return isinstance(method, str) and method.startswith(SEND_METHOD_PREFIXES)", "    return False", "is_send_method: nothing counts as a send"),
    ("NP20", NODE, 'SEND_METHOD_PREFIXES = ("eth_sendRawTransaction", "eth_sendTransaction")', 'SEND_METHOD_PREFIXES = ("eth_sendTransaction",)',
     "send methods: eth_sendRawTransaction(+Conditional) is not recognised"),
    ("NP21", NODE, 'OFFICIAL_SEQUENCER_HOSTS = frozenset({"sequencer.mainnet.chain.robinhood.com"})', 'OFFICIAL_SEQUENCER_HOSTS = frozenset({"sequencer.mainnet.chain.robinhood.com", "rpc.mainnet.chain.robinhood.com"})',
     "send targets: the public read RPC is an allowed sequencer"),
    # ---- startup self-check ----
    ("NP22", NODE, "    if cid != expected_chain_id:", "    if False:", "startup: the node's chain id is not checked"),
    ("NP23", NODE, "    if lag > max_lag_blocks:", "    if False:", "startup: the node's lag is not checked"),
    ("NP24", NODE, "    if lag > max_lag_blocks:", "    if lag >= max_lag_blocks:", "startup: lag == the limit is refused"),
    ("NP25", RUN, "        if cfg.node_read_http is not None:\n            # NODE PROVIDER self-check", "        if False:\n            # NODE PROVIDER self-check", "runner startup: the node self-check is never run"),
    ("NP26", RUN, "            except ls.RpcError as exc:\n                self._check(\"node_startup_sync\", False, f\"node / official read failed: {exc}\")",
     "            except ls.RpcError as exc:\n                node_bn = official_bn = 0", "runner startup: an unreadable official RPC passes the lag check"),
    # ---- read routing: every read transport is the node ----
    ("NP27", RUN, "                balance_transport = self._node_read_transport()", "                balance_transport = ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)",
     "node mode: the balance cache reads the public RPC"),
    ("NP28", RUN, "                head_anchor_transport = self._node_read_transport()", "                head_anchor_transport = ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)",
     "node mode: the head-anchor refresher reads the public RPC"),
    ("NP29", RUN, "                gas_price_transport = self._node_read_transport()", "                gas_price_transport = ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)",
     "node mode: the gas-price cache reads the public RPC"),
    ("NP30", RUN, "                read_transport = self._node_read_transport()", "                read_transport = ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS)",
     "node mode: the executor's read transport is the public RPC"),
    ("NP31", RUN, "            sync_gas_reader = ls.Reader(self._node_read_transport())", "            sync_gas_reader = ls.Reader(ls.HttpTransport(cfg.read_rpc_url, ls.LIVE_ALLOWED_READ_HOSTS))",
     "node mode: the sync gas reader reads the public RPC"),
    # ---- config validation ----
    ("NP32", RUN, "    if cfg.node_read_http is not None or cfg.node_read_ws is not None or cfg.node_read_allow_host is not None:", "    if False:",
     "validate_config: the node settings are never validated"),
    ("NP33", RUN, '    elif cfg.ru_limit_mode == "off":', "    elif False:", "validate_config: --ru-limit-mode off is allowed without the node"),
    ("NP34", RUN, "            if cfg.fast_read_secrets_file is not None or cfg.fast_read_endpoint_env is not None:\n                problems.append(\"--node-read-http",
     "            if False:\n                problems.append(\"--node-read-http", "validate_config: node + fast-read endpoint (two read channels) accepted"),
    ("NP35", RUN, "                assert_not_node_send_target(cfg.sequencer_url, allow_host=norm_host, node_http_url=norm_http, node_ws_url=norm_ws)",
     "                pass", "validate_config: a node sequencer_url is not refused"),
    ("NP36", RUN, "    if not isinstance(cfg.node_max_lag_blocks, int) or isinstance(cfg.node_max_lag_blocks, bool) or cfg.node_max_lag_blocks < 0:", "    if False:",
     "validate_config: --node-max-lag-blocks unchecked"),
    # ---- fail closed while the node's logs WS is not healthy ----
    ("NP37", ENG, "        if self._node_mode and not self._node_feed_ok():", "        if False:", "engine: no feed-health gate before processing an order"),
    ("NP38", ENG, '        return h is not None and bool(getattr(h, "healthy", False)) and not bool(getattr(h, "has_unresolved_data_gap", True))',
     '        return h is not None and bool(getattr(h, "healthy", False))', "engine gate: an unresolved data gap is ignored"),
    ("NP39", ENG, '        return h is not None and bool(getattr(h, "healthy", False)) and not bool(getattr(h, "has_unresolved_data_gap", True))',
     '        return h is not None and not bool(getattr(h, "has_unresolved_data_gap", True))', "engine gate: healthy=False is ignored"),
    ("NP40", ENG, "        if not callable(fn):\n            return False", "        if not callable(fn):\n            return True", "engine gate: no pipeline / no health check counts as healthy"),
    ("NP41", ENG, "        except Exception:  # noqa: BLE001\n            return False\n        return h is not None", "        except Exception:  # noqa: BLE001\n            return True\n        return h is not None",
     "engine gate: a failing health check counts as healthy"),
    ("NP42", ENG, '        self._node_mode = getattr(args, "node_read_http", None) is not None', "        self._node_mode = False", "engine: node mode never arms the gate"),
    # ---- shadow session wiring ----
    ("NP43", SHR, "    if node_mode:\n        try:\n            provider_config = node_provider_config(", "    if False:\n        try:\n            provider_config = node_provider_config(",
     "shadow: node mode still loads the Chainstack provider config"),
    ("NP44", SHR, "ru_budget_per_hour=None if ru_limit_off else (args.ru_budget_per_hour if args.ru_budget_per_hour > 0 else None),",
     "ru_budget_per_hour=(args.ru_budget_per_hour if args.ru_budget_per_hour > 0 else None),", "shadow: --ru-limit-mode off still enforces the RU budget"),
    ("NP45", SHR, "    if ru_limit_off and not node_mode:", "    if False:", "shadow: --ru-limit-mode off allowed on Chainstack"),
    ("NP46", SHP, "        http_url, ws_url, _host = validate_node_read_endpoints(node_read_http, node_read_ws, node_read_allow_host)",
     "        http_url, ws_url, _host = node_read_http, node_read_ws, node_read_allow_host", "shadow provider: the node URLs are not re-validated"),
    ("NP47", SHR, '    ru_limit_off = getattr(args, "ru_limit_mode", "chainstack") == "off"', "    ru_limit_off = False", "shadow: --ru-limit-mode is ignored"),
]


def _copy_tree(dst: Path) -> None:
    shutil.copytree(ROOT / "tools", dst / "tools", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for extra in ("config", "contracts"):
        if (ROOT / extra).exists():
            shutil.copytree(ROOT / extra, dst / extra, ignore=shutil.ignore_patterns("lib", "out", "cache", ".git"))


def _pytest(work: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", *TESTS],
        cwd=work, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=600,
    )


def run_one(m: Tuple[str, str, str, str, str]) -> Tuple[str, str, str]:
    mid, rel, old, new, desc = m
    src = (ROOT / rel).read_text(encoding="utf-8")
    if src.count(old) != 1:
        return mid, "INVALID", f"pattern occurs {src.count(old)}x: {desc}"
    work = Path(tempfile.mkdtemp(prefix=f"np_mut_{mid}_{uuid.uuid4().hex[:6]}_"))  # never deleted by this script (isolated tmp dir)
    _copy_tree(work)
    (work / rel).write_text(src.replace(old, new, 1), encoding="utf-8")
    p = _pytest(work)
    fails = [ln for ln in p.stdout.splitlines() if ln.startswith("FAILED") or ln.startswith("ERROR")][:1]
    status = "KILLED" if p.returncode == 1 else ("SURVIVED" if p.returncode == 0 else "INVALID")
    return mid, status, desc + (" [" + fails[0][:110] + "]" if fails else (f" [rc={p.returncode}]" if status == "INVALID" else ""))


def control() -> int:
    work = Path(tempfile.mkdtemp(prefix=f"np_mut_ctl_{uuid.uuid4().hex[:6]}_"))
    _copy_tree(work)
    p = _pytest(work)
    if p.returncode != 0:
        print(p.stdout[-3000:])
    return p.returncode


def main() -> int:
    ap = argparse.ArgumentParser(description="Mutation check for the node provider")
    ap.add_argument("--only", default="")
    ap.add_argument("--jobs", type=int, default=3)
    args = ap.parse_args()
    only = {x for x in args.only.split(",") if x}
    c = control()
    print(f"control (unmutated): {'PASS' if c == 0 else 'FAIL'}", flush=True)
    if c != 0:
        return 2
    ms = [m for m in MUTANTS if not only or m[0] in only]
    bad = []
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
        for mid, status, desc in ex.map(run_one, ms):
            print(f"{mid} {status}: {desc}", flush=True)
            if status != "KILLED":
                bad.append(mid)
    print(f"{len(ms)} mutants, {len(ms) - len(bad)} killed; survivors/invalid: {bad or 'none'}", flush=True)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
