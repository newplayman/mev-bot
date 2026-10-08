import hashlib
import json
from pathlib import Path

import pytest
from Crypto.Hash import keccak as crypto_keccak

from tools.chain_census.keccak256_fallback import keccak256, keccak256_hex
from tools.chain_census import t009_native_proof_validator as validator


REFERENCE_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/"
    "ops/t2/census/T009_uniswapx_weth_sources/primary_proxy_implementation_capture.json"
)
REFERENCE_SHA256 = "2b140ed3cd150652fa186b1c6a0a1703d6081374c4a828354880b515c668e9ef"


def _oracle(data):
    digest = crypto_keccak.new(digest_bits=256)
    digest.update(data)
    return digest.digest()


@pytest.mark.parametrize("size", [0, 1, 3, 135, 136, 137, 271, 272, 273, 1000, 4097])
def test_python_keccak_matches_crypto_oracle_across_rate_and_multiblock(size):
    data = bytes((i * 37 + 11) & 0xFF for i in range(size))
    assert keccak256(data) == _oracle(data)


def test_empty_keccak_is_not_fips_sha3_empty():
    expected_keccak = "0xc5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    assert keccak256_hex(b"") == expected_keccak
    assert expected_keccak != hashlib.sha3_256(b"").hexdigest()


def test_public_abc_keccak_vector():
    assert keccak256_hex(b"abc") == "0x4e03657aea45a94fc7d47ba826c8d667c0d1e6e33a64a036ec44f58fa12d6c45"


def test_original_proxy_and_implementation_bytecode_match_crypto_oracle():
    assert hashlib.sha256(REFERENCE_PATH.read_bytes()).hexdigest() == REFERENCE_SHA256
    artifact = json.loads(REFERENCE_PATH.read_text())
    code_by_address = {}
    for call in artifact["calls"]:
        request = call["request"]
        if request["method"] != "eth_getCode":
            continue
        response = call["response"]
        assert request["id"] == response["id"]
        code_by_address[request["params"][0].lower()] = bytes.fromhex(response["result"][2:])
    assert len(code_by_address) == 2
    for code in code_by_address.values():
        assert keccak256(code) == _oracle(code)


def test_validator_fallback_computes_reference_identities_without_crypto_backend(monkeypatch):
    assert hashlib.sha256(REFERENCE_PATH.read_bytes()).hexdigest() == REFERENCE_SHA256
    artifact = json.loads(REFERENCE_PATH.read_text())
    expected = {
        validator.EXPECTED_PROXY_ADDRESS: validator.EXPECTED_PROXY_CODEHASH,
        validator.EXPECTED_IMPL_ADDRESS: validator.EXPECTED_IMPL_CODEHASH,
    }
    monkeypatch.setattr(validator, "_keccak", None)
    for call in artifact["calls"]:
        request = call["request"]
        if request["method"] == "eth_getCode":
            address = request["params"][0].lower()
            assert validator._keccak_hex(call["response"]["result"]) == expected[address]
    assert validator.keccak_backend_name() == "python_keccak_f1600_fallback"


def test_nonbytes_input_is_rejected():
    with pytest.raises(TypeError, match="expects bytes"):
        keccak256("abc")
