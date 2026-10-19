import pytest
from b2_svr import (
    parse_erc20_transfers,
    parse_atlas_events,
    calculate_address_token_flows,
    classify_addresses,
    compute_retention_metrics,
    TRANSFER_TOPIC,
    SOLVER_TX_RESULT_TOPIC,
    OEV_ALLOCATED_TOPIC,
    WETH_WITHDRAWAL_TOPIC,
    MORPHO_BLUE,
    ATLAS_CONTRACT,
    WETH,
    USDC
)

def test_parse_erc20_transfers():
    logs = [
        {
            "address": USDC,
            "topics": [
                TRANSFER_TOPIC,
                "0x0000000000000000000000001111111111111111111111111111111111111111",
                "0x0000000000000000000000002222222222222222222222222222222222222222"
            ],
            "data": hex(1000 * 10**6),
            "logIndex": "0x1"
        },
        {
            # Irrelevant log
            "address": WETH,
            "topics": ["0x1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef"],
            "data": "0x0",
            "logIndex": "0x2"
        }
    ]
    transfers = parse_erc20_transfers(logs)
    assert len(transfers) == 1
    t = transfers[0]
    assert t["token"] == USDC.lower()
    assert t["from"] == "0x1111111111111111111111111111111111111111"
    assert t["to"] == "0x2222222222222222222222222222222222222222"
    assert t["amount"] == 1000 * 10**6
    assert t["log_index"] == 1


def test_parse_atlas_events():
    solver_addr = "0x4c0f054ff82accb847d59e3b6b3d46f1ceef19f4"
    exec_env = "0x4862a1254405b5e50761ef9ccde9bfdb831ccf0b"
    dapp_ctrl = "0xa5e1a36938769cbd5a26f5e19d8fcb379f597c83"

    # Packed abi data for SolverTxResult:
    # [0:32] bidToken (address 0)
    # [32:64] bidAmount (5 ETH = 5 * 10^18)
    # [64:96] success (1)
    # [96:128] result (1)
    # [128:160] gasUsed (500000)
    bid_amt = 5 * 10**18
    data_hex = (
        "0x"
        + "0" * 64 # bidToken 0
        + f"{bid_amt:064x}" # bidAmount
        + "0" * 63 + "1"
        + "0" * 63 + "1"
        + f"{500000:064x}"
    )

    logs = [
        {
            "address": ATLAS_CONTRACT,
            "topics": [
                SOLVER_TX_RESULT_TOPIC,
                "0x000000000000000000000000" + solver_addr[2:],
                "0x000000000000000000000000" + exec_env[2:],
                "0x000000000000000000000000" + dapp_ctrl[2:],
            ],
            "data": data_hex
        },
        {
            "address": "0x1c6ec84518b859ae6a96c7dd0c78048be7def976",
            "topics": [OEV_ALLOCATED_TOPIC],
            "data": f"0x{bid_amt:064x}" + "0" * 64 + f"0x{bid_amt:064x}"
        },
        {
            "address": WETH,
            "topics": [
                WETH_WITHDRAWAL_TOPIC,
                "0x000000000000000000000000" + solver_addr[2:]
            ],
            "data": f"0x{bid_amt:064x}"
        }
    ]

    res = parse_atlas_events(logs)
    assert res["solver_address"] == solver_addr.lower()
    assert res["execution_environment"] == exec_env.lower()
    assert res["dapp_control"] == dapp_ctrl.lower()
    assert res["bid_amount_raw"] == bid_amt
    assert res["oev_allocated_amount_raw"] == bid_amt
    assert res["weth_withdrawn_by_solver_raw"] == bid_amt


def test_flows_and_classification():
    solver = "0x4c0f054ff82accb847d59e3b6b3d46f1ceef19f4"
    pool = "0x6c561b446416e1a00e8e93e221854d6ea4171372"
    morpho = MORPHO_BLUE.lower()
    bundler = "0xeeacf719dbbbe9a2a06c076ab6bd5beb08e8c41d"
    atlas = ATLAS_CONTRACT.lower()
    recapture_treasury = "0x9999999999999999999999999999999999999999"

    transfers = [
        # Morpho gives 10 WETH collateral to solver
        {"token": WETH.lower(), "from": morpho, "to": solver, "amount": 10 * 10**18, "log_index": 1},
        # Solver swaps 9 WETH to Pool
        {"token": WETH.lower(), "from": solver, "to": pool, "amount": 9 * 10**18, "log_index": 2},
        # Pool gives 22500 USDC to solver
        {"token": USDC.lower(), "from": pool, "to": solver, "amount": 22500 * 10**6, "log_index": 3},
        # Solver repays 20000 USDC debt to Morpho
        {"token": USDC.lower(), "from": solver, "to": morpho, "amount": 20000 * 10**6, "log_index": 4},
        # Solver pays 1000 USDC to recapture treasury
        {"token": USDC.lower(), "from": solver, "to": recapture_treasury, "amount": 1000 * 10**6, "log_index": 5},
    ]

    flows = calculate_address_token_flows(transfers)
    assert flows[morpho][WETH.lower()] == -10 * 10**18
    assert flows[morpho][USDC.lower()] == 20000 * 10**6

    assert flows[pool][WETH.lower()] == 9 * 10**18
    assert flows[pool][USDC.lower()] == -22500 * 10**6

    assert flows[solver][WETH.lower()] == 1 * 10**18
    assert flows[solver][USDC.lower()] == 1500 * 10**6

    assert flows[recapture_treasury][USDC.lower()] == 1000 * 10**6

    classification = classify_addresses(
        flows,
        tx_from=bundler,
        tx_to=atlas,
        solver_addr=solver,
        execution_env=None
    )

    assert classification[morpho] == "MORPHO"
    assert classification[pool] == "POOL"
    assert classification[solver] == "SEARCHER"
    assert classification[recapture_treasury] == "RECAPTURE"


def test_retention_metrics():
    solver = "0x4c0f054ff82accb847d59e3b6b3d46f1ceef19f4"
    pool = "0x6c561b446416e1a00e8e93e221854d6ea4171372"
    recapture_addr = "0x9999999999999999999999999999999999999999"

    # Solver retained 1 WETH ($2500) + 1500 USDC = $4000
    # Recapture got 1000 USDC
    # Pool received 9 WETH ($22500) and sent out 22500 USDC -> net pool flow = 0
    # Gross liquidation reward was $5000
    flows = {
        solver: {WETH.lower(): 1 * 10**18, USDC.lower(): 1500 * 10**6},
        pool: {WETH.lower(): 9 * 10**18, USDC.lower(): -22500 * 10**6},
        recapture_addr: {USDC.lower(): 1000 * 10**6}
    }
    classification = {
        solver: "SEARCHER",
        pool: "POOL",
        recapture_addr: "RECAPTURE"
    }
    token_prices = {
        USDC.lower(): 1.0,
        WETH.lower(): 2500.0
    }
    token_decimals = {
        USDC.lower(): 6,
        WETH.lower(): 18
    }

    metrics = compute_retention_metrics(
        flows=flows,
        classification=classification,
        token_prices=token_prices,
        token_decimals=token_decimals,
        gross_reward_usdc=5000.0,
        atlas_events=None
    )

    assert metrics["gross_reward_usdc"] == 5000.0
    assert metrics["searcher_net_usdc"] == 4000.0
    assert metrics["recapture_usdc"] == 1000.0
    assert metrics["pool_slippage_usdc"] == 0.0
    assert metrics["retention"] == 0.8
    assert metrics["bid_share"] == 0.2
    assert metrics["residual_usdc"] == 0.0
