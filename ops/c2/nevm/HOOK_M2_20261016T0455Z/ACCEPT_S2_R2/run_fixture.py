import json, os, hashlib

# Construct persistent validation fixture:
# 1. PUSH32 with 0xf4, 0x55, 0x54 inside 32-byte immediate (0x7f + 32 bytes)
imm = bytearray(32)
imm[2] = 0xf4 # embedded f4
imm[4] = 0x55 # embedded 55
imm[6] = 0x54 # embedded 54
push32_part = bytes([0x7f]) + bytes(imm) # 33 bytes: PC 0..32

# 2. PUSH0 (0x5f)
push0_part = bytes([0x5f]) # 1 byte: PC 33

# 3. Real SLOAD (0x54) at PC 34
sload_part = bytes([0x54]) # PC 34

# 4. Real SSTORE (0x55) at PC 35
sstore_part = bytes([0x55]) # PC 35

# 5. Real DELEGATECALL (0xf4) at PC 36
delcall_part = bytes([0xf4]) # PC 36

# 6. STOP (0x00) at PC 37
stop_part = bytes([0x00]) # PC 37

exec_code = push32_part + push0_part + sload_part + sstore_part + delcall_part + stop_part

# 7. Solidity CBOR metadata:
cbor_body = bytearray(b'\xa2\x64ipfs\x58\x22')
cbor_body += bytes([0xf4, 0x55, 0x54])
cbor_len = len(cbor_body)
cbor_meta = bytes(cbor_body) + cbor_len.to_bytes(2, 'big')

full_fixture_bytecode = exec_code + cbor_meta

# Disassemble with opcode parser
def parse_evm(code_bytes):
    n = len(code_bytes)
    cbor_len = int.from_bytes(code_bytes[-2:], 'big') if n >= 2 else 0
    meta_start = n - 2 - cbor_len if 2 <= cbor_len + 2 <= n and code_bytes[n - 2 - cbor_len] in (0xa1, 0xa2, 0xa3) else n

    pc = 0
    delcalls = []
    sstores = []
    sloads = []
    while pc < meta_start:
        op = code_bytes[pc]
        op_pc = pc
        if op == 0x5f:
            pc += 1
        elif 0x60 <= op <= 0x7f:
            push_len = op - 0x60 + 1
            pc += 1 + push_len
        else:
            if op == 0xf4:
                delcalls.append(op_pc)
            elif op == 0x55:
                sstores.append(op_pc)
            elif op == 0x54:
                sloads.append(op_pc)
            pc += 1
    return {
        'total_len': n,
        'exec_len': meta_start,
        'cbor_len': cbor_len,
        'delcalls': delcalls,
        'sstores': sstores,
        'sloads': sloads
    }

parsed = parse_evm(full_fixture_bytecode)

old_raw_f4 = full_fixture_bytecode.count(b'\xf4')
old_raw_55 = full_fixture_bytecode.count(b'\x55')
old_raw_54 = full_fixture_bytecode.count(b'\x54')

fixture_data = {
    'description': 'Fixture validating that EVM opcode parser correctly ignores PUSH32 immediates and Solidity CBOR metadata containing 0xf4, 0x55, 0x54',
    'bytecode_hex': '0x' + full_fixture_bytecode.hex(),
    'bytecode_sha256': hashlib.sha256(full_fixture_bytecode).hexdigest(),
    'old_method_raw_counts': {
        'f4_delegatecall_count': old_raw_f4,
        '55_sstore_count': old_raw_55,
        '54_sload_count': old_raw_54,
        'notes': 'Old raw byte search yielded 2 false positives for each opcode'
    },
    'new_method_opcode_results': {
        'total_size_bytes': parsed['total_len'],
        'executable_size_bytes': parsed['exec_len'],
        'cbor_metadata_size_bytes': parsed['cbor_len'],
        'delegatecall_pcs': parsed['delcalls'],
        'sstore_pcs': parsed['sstores'],
        'sload_pcs': parsed['sloads'],
        'validation_passed': (parsed['delcalls'] == [36] and parsed['sstores'] == [35] and parsed['sloads'] == [34])
    }
}

fixture_file = '/data2/c2-nevm-hook-m2-20261016T0455Z/S2/r2/fixture_opcode_validation.json'
with open(fixture_file, 'w') as f:
    json.dump(fixture_data, f, indent=2)

print('Fixture test executed successfully. Validation passed:', fixture_data['new_method_opcode_results']['validation_passed'])
