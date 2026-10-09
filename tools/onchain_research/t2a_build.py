#!/usr/bin/env python3
"""T2a builder: merge DefiLlama DEX volumes, per-chain cross-check (if available),
RPC probe results and cited facts into docs/onchain-research/20261009/.

Usage: python3 t2a_build.py <raw_dir> <out_dir>
Facts not found in a cited source are UNKNOWN. AMM types marked "(name)" are inferred
from the DEX name only and are not verified against docs.
"""
import json
import os
import sys

RAW = sys.argv[1]
OUT = sys.argv[2]
T2A = os.path.dirname(RAW)  # .../20261009/T2a
os.makedirs(OUT, exist_ok=True)

SATURATED = {"Ethereum", "BSC", "Base", "Arbitrum", "Polygon", "OP Mainnet", "Avalanche"}
DLL_CHAINS = "https://api.llama.fi/v2/chains"
DLL_OVERVIEW = "https://api.llama.fi/overview/dexs?excludeTotalDataChart=true&excludeTotalDataChartBreakdown=true"
CHAINLIST = "https://chainlist.org/rpcs.json"

# name -> slug in DefiLlama breakdown (verified against dexs_overview.json keys)
SLUG = {"Robinhood Chain": "robinhood", "Monad": "monad", "Hyperliquid L1": "hyperliquid",
        "Plasma": "plasma", "Arc": "arc", "Tempo": "tempo", "Katana": "katana", "Sonic": "sonic",
        "Mantle": "mantle", "Unichain": "unichain", "Ink": "ink", "World Chain": "wc",
        "Plume Mainnet": "plume_mainnet", "ApeChain": "apechain", "Dexalot": "dexalot",
        "Doma": "doma", "Gnosis": "xdai", "Hedera": "hedera", "Cronos": "cronos", "ADI": "adi",
        "Celo": "celo", "Berachain": "berachain", "Ronin": "ronin", "0G": "0g", "MegaETH": "megaeth",
        "Flow EVM": "flow", "Somnia": "somnia", "ZKsync Era": "era"}

# Cited facts. Each entry: stack, ordering, block_time_s, launch_date, sources (list of URLs).
# Only values stated by the cited source are filled; everything else is UNKNOWN.
U = "UNKNOWN"
FACTS = {
    "Robinhood Chain": dict(stack="Arbitrum Dedicated Blockchains (Orbit/Nitro not stated)",
                            ordering="FCFS (arrival order at sequencer; fees do not affect ordering)",
                            block_time_s=U, launch_date=U,
                            sources=["https://docs.robinhood.com/chain"]),
    "Monad": dict(stack="EVM-compatible L1 (sub-stack not stated)", ordering=U,
                  block_time_s=0.3, launch_date=U, sources=["https://monad.xyz"]),
    "Hyperliquid L1": dict(stack=U, ordering=U, block_time_s=U, launch_date=U,
                           sources=["https://hyperfoundation.org/"]),
    "Plasma": dict(stack=U, ordering=U, block_time_s=U, launch_date=U,
                   sources=["https://plasma.to (301 to https://www.plasma.org/, not fetched)"]),
    "Arc": dict(stack="EVM L1; USDC as native gas (no sub-stack stated)", ordering=U,
                block_time_s=U, launch_date=U, sources=["https://www.arc.io/"]),
    "Tempo": dict(stack=U, ordering=U, block_time_s=U, launch_date=U, sources=["https://tempo.xyz"]),
    "Katana": dict(stack=U, ordering=U, block_time_s=U, launch_date=U,
                   sources=["https://katana.network"]),
    "Sonic": dict(stack="EVM L1 (Fantom lineage / OP Stack not stated)", ordering=U,
                  block_time_s=U, launch_date=U, sources=["https://soniclabs.com"]),
    "Mantle": dict(stack=U, ordering=U, block_time_s=U, launch_date=U, sources=["https://mantle.xyz"]),
    "Unichain": dict(stack="Superchain (OP Stack implied, not named explicitly)", ordering=U,
                     block_time_s="200ms sub-blocks; full block time UNKNOWN", launch_date=U,
                     sources=["https://unichain.org"]),
    "Ink": dict(stack="OP Stack", ordering=U, block_time_s=1, launch_date=U,
                sources=["https://inkonchain.com"]),
    "World Chain": dict(stack=U, ordering=U, block_time_s=U, launch_date=U,
                        sources=["https://world.org/world-chain"]),
    "Plume Mainnet": dict(stack=U, ordering=U, block_time_s=U, launch_date=U,
                          sources=["https://plume.org"]),
    "ApeChain": dict(stack=U, ordering=U, block_time_s=U, launch_date=U, sources=["https://apechain.com"]),
    "MegaETH": dict(stack="Settles on Ethereum (sub-stack not stated)", ordering=U,
                    block_time_s="<0.01s (page claim)", launch_date=U, sources=["https://megaeth.com"]),
    "Dexalot": dict(stack=U, ordering=U, block_time_s=U, launch_date=U, sources=["https://dexalot.com"]),
}

