"""
tools/live/node_provider.py -- Robinhood Chain Nitro node provider integration.

Validates node read endpoints (HTTP/WS), enforces strict RFC1918 private IPv4 allow-listing,
guards the sequencer send path against node contamination, and performs startup liveness/lag self-checks.
"""
from __future__ import annotations

import ipaddress
import urllib.parse
from typing import Any, Optional, Tuple

CHAIN_ID = 4663
OFFICIAL_READ_RPC_URL = "https://rpc.mainnet.chain.robinhood.com"
# The ONLY hosts a transaction may ever be sent to (mirrors live_submitter.LIVE_ALLOWED_SEQUENCER_HOSTS; a test pins the equality).
OFFICIAL_SEQUENCER_HOSTS = frozenset({"sequencer.mainnet.chain.robinhood.com"})
# JSON-RPC methods that put a transaction on the wire (a node transport must refuse every one of them).
SEND_METHOD_PREFIXES = ("eth_sendRawTransaction", "eth_sendTransaction")

RFC1918_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
)


class NodeConfigError(Exception):
    """Configuration error for node read endpoints."""
    pass


class NodeStartupCheckFailed(Exception):
    """Startup self-check failure for node read endpoints."""
    pass


def is_rfc1918_ipv4(host: str) -> bool:
    """Return True if host is a valid RFC1918 private IPv4 address, False otherwise."""
    if not isinstance(host, str) or not host.strip():
        return False
    try:
        ip = ipaddress.ip_address(host.strip())
    except ValueError:
        return False
    if ip.version != 4:
        return False
    return any(ip in net for net in RFC1918_NETWORKS)


def _validate_url_syntax(url: str, what: str) -> urllib.parse.ParseResult:
    if not isinstance(url, str) or not url.isascii() or any(ord(c) <= 0x20 or ord(c) == 0x7F or c in "\\#?%@" for c in url):
        raise NodeConfigError(f"{what}: malformed url (control/whitespace/special characters)")
    try:
        u = urllib.parse.urlparse(url)
    except ValueError:
        raise NodeConfigError(f"{what}: malformed url") from None
    if u.username is not None or u.password is not None:
        raise NodeConfigError(f"{what}: userinfo not allowed")
    if u.path not in ("", "/") or u.params or u.query or u.fragment:
        raise NodeConfigError(f"{what}: path/query not allowed")
    if not u.hostname:
        raise NodeConfigError(f"{what}: missing hostname")
    return u


