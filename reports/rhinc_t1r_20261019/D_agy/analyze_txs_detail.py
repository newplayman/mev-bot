import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import d_rpc

th_399 = "0xdb7e4393d6579711a0af929ecde8dc1b08cd177522a58e019e70743c620e6403"
th_400 = "0x0c9c0d4f51d5d87a36344dddd4ab4276b6133b2280d51591f0516239c23a37f7"

USDG = "0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168".lower()
WWSNET = "0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA".lower()
WSNET = "0xb773ec2C326B7f98a5a83fc098825492F020a4c7".lower()
NET = "0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf".lower()
V3_POOL = "0x8315627976cab8bd937eb53d44d009e265d0e4dc".lower()
PAIR_V2 = "0x59F95461E68e0c77605299791E1449f175165B54".lower()
STAKING = "0xB078cc304A0B264C5F3680DC0488954ACcd02E87".lower()

names = {USDG: "USDG", WWSNET: "WWSNET", WSNET: "WSNET", NET: "NET", V3_POOL: "V3_POOL", PAIR_V2: "V2_PAIR", STAKING: "STAKING"}

def analyze(th, label):
    print("="*60)
    print("Analyzing %s: %s" % (label, th))
    rcpt = d_rpc.call("eth_getTransactionReceipt", [th], "rcpt_" + label)
    tx = d_rpc.call("eth_getTransactionByHash", [th], "tx_" + label)
    blk_num = int(tx["blockNumber"], 16)
    tx_idx = int(tx["transactionIndex"], 16)
    print("Block: %d, Index: %d" % (blk_num, tx_idx))
    print("From: %s, To: %s" % (tx["from"], tx["to"]))
    print("GasUsed: %d, Status: %d" % (int(rcpt["gasUsed"], 16), int(rcpt["status"], 16)))
    
    # Check sender and recipient code
    from_code = d_rpc.call("eth_getCode", [tx["from"], tx["blockNumber"]], "code_from_" + label)
    to_code = d_rpc.call("eth_getCode", [tx["to"], tx["blockNumber"]], "code_to_" + label)
    print("Sender code length: %d bytes (Is contract: %s)" % (len(from_code)//2 - 1, len(from_code) > 2))
    print("To code length: %d bytes (Is contract: %s)" % (len(to_code)//2 - 1, len(to_code) > 2))
    
    # decode transfers from logs
    balance_deltas = {} # address -> {token: delta}
    def add_delta(token, addr, delta):
        if addr not in balance_deltas:
            balance_deltas[addr] = {}
        balance_deltas[addr][token] = balance_deltas[addr].get(token, 0) + delta

    for i, log in enumerate(rcpt["logs"]):
        a = log["address"].lower()
        t = log["topics"]
        d = log["data"]
        name = names.get(a, a)
        if t and t[0].lower() == "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef":
            src = "0x" + t[1][-40:].lower()
            dst = "0x" + t[2][-40:].lower()
            val = int(d, 16)
            dec = 6 if a == USDG else (9 if a in (NET, WSNET) else 18)
            print("  Log #%d %s.Transfer: from %s to %s amount=%d (%.4f)" % (i, name, src, dst, val, val/(10**dec)))
            add_delta(name, src, -val)
            add_delta(name, dst, val)
        elif t and t[0].lower() == "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67":
            print("  Log #%d %s.Swap (V3)" % (i, name))
        elif t and t[0].lower() == "0xd78ad952246c8ee33b3ca01f29728775a563d3b40037206e2b98848f583c93":
            print("  Log #%d %s.Swap (V2)" % (i, name))
        else:
            print("  Log #%d on %s: topic0=%s" % (i, name, t[0] if t else None))
            
    print("\n--- Net Token Balance Changes in Tx ---")
    for addr, tokens in balance_deltas.items():
        changes = []
        for tok, d in tokens.items():
            if d != 0:
                changes.append("%s: %+d" % (tok, d))
        if changes:
            print("  %s (%s): %s" % (addr, names.get(addr, "User/Contract"), ", ".join(changes)))
            
    # trace call
    try:
        tr = d_rpc.call("debug_traceTransaction", [th, {"tracer": "callTracer"}], "trace_" + label)
        print("\n--- Call Trace Hierarchy ---")
        def print_call(call, depth=0):
            indent = "  " * depth
            typ = call.get("type", "CALL")
            cfrom = call.get("from", "")
            cto = call.get("to", "")
            cgas = call.get("gasUsed", "0x0")
            print("%s[%s] %s -> %s (gas: %d)" % (indent, typ, cfrom, cto, int(cgas, 16) if isinstance(cgas, str) and cgas.startswith("0x") else 0))
            for sub in call.get("calls", []):
                print_call(sub, depth + 1)
        print_call(tr)
    except Exception as e:
        print("Trace not available: %s" % e)

def main():
    analyze(th_399, "tx_in_89101399_idx14")
    analyze(th_400, "tx_in_89101400_idx10")

if __name__ == "__main__":
    main()
