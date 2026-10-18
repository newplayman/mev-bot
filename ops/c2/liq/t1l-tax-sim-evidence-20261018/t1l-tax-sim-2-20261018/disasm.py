#!/usr/bin/env python3
"""EVM Bytecode Disassembler and CFG Analyzer for Token Analysis.

Standard library only. Handles full EVM opcode set including PUSH0..PUSH32.
"""
from __future__ import annotations

import collections
import hashlib
import json
import sys
from pathlib import Path

# Pure Python keccak256 implementation (standard EVM SHA3)
_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_ROT = [
    [0, 36, 3, 41, 18],
    [1, 44, 10, 45, 2],
    [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56],
    [27, 20, 39, 8, 14],
]
_M = (1 << 64) - 1


def _f(s):
    for rc in _RC:
        c = [s[x][0] ^ s[x][1] ^ s[x][2] ^ s[x][3] ^ s[x][4] for x in range(5)]
        d = [c[(x - 1) % 5] ^ (((c[(x + 1) % 5] << 1) | (c[(x + 1) % 5] >> 63)) & _M) for x in range(5)]
        s = [[s[x][y] ^ d[x] for y in range(5)] for x in range(5)]
        b = [[0] * 5 for _ in range(5)]
        for x in range(5):
            for y in range(5):
                v, r = s[x][y], _ROT[x][y]
                b[y][(2 * x + 3 * y) % 5] = ((v << r) | (v >> (64 - r))) & _M if r else v
        s = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
        s[0][0] ^= rc
    return s