def validate_node_read_endpoints(
    http_url: Optional[str],
    ws_url: Optional[str],
    allow_host: Optional[str],
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """
    Validates paired node read endpoints:
    - Both http_url and ws_url must be provided or neither.
    - If provided, allow_host must be given, must be an RFC1918 private IPv4 address,
      and must exactly match the hostname of both URLs.
    - Plain http/ws is permitted ONLY for this private host. Public hosts enforce https/wss.
    Returns normalised (http_url, ws_url, allow_host).
    """
    has_http = http_url is not None and str(http_url).strip() != ""
    has_ws = ws_url is not None and str(ws_url).strip() != ""

    if has_http != has_ws:
        raise NodeConfigError("both --node-read-http and --node-read-ws must be provided together, or neither")

    if not has_http:
        if allow_host is not None and str(allow_host).strip() != "":
            raise NodeConfigError("--node-read-allow-host requires --node-read-http and --node-read-ws")
        return None, None, None

    assert http_url is not None and ws_url is not None
    http_raw = str(http_url).strip()
    ws_raw = str(ws_url).strip()

    if allow_host is None or not str(allow_host).strip():
        raise NodeConfigError("--node-read-allow-host is required when node read endpoints are configured")

    clean_allow_host = str(allow_host).strip()
    if not is_rfc1918_ipv4(clean_allow_host):
        raise NodeConfigError(
            f"--node-read-allow-host must be an RFC1918 private IPv4 address (got {clean_allow_host!r})"
        )

    u_http = _validate_url_syntax(http_raw, "--node-read-http")
    u_ws = _validate_url_syntax(ws_raw, "--node-read-ws")

    http_host = (u_http.hostname or "").lower()
    ws_host = (u_ws.hostname or "").lower()

    if http_host != clean_allow_host.lower():
        raise NodeConfigError(
            f"--node-read-http host {http_host!r} does not match --node-read-allow-host {clean_allow_host!r}"
        )
    if ws_host != clean_allow_host.lower():
        raise NodeConfigError(
            f"--node-read-ws host {ws_host!r} does not match --node-read-allow-host {clean_allow_host!r}"
        )

    # Scheme validation: plain http/ws is allowed ONLY for the verified RFC1918 allow_host
    if u_http.scheme not in ("http", "https"):
        raise NodeConfigError(f"--node-read-http scheme must be http or https (got {u_http.scheme!r})")
    if u_ws.scheme not in ("ws", "wss"):
        raise NodeConfigError(f"--node-read-ws scheme must be ws or wss (got {u_ws.scheme!r})")

    try:
        port_http = u_http.port or (443 if u_http.scheme == "https" else 80)
        port_ws = u_ws.port or (443 if u_ws.scheme == "wss" else 80)
    except ValueError:
        raise NodeConfigError("node read url: malformed port") from None

    norm_http = f"{u_http.scheme}://{clean_allow_host}:{port_http}"
    norm_ws = f"{u_ws.scheme}://{clean_allow_host}:{port_ws}"
    return norm_http, norm_ws, clean_allow_host


def is_send_method(method: Any) -> bool:
    """True for every JSON-RPC method that broadcasts a transaction (eth_sendRawTransaction, ...Conditional, eth_sendTransaction)."""
    return isinstance(method, str) and method.startswith(SEND_METHOD_PREFIXES)


def assert_not_node_send_target(
    url: str,
    allow_host: Optional[str] = None,
    node_http_url: Optional[str] = None,
    node_ws_url: Optional[str] = None,
) -> None:
    """
    Safety assertion: a node URL or a private IP must NEVER become a sequencer send target, and a send target must be the
    official sequencer https host. Raises NodeConfigError otherwise.
    """
    try:
        u = urllib.parse.urlparse(url)
        host = (u.hostname or "").lower()
        scheme = (u.scheme or "").lower()
    except Exception:
        raise NodeConfigError("invalid sequencer URL") from None

    # Check 1: a private IP send target is forbidden
    if is_rfc1918_ipv4(host):
        raise NodeConfigError(f"sequencer send target cannot be an RFC1918 private IP (got {host})")

    # Check 2: the node allow-host can never be a send target
    if allow_host is not None and host == str(allow_host).strip().lower():
        raise NodeConfigError(f"sequencer send target cannot match node allow-host {allow_host}")

    # Check 3: neither can the host of a node URL (computed outside any try: this raise must never be swallowed)
    for nurl in (node_http_url, node_ws_url):
        if not nurl:
            continue
        try:
            nhost = (urllib.parse.urlparse(nurl).hostname or "").lower()
        except Exception:
            nhost = ""
        if nhost and host == nhost:
            raise NodeConfigError(f"sequencer send target cannot match node URL host {nhost}")

    # Check 4: positive allow-list -- https and the official sequencer host, nothing else
    if scheme != "https" or host not in OFFICIAL_SEQUENCER_HOSTS:
        raise NodeConfigError(f"sequencer send target must be https on an official sequencer host (got {scheme}://{host})")


def check_node_startup(
    node_reader: Any,
    official_reader: Any,
    max_lag_blocks: int = 3,
    expected_chain_id: int = CHAIN_ID,
) -> Tuple[int, int]:
    """
    Startup pre-flight check:
    1. Query node's eth_chainId -> must match expected_chain_id (4663).
    2. Query node's eth_blockNumber and official read RPC's eth_blockNumber.
    3. Abort if official_block - node_block > max_lag_blocks.
    Returns (node_block, official_block).
    """
    # 1. Chain ID check
    cid_res = node_reader.call("eth_chainId", [])
    try:
        cid = int(cid_res, 16) if isinstance(cid_res, str) else int(cid_res)
    except (ValueError, TypeError) as exc:
        raise NodeStartupCheckFailed(f"node eth_chainId returned unparseable value: {cid_res!r}") from exc

    if cid != expected_chain_id:
        raise NodeStartupCheckFailed(f"node chainId mismatch: expected {expected_chain_id}, got {cid}")

    # 2. Block numbers
    nb_res = node_reader.call("eth_blockNumber", [])
    try:
        node_block = int(nb_res, 16) if isinstance(nb_res, str) else int(nb_res)
    except (ValueError, TypeError) as exc:
        raise NodeStartupCheckFailed(f"node eth_blockNumber returned unparseable value: {nb_res!r}") from exc

    ob_res = official_reader.call("eth_blockNumber", [])
    try:
        official_block = int(ob_res, 16) if isinstance(ob_res, str) else int(ob_res)
    except (ValueError, TypeError) as exc:
        raise NodeStartupCheckFailed(f"official RPC eth_blockNumber returned unparseable value: {ob_res!r}") from exc

    lag = official_block - node_block
    if lag > max_lag_blocks:
        raise NodeStartupCheckFailed(
            f"node is lagging behind official RPC: node_block={node_block}, official_block={official_block}, "
            f"lag={lag} > max_lag={max_lag_blocks}"
        )
    return node_block, official_block
