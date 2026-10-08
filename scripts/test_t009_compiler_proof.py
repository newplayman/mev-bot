import importlib.util
import json
from pathlib import Path

MODULE_PATH = Path(__file__).with_name('t009_compiler_proof.py')
spec = importlib.util.spec_from_file_location('t009_compiler_proof', MODULE_PATH)
proof = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proof)

def cbor_runtime(logic: bytes, digest: bytes, experimental: bool = False) -> bytes:
    # Valid Solidity auxdata map: ipfs multihash + solc version, optionally experimental flag.
    assert len(digest) == 34
    count = 3 if experimental else 2
    payload = bytes([0xa0 + count]) + b'\x64ipfs\x58\x22' + digest + b'\x64solc\x43\x00\x08\x10'
    if experimental:
        payload += b'\x6cexperimental' + b'\xf5'
    return logic + payload + len(payload).to_bytes(2, 'big')

def test_dynamic_cbor_lengths_and_metadata_changes_flip_result():
    a = cbor_runtime(b'logic', b'\x12\x20' + b'a'*32)
    b = cbor_runtime(b'logic', b'\x12\x20' + b'b'*32, experimental=True)
    result = proof.analyze(a, b)
    assert result['raw_cbor']['cbor_length_bytes'] != result['compiled_cbor']['cbor_length_bytes']
    assert result['raw_cbor']['logic_length_bytes'] == 5
    assert result['compiled_cbor']['logic_length_bytes'] == 5
    assert result['logic_bytes_equal'] is True
    assert result['cbor_ipfs_equal'] is False
    assert result['verdict'] == 'LOGIC_BYTES_IDENTICAL_CBOR_METADATA_DIFF'
    json.dumps(result)

def test_invalid_cbor_is_unknown_and_never_fixed_offset_sliced():
    malformed = b'logic' + b'\xa1\x64ipfs' + b'\x00\x02'
    parsed = proof.extract_auxdata(malformed)
    assert parsed['parse_status'] == 'Unknown'
    assert parsed['logic_length_bytes'] is None
    result = proof.analyze(malformed, b'logic other')
    assert result['cbor_parseable_both'] is False
    assert result['logic_bytes_equal'] is None
    assert result['verdict'] == 'BYTECODE_DIFF'

def test_empty_denominator_is_degenerate_and_excluded():
    result = proof.analyze(b'', b'abc')
    assert result['degenerate'] is True
    assert result['verdict'] == 'DEGENERATE'
    assert result['compared_bytes'] == 0

def test_metadata_field_change_changes_pointer_audit():
    equal = proof.diff_metadata({'settings': {'optimizer': {'runs': 200}}}, {'settings': {'optimizer': {'runs': 200}}})
    changed = proof.diff_metadata({'settings': {'optimizer': {'runs': 200}}}, {'settings': {'optimizer': {'runs': 201}}})
    assert equal['differing_pointer_count'] == 0
    assert changed['differing_pointer_count'] == 1
    assert changed['differences'][0]['pointer'] == '/settings/optimizer/runs'

def test_unsupported_solidity_auxdata_map_is_unknown():
    digest = b'\x12\x20' + b'x'*32
    payload = b'\xa3\x64ipfs\x58\x22' + digest + b'\x64solc\x43\x00\x08\x10' + b'\x65other\x01'
    code = b'logic' + payload + len(payload).to_bytes(2, 'big')
    parsed = proof.extract_auxdata(code)
    assert parsed['parse_status'] == 'Unknown'
    assert parsed['error'] == 'unsupported Solidity auxdata map shape'