# AMM types: "(name)" = inferred from DEX name only (unverified).
DEXES = {
    "Robinhood Chain": [("Uniswap V3", "UniV3"), ("Uniswap V4", "UniV4"), ("Fables", "UNKNOWN")],
    "Monad": [("Kuru CLOB", "orderbook/CLOB"), ("Uniswap V4", "UniV4"), ("Hanji Protocol", "UNKNOWN")],
    "Hyperliquid L1": [("Hyperliquid Spot Orderbook", "orderbook (not EVM AMM)"), ("Unit", "UNKNOWN"), ("Project X", "UNKNOWN")],
    "Plasma": [("Uniswap V3", "UniV3"), ("Fluid DEX", "UNKNOWN"), ("Curve DEX", "Curve")],
    "Arc": [("Uniswap V4", "UniV4"), ("Uniswap V3", "UniV3"), ("Aero Lite", "UNKNOWN")],
    "Tempo": [("Uniswap V4", "UniV4"), ("Tempo Stablecoin Dex", "UNKNOWN"), ("Uniswap V2", "UniV2")],
    "Katana": [("SushiSwap V3", "UniV3 (name)"), ("Spectra V2", "UNKNOWN"), ("NOXA DEX V3", "UniV3 (name)")],
    "Sonic": [("Shadow Exchange CLMM", "CL (name)"), ("Metropolis DLMM", "DLMM"), ("SwapX Algebra", "Algebra")],
    "Mantle": [("Fluxion Network", "UNKNOWN"), ("Agni Finance", "UniV3 (name)"), ("Merchant Moe Liquidity Book", "DLMM/LB")],
    "Unichain": [("Uniswap V3", "UniV3"), ("Uniswap V4", "UniV4"), ("Velodrome V3", "CL (name)")],
    "Ink": [("Velodrome V3", "CL (name)"), ("Nado Spot", "orderbook (name)"), ("Uniswap V3", "UniV3")],
    "World Chain": [("Uniswap V3", "UniV3"), ("Uniswap V4", "UniV4"), ("X3X", "UNKNOWN")],
    "Plume Mainnet": [("Dinari", "UNKNOWN"), ("Rooster Protocol V2", "UniV2 (name)"), ("Camelot V3", "Algebra (name)")],
    "ApeChain": [("Ape Church", "UNKNOWN"), ("Camelot V3", "Algebra (name)"), ("Camelot V2", "UniV2 (name)")],
    "MegaETH": [("Kumbaya", "UniV3 (name)"), ("Monster", "UNKNOWN"), ("Canonic", "UNKNOWN")],
    "Dexalot": [("Dexalot DEX", "orderbook (name)")],
    "Doma": [("Doma DEX V3", "UniV3 (name)")],
    "Gnosis": [("Uniswap V3", "UniV3"), ("Curve DEX", "Curve"), ("Gnosis Pay", "non-DEX")],
    "Hedera": [("SaucerSwap V2", "UniV2 (name)"), ("SaucerSwap V1", "UniV2 (name)"), ("HbarSuite", "UNKNOWN")],
    "Cronos": [("VVS Standard", "UniV2 (name)"), ("VVS Flawless", "UNKNOWN"), ("Fulcrom AMM", "UNKNOWN")],
    "ADI": [("PredictStreet", "prediction market (non-AMM)")],
    "Celo": [("Uniswap V3", "UniV3"), ("Textile FX", "UNKNOWN"), ("Velodrome V3", "CL (name)")],
    "Berachain": [("Kodiak V3", "UniV3 (name)"), ("BrownFi V3", "UniV3 (name)"), ("BEX", "Balancer (name)")],
    "Ronin": [("Katana DEX", "UniV2 (name)"), ("Katana DEX V3", "UniV3 (name)"), ("Sweep n Flip", "UNKNOWN")],
    "0G": [("Zia", "UNKNOWN"), ("Bond", "UNKNOWN"), ("Uniswap V3", "UniV3")],
    "Somnia": [("dreamDEX", "UNKNOWN"), ("MEV-X Homelander", "UNKNOWN"), ("Quickswap V4", "Algebra (name)")],
    "Flow EVM": [("FlowSwap V3", "UniV3 (name)"), ("KittyPunch StableKitty", "StableSwap (name)"), ("KittyPunch PunchSwap", "UniV2 (name)")],
    "ZKsync Era": [("SyncSwap", "UniV2-style (name)"), ("Maverick V1", "Maverick"), ("Uniswap V3", "UniV3")],
}

