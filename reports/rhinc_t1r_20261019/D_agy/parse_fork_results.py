import json, re, os

def parse():
    with open("reports/rhinc_t1r_20261019/D/fork_measurement_raw.json") as f:
        raw = json.load(f)

    parsed = {}
    for st in ["state_a", "state_b"]:
        parsed[st] = {}
        print("="*60)
        print("STATE: %s" % st)
        for amt in ["1000", "2000", "4000"]:
            data = raw[st][amt]
            out = data["stdout"]
            
            gas_m = re.search(r"\(gas:\s*(\d+)\)", out)
            gas = int(gas_m.group(1)) if gas_m else None
            
            # v2 swap out
            v2_swap_m = re.findall(r"0x59F95461E68e0c77605299791E1449f175165B54::swap\((\d+)", out)
            v2_out = int(v2_swap_m[-1]) if v2_swap_m else None
            
            # WWSNET unwrap: 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA::unwrap(1379337763467231013 [1.379e18])
            unwrap_m = re.findall(r"::unwrap\((\d+)", out)
            wws_amt = int(unwrap_m[-1]) if unwrap_m else None
            
            # unstake: 0xB078cc304A0B264C5F3680DC0488954ACcd02E87::unstake(..., 6121939724 [6.121e9])
            unstake_m = re.findall(r"::unstake\([^,]+,\s*(\d+)", out)
            ws_amt = int(unstake_m[-1]) if unstake_m else None
            
            borrow_raw = int(amt) * 1000000
            delta = v2_out - borrow_raw if v2_out is not None else None
            
            item = {
                "borrow_usdg": int(amt),
                "borrow_raw": borrow_raw,
                "exit_code": data["exit_code"],
                "gas_used": gas,
                "wwsnet_bought_raw": wws_amt,
                "wwsnet_bought_human": wws_amt / 1e18 if wws_amt else 0,
                "wsnet_received_raw": ws_amt,
                "wsnet_received_human": ws_amt / 1e9 if ws_amt else 0,
                "usdg_returned_raw": v2_out,
                "usdg_returned_human": v2_out / 1e6 if v2_out else 0,
                "net_delta_raw": delta,
                "net_delta_human": delta / 1e6 if delta else 0,
                "return_rate_pct": (v2_out / borrow_raw - 1) * 100 if v2_out else None
            }
            parsed[st][amt] = item
            
            print("Borrow %s USDG (%d raw):" % (amt, borrow_raw))
            print("  Exit code: %d" % data["exit_code"])
            print("  Gas used:  %d" % (gas if gas else 0))
            print("  WWSNET bought: %s (%.6f)" % (wws_amt, item["wwsnet_bought_human"]))
            print("  WSNET/NET:     %s (%.6f)" % (ws_amt, item["wsnet_received_human"]))
            print("  USDG returned: %s (%.6f)" % (v2_out, item["usdg_returned_human"]))
            print("  Net Delta:     %s (%.6f USDG)" % (delta, item["net_delta_human"]))
            print("  Return Rate:   %.2f%%" % item["return_rate_pct"])

    with open("reports/rhinc_t1r_20261019/D/fork_parsed_results.json", "w") as f:
        json.dump(parsed, f, indent=2)
    print("\nSaved parsed results to reports/rhinc_t1r_20261019/D/fork_parsed_results.json")

if __name__ == "__main__":
    parse()
