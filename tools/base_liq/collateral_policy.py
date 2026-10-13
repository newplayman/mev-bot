"""Shared collateral issuer exceptions for the C112 S0 and S1 gates.

Only exact Base token addresses are listed here. Symbols and issuer strings from
runtime input are never used to grant the upgradeable-proxy exception.
"""
from __future__ import annotations

ISSUER_PROXY_ALLOWLIST = {
    "0x2ae3f1ec7f1f5012cfeab0185bfc7aa3cf0dec22": {
        "address": "0x2Ae3F1Ec7F1F5012CFEab0185bfc7aa3cf0DEc22",
        "symbol": "cbETH",
        "issuer": "Coinbase",
        "basis": (
            "Registry issuer=Coinbase and upgradeable_proxy=true; Coinbase identifies "
            "the Base cbETH address at https://help.coinbase.com/en/coinbase/getting-started/crypto-education/glossary/contract-address "
            "and https://www.coinbase.com/price/coinbase-wrapped-staked-eth; PROPOSAL §10."
        ),
        "exemptions": ["upgradeable_proxy", "pausable_or_blacklist"],
    },
    "0xc1cba3fcea344f92d9239c08c0568f6f2f0ee452": {
        "address": "0xc1CBa3fCea344f92D9239c08C0568f6F2F0ee452",
        "symbol": "wstETH",
        "issuer": "Lido",
        "basis": (
            "Registry issuer=Lido and upgradeable_proxy=true; Lido Base deployments list "
            "this WstETH ERC20Bridged address as a proxy at "
            "https://docs.lido.fi/deployed-contracts/; PROPOSAL §10."
        ),
        "exemptions": ["upgradeable_proxy", "pausable_or_blacklist"],
    },
    "0xcbb7c0000ab88b473b1f5afd9ef808440eed33bf": {
        "address": "0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf",
        "symbol": "cbBTC",
        "issuer": "Coinbase",
        "basis": (
            "Registry issuer=Coinbase and upgradeable_proxy=true; Coinbase cbBTC page "
            "lists the Base contract at https://www.coinbase.com/cbbtc; PROPOSAL §§10, 12."
        ),
        "exemptions": ["upgradeable_proxy", "pausable_or_blacklist"],
    },
    "0x04c0599ae5a44757c0af6f9ec3b93da8976c150a": {
        "address": "0x04C0599Ae5A44757c0af6F9eC3b93da8976c150A",
        "symbol": "weETH",
        "issuer": "ether.fi",
        "basis": (
            "Registry issuer=ether.fi and upgradeable_proxy=true; ether.fi Deployed Contracts "
            "cross-chain table lists this exact Base weETH address at "
            "https://etherfi.gitbook.io/etherfi/developers/contracts-and-integrations/deployed-contracts; "
            "ether.fi describes weETH as its non-rebasing wrapper in "
            "https://github.com/etherfi-protocol/smart-contracts/blob/master/README.md; PROPOSAL §12."
        ),
        "exemptions": ["upgradeable_proxy", "pausable_or_blacklist"],
    },
}


def is_explicit_issuer_proxy_allowlisted(collateral_address: object) -> bool:
    """Return true only for an exact allowlisted address, case-insensitively."""
    if not isinstance(collateral_address, str):
        return False
    return collateral_address.lower() in ISSUER_PROXY_ALLOWLIST


def upgradeable_proxy_allowed(policy: dict, collateral_address: object) -> bool:
    """Accept a known non-proxy, or a proxy whose exact token address is listed."""
    value = policy.get("upgradeable_proxy")
    return value is False or (
        value is True and is_explicit_issuer_proxy_allowlisted(collateral_address)
    )


def pausable_allowed(policy: dict, collateral_address: object) -> bool:
    """Accept explicit non-pausable evidence, or true only for a listed address."""
    value = policy.get("pausable_or_blacklist")
    return value is False or (
        value is True and is_explicit_issuer_proxy_allowlisted(collateral_address)
    )