# Target list: top 25 non-saturated EVM by 30d DEX volume, plus required coverage.
TARGET = ["Robinhood Chain", "Monad", "Dexalot", "Arc", "Unichain", "Plasma", "Doma", "Gnosis",
          "Hedera", "Ink", "Mantle", "Cronos", "ADI", "Celo", "Tempo", "Sonic", "Abstract",
          "Berachain", "Ronin", "0G", "Katana", "MegaETH", "Flow EVM", "Somnia", "ZKsync Era",
          "World Chain", "Hyperliquid L1", "Plume Mainnet", "ApeChain"]
NAME_TO_CHAINID = {"Robinhood Chain": 4663, "Monad": 143, "Dexalot": 432204, "Arc": 5042, "Unichain": 130,
                   "Plasma": 9745, "Doma": 97477, "Gnosis": 100, "Hedera": 295, "Ink": 57073, "Mantle": 5000,
                   "Cronos": 25, "ADI": 36900, "Celo": 42220, "Tempo": 4217, "Sonic": 146, "Abstract": 2741,
                   "Berachain": 80094, "Ronin": 2020, "0G": 16661, "Katana": 747474, "MegaETH": 4326,
                   "Flow EVM": 747, "Somnia": 5031, "ZKsync Era": 324, "World Chain": 480,
                   "Hyperliquid L1": 999, "Plume Mainnet": 98866, "ApeChain": 33139}
SLUG.update({"Abstract": "abstract", "Hyperliquid L1": "hyperliquid"})


def load(name):
    with open(os.path.join(RAW, name), encoding="utf-8") as f:
        return json.load(f)


def main():
    chains = load("chains.json")
    overview = load("dexs_overview.json")
    probe = load_probe()
    per_chain = load("per_chain_totals.json") if os.path.exists(os.path.join(RAW, "per_chain_totals.json")) else None

    a30, a24 = {}, {}
    for p in overview["protocols"]:
        for slug, vers in (p.get("breakdown30d") or {}).items():
            if isinstance(vers, dict):
                a30[slug] = a30.get(slug, 0.0) + sum(float(x or 0) for x in vers.values())
        for slug, vers in (p.get("breakdown24h") or {}).items():
            if isinstance(vers, dict):
                a24[slug] = a24.get(slug, 0.0) + sum(float(x or 0) for x in vers.values())

    # Full non-saturated EVM list (for the ranked table), built from the DefiLlama list.
    evm = {c["name"]: c for c in chains if c.get("chainId")}
    rows = []
    for name in TARGET:
        slug = SLUG.get(name)
        cid = NAME_TO_CHAINID.get(name)
        if slug is None:
            continue
        v30 = a30.get(slug, 0.0)
        v24 = a24.get(slug, 0.0)
        f = FACTS.get(name, {})
        dex = DEXES.get(name, [])
        rpcs = []
        for pr in probe.get(cid, []):
            rpcs.append({"url": pr["url"], "getlogs_ok": bool(pr.get("getlogs_ok")),
                         "note": pr.get("note", "")})
        rows.append({
            "chainId": cid,
            "name": name,
            "defillama_name": name if name in evm else "(not EVM in DefiLlama chains list)",
            "stack": f.get("stack", U),
            "ordering": f.get("ordering", U),
            "block_time_s": f.get("block_time_s", U),
            "launch_date": f.get("launch_date", U),
            "dex_vol_24h": round(v24, 2),
            "dex_vol_30d": round(v30, 2),
            "per_chain_cross_check": (per_chain.get(name, {}).get("total30d") if per_chain else "PENDING"),
            "top_dexes": [{"name": n, "amm_type": t} for n, t in dex],
            "rpcs": rpcs,
            "sources": [DLL_CHAINS, DLL_OVERVIEW, CHAINLIST] + f.get("sources", []),
            "saturated_reference": False,
        })
    rows.sort(key=lambda r: -r["dex_vol_30d"])
    with open(os.path.join(OUT, "t2a_chains.json"), "w", encoding="utf-8") as f:
        json.dump({"generated_for": "T2a", "date": "2026-10-09", "topic0_uniswapv2_swap":
                   "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",
                   "saturated_set": sorted(SATURATED), "chains": rows}, f, ensure_ascii=False, indent=1)
    write_md(rows, a30)


