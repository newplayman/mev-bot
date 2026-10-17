"""Shared frozen-R2 signing dictionary and single-submit transport."""
from __future__ import annotations

import http.client
import urllib.parse
from typing import Any, Callable

from eth_utils import to_checksum_address


def _checksum(value: str, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(label)
    try:
        canonical = to_checksum_address(value)
    except Exception:
        raise ValueError(label) from None
    if canonical != value:
        raise ValueError(label)
    return canonical


def build_signing_dict(*, chain_id: int, from_address: str, nonce: int, to_address: str,
                       value_wei: int, calldata: str, gas_limit: int,
                       max_fee_per_gas_wei: int, priority_fee_per_gas_wei: int = 0) -> dict[str, Any]:
    """Validate runtime identities then return the one transaction shape used everywhere."""
    _checksum(from_address, "FROM_NOT_EIP55")
    checked_to = _checksum(to_address, "TO_NOT_EIP55")
    if (type(chain_id) is not int or chain_id <= 0 or type(nonce) is not int or nonce < 0
            or type(value_wei) is not int or value_wei != 0 or type(gas_limit) is not int or gas_limit <= 0
            or type(max_fee_per_gas_wei) is not int or max_fee_per_gas_wei <= 0
            or type(priority_fee_per_gas_wei) is not int or priority_fee_per_gas_wei < 0
            or not isinstance(calldata, str) or not calldata.startswith("0x")):
        raise ValueError("SIGNING_FIELDS_INVALID")
    return {
        "type": 2,
        "chainId": chain_id,
        "nonce": nonce,
        "to": checked_to,
        "value": value_wei,
        "data": calldata,
        "gas": gas_limit,
        "maxFeePerGas": max_fee_per_gas_wei,
        "maxPriorityFeePerGas": priority_fee_per_gas_wei,
    }


def official_submit_post(r2_sender: Any, url: str, body: bytes, headers: dict[str, str]) -> bytes:
    """One HTTPS POST to the frozen official host; redirects and retries are disabled."""
    if url != r2_sender.OFFICIAL_URL or headers.get("User-Agent") != r2_sender.USER_AGENT:
        raise RuntimeError("OFFICIAL_SUBMIT_ROUTE_OR_AGENT_MISMATCH")
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname != "rpc.mainnet.chain.robinhood.com"
            or parsed.port not in (None, 443) or parsed.username is not None or parsed.password is not None
            or parsed.fragment):
        raise RuntimeError("OFFICIAL_SUBMIT_URL_REJECTED")
    connection = http.client.HTTPSConnection(parsed.hostname, port=parsed.port or 443, timeout=8.0)
    try:
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        connection.request("POST", target, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read(2 * 1024 * 1024 + 1)
        if response.status != 200 or len(raw) > 2 * 1024 * 1024:
            raise RuntimeError("OFFICIAL_SUBMIT_STATUS_OR_SIZE_UNKNOWN_NO_RETRY")
        return raw
    except Exception:
        raise RuntimeError("OFFICIAL_SUBMIT_TRANSPORT_UNKNOWN_NO_RETRY") from None
    finally:
        connection.close()


class R2Submitter:
    """Use the frozen audited SubmitTransport for production and injected tests."""
    def __init__(self, r2_sender: Any, post: Callable[[str, bytes, dict[str, str]], bytes] | None = None):
        self.r2_sender = r2_sender
        self.post = post
        self.calls = 0
        self.last_metadata: dict[str, Any] | None = None
        self._transport = r2_sender.SubmitTransport(post=self._post if post is not None else None)

    def _post(self, url: str, body: bytes, headers: dict[str, str]) -> bytes:
        if self.post is None:
            raise RuntimeError("INJECTED_POST_MISSING")
        if headers.get("User-Agent") != self.r2_sender.USER_AGENT:
            raise RuntimeError("FROZEN_USER_AGENT_MISMATCH")
        self.last_metadata = {"url": url, "user_agent": headers.get("User-Agent"), "request_bytes": len(body)}
        return self.post(url, body, headers)

    def submit_once(self, raw_transaction: bytes) -> str:
        self.calls += 1
        try:
            return self._transport.submit_once(raw_transaction)
        except self.r2_sender.Stop:
            raise RuntimeError("R2_SUBMIT_UNKNOWN_NO_RETRY") from None
        except Exception:
            raise RuntimeError("R2_SUBMIT_UNKNOWN_NO_RETRY") from None