def keccak256(data: bytes) -> bytes:
    rate = 136
    p = bytearray(data) + b"\x01"
    while len(p) % rate:
        p += b"\x00"
    p[-1] |= 0x80
    s = [[0] * 5 for _ in range(5)]
    for off in range(0, len(p), rate):
        for i in range(rate // 8):
            s[i % 5][i // 5] ^= int.from_bytes(p[off + 8 * i: off + 8 * i + 8], "little")
        s = _f(s)
    out = b"".join(s[i % 5][i // 5].to_bytes(8, "little") for i in range(4))
    return out[:32]


# EVM opcode table
OPCODES: dict[int, str] = {
    0x00: "STOP",
    0x01: "ADD",
    0x02: "MUL",
    0x03: "SUB",
    0x04: "DIV",
    0x05: "SDIV",
    0x06: "MOD",
    0x07: "SMOD",
    0x08: "ADDMOD",
    0x09: "MULMOD",
    0x0a: "EXP",
    0x0b: "SIGNEXTEND",
    0x10: "LT",
    0x11: "GT",
    0x12: "SLT",
    0x13: "SGT",
    0x14: "EQ",
    0x15: "ISZERO",
    0x16: "AND",
    0x17: "OR",
    0x18: "XOR",
    0x19: "NOT",
    0x1a: "BYTE",
    0x1b: "SHL",
    0x1c: "SHR",
    0x1d: "SAR",
    0x20: "KECCAK256",
    0x30: "ADDRESS",
    0x31: "BALANCE",
    0x32: "ORIGIN",
    0x33: "CALLER",
    0x34: "CALLVALUE",
    0x35: "CALLDATALOAD",
    0x36: "CALLDATASIZE",
    0x37: "CALLDATACOPY",
    0x38: "CODESIZE",
    0x39: "CODECOPY",
    0x3a: "GASPRICE",
    0x3b: "EXTCODESIZE",
    0x3c: "EXTCODECOPY",
    0x3d: "RETURNDATASIZE",
    0x3e: "RETURNDATACOPY",
    0x3f: "EXTCODEHASH",
    0x40: "BLOCKHASH",
    0x41: "COINBASE",
    0x42: "TIMESTAMP",
    0x43: "NUMBER",
    0x44: "PREVRANDAO",
    0x45: "GASLIMIT",
    0x46: "CHAINID",
    0x47: "SELFBALANCE",
    0x48: "BASEFEE",
    0x49: "BLOBHASH",
    0x4a: "BLOBBASEFEE",
    0x50: "POP",
    0x51: "MLOAD",
    0x52: "MSTORE",
    0x53: "MSTORE8",
    0x54: "SLOAD",
    0x55: "SSTORE",
    0x56: "JUMP",
    0x57: "JUMPI",
    0x58: "PC",
    0x59: "MSIZE",
    0x5a: "GAS",
    0x5b: "JUMPDEST",
    0x5c: "TLOAD",
    0x5d: "TSTORE",
    0x5e: "MCOPY",
    0x5f: "PUSH0",
}

for _i in range(1, 33):
    OPCODES[0x5f + _i] = f"PUSH{_i}"
for _i in range(1, 17):
    OPCODES[0x7f + _i] = f"DUP{_i}"
for _i in range(1, 17):
    OPCODES[0x8f + _i] = f"SWAP{_i}"
for _i in range(5):
    OPCODES[0xa0 + _i] = f"LOG{_i}"

OPCODES[0xf0] = "CREATE"
OPCODES[0xf1] = "CALL"
OPCODES[0xf2] = "CALLCODE"
OPCODES[0xf3] = "RETURN"
OPCODES[0xf4] = "DELEGATECALL"
OPCODES[0xf5] = "CREATE2"
OPCODES[0xfa] = "STATICCALL"
OPCODES[0xfd] = "REVERT"
OPCODES[0xfe] = "INVALID"
OPCODES[0xff] = "SELFDESTRUCT"


def disassemble(code_bytes: bytes) -> list[dict]:
    """Disassemble raw EVM bytecode into a list of instruction records.

    Treats PUSH operand bytes as data (never decodes them as opcodes).
    """
    instructions = []
    pc = 0
    n = len(code_bytes)
    while pc < n:
        cur_pc = pc
        op = code_bytes[pc]
        pc += 1
        mnemonic = OPCODES.get(op, "INVALID")
        operand = None
        if 0x60 <= op <= 0x7f:
            push_len = op - 0x5f
            val = code_bytes[pc: pc + push_len]
            pc += len(val)
            operand = "0x" + val.hex()
        instructions.append({
            "pc": cur_pc,
            "op": op,
            "mnemonic": mnemonic,
            "operand": operand,
            "length": pc - cur_pc,
        })
    return instructions


def format_instruction(instr: dict) -> str:
    """Format single instruction per specification:

    <pc_decimal>  <PC_HEX>  <MNEMONIC>  [<push_operand_hex>]
    """
    pc = instr["pc"]
    m = instr["mnemonic"]
    op = instr["operand"]
    if op is not None:
        return f"{pc}  0x{pc:02x}  {m}  {op}"
    else:
        return f"{pc}  0x{pc:02x}  {m}"


def extract_selectors(instructions: list[dict]) -> dict[str, int]:
    """Extract selector -> jump destination (pc) mapping from dispatcher.

    Pattern: PUSH4 <selector> followed by EQ and PUSH <dest> + JUMPI.
    """
    table = {}
    valid_jumpdests = {inst["pc"] for inst in instructions if inst["mnemonic"] == "JUMPDEST"}
    n = len(instructions)
    for i in range(n):
        inst = instructions[i]
        if inst["mnemonic"] == "PUSH4" and inst["operand"]:
            sel = inst["operand"].lower()
            # Look ahead within next 8 instructions for EQ followed by JUMPI
            for j in range(i + 1, min(n, i + 8)):
                if instructions[j]["mnemonic"] == "EQ":
                    for k in range(j + 1, min(n, j + 5)):
                        if instructions[k]["mnemonic"] == "JUMPI":
                            prev = instructions[k - 1]
                            if prev["mnemonic"].startswith("PUSH") and prev["operand"]:
                                dest = int(prev["operand"], 16)
                                if dest in valid_jumpdests:
                                    table[sel] = dest
                            break
                    break
    return table


def build_reachable_slice(
    instructions: list[dict],
    start_pc: int | None,
) -> tuple[list[dict], list[int]]:
    """Walk control-flow graph forward from start_pc.

    Follows:
    - fallthrough to next instruction
    - JUMPI both ways
    - JUMP/JUMPI to destination that is a literal from immediately preceding PUSH
    Stops at STOP, RETURN, REVERT, INVALID, SELFDESTRUCT, or unresolved JUMP.
    """
    if start_pc is None:
        return [], []

    pc_to_idx = {inst["pc"]: i for i, inst in enumerate(instructions)}
    if start_pc not in pc_to_idx:
        return [], []

    valid_jumpdests = {inst["pc"] for inst in instructions if inst["mnemonic"] == "JUMPDEST"}
    terminal_ops = {"STOP", "RETURN", "REVERT", "INVALID", "SELFDESTRUCT"}

    visited_pcs: set[int] = set()
    unresolved_jumps: set[int] = set()
    queue = collections.deque([start_pc])

    while queue:
        cur_pc = queue.popleft()
        while cur_pc in pc_to_idx:
            if cur_pc in visited_pcs:
                break
            visited_pcs.add(cur_pc)
            idx = pc_to_idx[cur_pc]
            inst = instructions[idx]
            m = inst["mnemonic"]

            if m in terminal_ops:
                break
            elif m == "JUMP":
                prev = instructions[idx - 1] if idx > 0 else None
                if prev and prev["mnemonic"].startswith("PUSH") and prev["operand"]:
                    dest = int(prev["operand"], 16)
                    if dest in valid_jumpdests:
                        queue.append(dest)
                    else:
                        unresolved_jumps.add(cur_pc)
                else:
                    unresolved_jumps.add(cur_pc)
                break
            elif m == "JUMPI":
                next_pc = inst["pc"] + inst["length"]
                if next_pc in pc_to_idx:
                    queue.append(next_pc)
                prev = instructions[idx - 1] if idx > 0 else None
                if prev and prev["mnemonic"].startswith("PUSH") and prev["operand"]:
                    dest = int(prev["operand"], 16)
                    if dest in valid_jumpdests:
                        queue.append(dest)
                    else:
                        unresolved_jumps.add(cur_pc)
                else:
                    unresolved_jumps.add(cur_pc)
                break
            else:
                cur_pc = inst["pc"] + inst["length"]

    slice_instrs = [inst for inst in instructions if inst["pc"] in visited_pcs]
    return slice_instrs, sorted(list(unresolved_jumps))


def analyze_slice(
    slice_instrs: list[dict],
    total_contract_instructions: int,
    unresolved_jumps: list[int],
) -> dict:
    """Produce opcode inventory and numeric constants for a slice."""
    instr_count = len(slice_instrs)
    coverage_pct = round((instr_count / total_contract_instructions * 100), 2) if total_contract_instructions > 0 else 0.0

    opcode_counts: dict[str, int] = collections.defaultdict(int)
    key_opcodes: dict[str, list] = {
        "SSTORE": [],
        "SLOAD": [],
        "MUL": [],
        "DIV": [],
        "MOD": [],
        "SUB": [],
        "ADD": [],
        "EXP": [],
        "CALL": [],
        "STATICCALL": [],
        "DELEGATECALL": [],
        "LOG0": [],
        "LOG1": [],
        "LOG2": [],
        "LOG3": [],
        "LOG4": [],
        "REVERT": [],
    }

    numeric_constants: dict[int, dict] = {}

    for i, inst in enumerate(slice_instrs):
        m = inst["mnemonic"]
        opcode_counts[m] += 1
        pc = inst["pc"]

        if m in key_opcodes:
            if m in ("SLOAD", "SSTORE"):
                prev = slice_instrs[i - 1] if i > 0 else None
                if prev and prev["mnemonic"].startswith("PUSH") and prev["operand"]:
                    slot = prev["operand"]
                else:
                    slot = None
                key_opcodes[m].append({"pc": pc, "slot": slot})
            else:
                key_opcodes[m].append({"pc": pc})

        if m.startswith("PUSH") and inst["operand"]:
            val = int(inst["operand"], 16)
            if 1 <= val <= 100000:
                if val not in numeric_constants:
                    numeric_constants[val] = {
                        "value": val,
                        "hex": f"0x{val:x}",
                        "count": 0,
                        "pcs": [],
                    }
                numeric_constants[val]["count"] += 1
                numeric_constants[val]["pcs"].append(pc)

    sorted_constants = sorted(numeric_constants.values(), key=lambda x: x["value"])

    return {
        "instruction_count": instr_count,
        "total_instructions": total_contract_instructions,
        "coverage_pct": coverage_pct,
        "unresolved_jumps": unresolved_jumps,
        "opcode_counts": dict(opcode_counts),
        "key_opcodes": key_opcodes,
        "constants_1_to_100000": sorted_constants,
    }


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 disasm.py <runtime.hex> [<runtime.asm>]")
        sys.exit(1)
    hex_path = Path(sys.argv[1])
    hex_str = hex_path.read_text().strip()
    if hex_str.startswith("0x"):
        hex_str = hex_str[2:]
    code_bytes = bytes.fromhex(hex_str)
    instrs = disassemble(code_bytes)
    out_lines = [format_instruction(inst) for inst in instrs]
    out_text = "\n".join(out_lines) + ("\n" if out_lines else "")
    if len(sys.argv) >= 3:
        Path(sys.argv[2]).write_text(out_text)
    else:
        sys.stdout.write(out_text)


if __name__ == "__main__":
    main()