def load_probe():
    d = load_json_path(os.path.join(T2A, "rpc_probe.json"))
    out = {}
    for c in d["results"]:
        out[c["chainId"]] = c["rpcs"]
    return out


def load_json_path(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def fmt_m(v):
    return f"{v / 1e6:,.1f}"


def write_md(rows, a30):
    lines = []
    lines.append("# T2a 候选 EVM 链清单（2026-10-09）\n")
    lines.append("数据：DefiLlama DEX 聚合量（protocol breakdown 按链汇总），RPC 探测 1 rps 内、单次 eth_getLogs 覆盖最近 1000 块。")
    lines.append("UNKNOWN = 未在引用来源中找到，未推测。AMM 类型带 `(name)` 的仅由 DEX 名称推断，未经文档核实。\n")
    lines.append("## 说明与限制")
    lines.append("- 饱和参考链（不列入候选排序）：Ethereum、BSC、Base、Arbitrum One、Polygon PoS、OP Mainnet、Avalanche C。")
    lines.append("- 排序表仅含 DefiLlama 链列表中有 chainId 的 EVM 链，以及任务指定必查项（HyperEVM / World Chain / Plume / ApeChain）。Hyperliquid L1 在 DefiLlama 中 chainId 为空，HyperEVM 的 chainId 999 来自 chainlist，属人工对应。")
    lines.append("- 交叉核对列（DefiLlama per-chain 端点）：252 个 EVM 链中 169 个成功取到（其余 83 个报错或缺失，见 raw/per_chain_totals.json）。Robinhood 聚合 46,295M 对 per-chain 44,380M（差约 4%），Arc 1,448M 对 1,393M；其余多数一致；Hyperliquid L1 与 Flow 无 per-chain 结果。")
    lines.append("- 上线日期：DefiLlama 与所查官网均未给出，全部 UNKNOWN，未用代理推断。最近 9 个月新主网清单（2026-01-09 至 2026-10-09）本次未能用可引用来源完成，见下表说明。")
    lines.append("- 排序相关：仅 Robinhood Chain 文档明确写明 FCFS；其余均 UNKNOWN，未推断。")
    lines.append("- 注意：任务书给出的 UniswapV2 Swap topic0 `0xd78ad95fb93d...` 不正确，正确值由本地 keccak256 计算为 `0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822`（已用 keccak 测试向量校验）。\n")
    lines.append("## 表一：非饱和 EVM 候选（按 30d DEX 量降序）\n")
    lines.append("| # | 链 | chainId | 栈 | 排序 | 出块 | 上线日 | 30d DEX($M) | 24h DEX($M) | 主要 DEX（AMM） | RPC 探测（getLogs OK/总数） |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for i, r in enumerate(rows, 1):
        dex = "；".join(f"{d['name']}（{d['amm_type']}）" for d in r["top_dexes"]) or UNK()
        ok = sum(1 for x in r["rpcs"] if x["getlogs_ok"])
        lines.append(f"| {i} | {r['name']} | {r['chainId']} | {r['stack']} | {r['ordering']} | {r['block_time_s']} | {r['launch_date']} | {fmt_m(r['dex_vol_30d'])} | {fmt_m(r['dex_vol_24h'])} | {dex} | {ok}/{len(r['rpcs'])} |")
    lines.append("\n## 表二：近 9 个月新 EVM 主网（2026-01-09 至 2026-10-09）\n")
    lines.append("本次未完成。DefiLlama 链列表不含上线日期；搜索结果未能确认 2026 年内新 EVM 主网上线日期。Arc 官网写 \"Arc is live\" 但无日期（https://www.arc.io/），因此未列入。需另行核实后补充。\n")
    lines.append("## RPC 探测\n")
    lines.append("topic0 = keccak256(\"Swap(address,uint256,uint256,uint256,uint256,address)\")。每个 RPC：eth_blockNumber + eth_getLogs(最近 1000 块, topic0)。原始结果见 `T2a/rpc_probe.json`。")
    lines.append("\n## 来源")
    lines.append(f"- {DLL_CHAINS}")
    lines.append(f"- {DLL_OVERVIEW}")
    lines.append(f"- {CHAINLIST}（RPC 候选）")
    lines.append("- 各链官网/文档 URL 见 `t2a_chains.json` 每行 `sources`。")
    with open(os.path.join(OUT, "T2A_CHAIN_CANDIDATES_CN.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def UNK():
    return "UNKNOWN"


if __name__ == "__main__":
    main()
