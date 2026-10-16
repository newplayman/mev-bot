import math
from Crypto.Hash import keccak

def keccak256(data: bytes) -> bytes:
    k = keccak.new(digest_bits=256)
    k.update(data)
    return k.digest()

def to_word_hex(val: int) -> str:
    return f"0x{val % (1 << 256):064x}"

def encode_pool_key(c0: str, c1: str, fee: int, tick_spacing: int, hooks: str) -> str:
    c0_bytes = bytes.fromhex(c0[2:].rjust(64, "0"))
    c1_bytes = bytes.fromhex(c1[2:].rjust(64, "0"))
    fee_bytes = fee.to_bytes(32, "big")
    ts_bytes = int(tick_spacing).to_bytes(32, "big", signed=True)
    hooks_bytes = bytes.fromhex(hooks[2:].rjust(64, "0"))
    raw = c0_bytes + c1_bytes + fee_bytes + ts_bytes + hooks_bytes
    return "0x" + keccak256(raw).hex()

def slot_base(pool_id: str) -> int:
    pool_bytes = bytes.fromhex(pool_id[2:])
    slot6_bytes = (6).to_bytes(32, "big")
    return int.from_bytes(keccak256(pool_bytes + slot6_bytes), "big")

def decode_slot0(value_hex: str):
    packed = int(value_hex, 16)
    sqrt_price = packed & ((1 << 160) - 1)
    tick_word = (packed >> 160) & ((1 << 24) - 1)
    tick = tick_word - (1 << 24) if tick_word & (1 << 23) else tick_word
    protocol_fee = (packed >> 184) & ((1 << 24) - 1)
    lp_fee = (packed >> 208) & ((1 << 24) - 1)
    return {
        "sqrt_price_x96": sqrt_price,
        "tick": tick,
        "protocol_fee": protocol_fee,
        "lp_fee": lp_fee
    }

def tick_bitmap_slot(base_slot: int, word_pos: int) -> int:
    mapping_slot = (base_slot + 5) % (1 << 256)
    word_bytes = int(word_pos).to_bytes(32, "big", signed=True)
    slot_bytes = mapping_slot.to_bytes(32, "big")
    return int.from_bytes(keccak256(word_bytes + slot_bytes), "big")

def tick_info_slot(base_slot: int, tick: int) -> int:
    mapping_slot = (base_slot + 4) % (1 << 256)
    tick_bytes = int(tick).to_bytes(32, "big", signed=True)
    slot_bytes = mapping_slot.to_bytes(32, "big")
    return int.from_bytes(keccak256(tick_bytes + slot_bytes), "big")

def decode_tick_info(value_hex: str):
    packed = int(value_hex, 16)
    liq_gross = packed & ((1 << 128) - 1)
    net_word = (packed >> 128) & ((1 << 128) - 1)
    liq_net = net_word - (1 << 128) if net_word & (1 << 127) else net_word
    return {
        "liquidityGross": liq_gross,
        "liquidityNet": liq_net
    }

def extsload_data(slot_int: int) -> str:
    selector = "1e2eaeaf"  # keccak256(b"extsload(bytes32)")[:4]
    slot_hex = f"{slot_int % (1 << 256):064x}"
    return "0x" + selector + slot_hex

def check_tick_math_consistency(sqrt_price_x96: int, tick: int) -> dict:
    if sqrt_price_x96 <= 0:
        return {"consistent": False, "reason": "sqrt_price_x96 <= 0"}
    # ratio = sqrt_price_x96 / 2^96
    # log1.0001(ratio^2) = 2 * ln(ratio) / ln(1.0001)
    try:
        ratio = sqrt_price_x96 / (2 ** 96)
        computed_tick = math.floor(math.log(ratio) / math.log(math.sqrt(1.0001)))
        diff = abs(computed_tick - tick)
        is_consistent = (diff <= 1)
        return {
            "consistent": is_consistent,
            "decoded_tick": tick,
            "approx_tick_from_sqrt_price": computed_tick,
            "tick_diff": diff
        }
    except Exception as e:
        return {"consistent": False, "reason": str(e)}
