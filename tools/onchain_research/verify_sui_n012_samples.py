#!/usr/bin/env python3
"""Recheck three prior SUI cycle claims directly against immutable raw pages."""
import argparse
import collections
import gzip
import hashlib
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from nevm_sui_strict_n012 import dex_swap, directional_unverified_swap  # noqa: E402

SAMPLES = [
    {"digest": "53JFCDQo8M8oWaBzakbqoPha4SdVVBkHg4Cz4Sv5bNk9", "sn": 331738017,
     "sender": "0x98391d8f43736152b61caaa38b615621095d7595f34ae6de18d507996da8748e",
     "deltas": {"0x0000000000000000000000000000000000000000000000000000000000000002::sui::SUI": -1559454,
                "0xdba34672e30cb065b1f93e3ab55318768fd6fef66c15942c9f7cb846e2f900e7::usdc::USDC": 2391},
     "expected_gzip_sha256": "23500c811b7ff624d75419c9211ee1c0cb1fafb7ca9d02912c6bcb8bb1e32c77", "expected_directional": 0},
    {"digest": "J3UTBodsqq6P8ckZcCNqbVNv7QX6DuxjW4fr8v5uPPy6", "sn": 331738585,
     "sender": "0x57f118d56fe158c8bd5966fd87eb106545fd5628528af42f6a05eebdf9aa3380",
     "deltas": {"0x0000000000000000000000000000000000000000000000000000000000000002::sui::SUI": 216777},
     "expected_gzip_sha256": "8b1e6f165fe5c79ad05de4dc881ba8156d942fa2879f6f0d61d338fb309ea3f1", "expected_directional": 2},
    {"digest": "c35zWefXCCg6XTm4oS5nxwbxbzwAqRSbftGHDF1iXfe", "sn": 331738776,
     "sender": "0x98391d8f43736152b61caaa38b615621095d7595f34ae6de18d507996da8748e",
     "deltas": {"0x0000000000000000000000000000000000000000000000000000000000000002::sui::SUI": -583888,
                "0xdba34672e30cb065b1f93e3ab55318768fd6fef66c15942c9f7cb846e2f900e7::usdc::USDC": 58596},
     "expected_gzip_sha256": "b85a8830ca989f69081bc83dd76ff69c20a8cfed8b5dd7581d8742c06f12ee69", "expected_directional": 0},
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=pathlib.Path, required=True)
    ap.add_argument("--output", type=pathlib.Path, required=True)
    args = ap.parse_args()
    results = []
    for sample in SAMPLES:
        path = args.root / "raw_pages" / f"checkpoint_{sample['sn']}_page_0.json.gz"
        if not path.exists():
            path = args.root.parent / "raw_checkpoints" / f"checkpoint_{sample['sn']}.json.gz"
        raw_gzip_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        assert raw_gzip_sha == sample["expected_gzip_sha256"], (sample["digest"], raw_gzip_sha)
        with gzip.open(path, "rt", encoding="utf-8") as f:
            doc = json.load(f)
        tx = next(t for t in doc["data"]["checkpoint"]["transactions"]["nodes"] if t["digest"] == sample["digest"])
        sender = tx["sender"]["address"]
        assert sender == sample["sender"]
        deltas = collections.defaultdict(int)
        for bc in tx["effects"]["balanceChangesJson"]:
            if bc["address"] == sender:
                deltas[bc["coinType"]] += int(bc["amount"])
        assert dict(deltas) == sample["deltas"]
        calls = [c["moveCall"] for c in tx["transactionJson"]["kind"]["programmableTransaction"]["commands"] if "moveCall" in c]
        accepted = [dex_swap(c) for c in calls if dex_swap(c)]
        possible = [directional_unverified_swap(c) for c in calls if directional_unverified_swap(c)]
        helpers = [c for c in calls if "repay" in c["function"].lower() or "flash" in c["function"].lower() or c["function"] == "swap_pay_amount"]
        assert not accepted, (sample["digest"], "unexpected known DEX primitive")
        assert len(possible) == sample["expected_directional"], (sample["digest"], possible)
        assert helpers, (sample["digest"], "expected helper negative control missing")
        if sample["digest"] == "J3UTBodsqq6P8ckZcCNqbVNv7QX6DuxjW4fr8v5uPPy6":
            sudeng = "0x8993129d72e733985f7f1a00396cbd055bad6f817fee36576ce483c8bbb8b87b::sudeng::SUDENG"
            cert = "0x549e8b69270defbfafd4f94e17ec44cdbdd99820b33bda2278dea3b9a32d3f55::cert::CERT"
            sui = "0x0000000000000000000000000000000000000000000000000000000000000002::sui::SUI"
            assert possible == [(sudeng, cert), (cert, sui)]
            assert sui not in [pair[0] for pair in possible], "positive SUI endpoint lacks a preceding SUI input edge"
            assert deltas.get(cert, 0) == 0, "intermediate CERT net must be exact zero in sender balanceChanges"
        # No sample meets the strict known-package cycle definition. Directional calls
        # that form a route under unverified package IDs remain UNKNOWN, never counted.
        results.append({"digest": sample["digest"], "checkpoint": sample["sn"], "sender": sender,
                        "sender_deltas_raw": {k: str(v) for k, v in sorted(deltas.items())},
                        "exact_intermediate_dust_test": "CERT=0 exact for sample2; all three have no accepted known-package closed path; unknown routes retained UNKNOWN",
                        "known_dex_primitives": len(accepted), "unverified_directional_primitives": len(possible),
                        "helper_negative_control_count": len(helpers), "helper_functions": [c["function"] for c in helpers],
                        "raw_page": path.name, "raw_gzip_sha256": raw_gzip_sha,
                        "suiscan_url": f"https://suiscan.xyz/mainnet/tx/{sample['digest']}"})
    # Explicit helper exclusion assertion: the helper-only name never passes DEX primitive gate.
    helper = {"package": "0xf0a7f93973fbbe0cc82de47109b7dfd41a17b48a1361638fac36111fc4c0cbd8",
              "module": "w", "function": "cetus_repay_flash_swap",
              "typeArguments": ["0xdba34672e30cb065b1f93e3ab55318768fd6fef66c15942c9f7cb846e2f900e7::usdc::USDC",
                                 "0x0000000000000000000000000000000000000000000000000000000000000002::sui::SUI"]}
    assert dex_swap(helper) is None
    report = {"assertions": "PASS", "samples": results,
              "helper_negative_control": {"function": helper["function"], "counted_as_dex": False}}
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"assertions": "PASS", "sample_count": len(results),
                      "known_dex_positive_examples": sum(x["known_dex_primitives"] for x in results),
                      "helper_negative_control": "PASS", "output": str(args.output)}, indent=2))


if __name__ == "__main__":
    main()
