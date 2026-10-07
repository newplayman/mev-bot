// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

import {Test, console, Vm} from "forge-std/Test.sol";
import {ArbExecutorV3} from "arb/ArbExecutorV3.sol";
import {ArbExecutorV3Harness} from "./ArbExecutorV3Harness.sol";
import {PoolKey, IERC20, IUniswapV3Pool} from "arb/ExecSimArbV4.sol";

interface IUniswapV3PoolSlot0 is IUniswapV3Pool {
    function slot0() external view returns (
        uint160 sqrtPriceX96,
        int24 tick,
        uint16 observationIndex,
        uint16 observationCardinality,
        uint16 observationCardinalityNext,
        uint24 feeProtocol,
        bool unlocked
    );
}

/// @notice Explicit synthetic model for Arbitrum Nitro precompile (0x64).
///         Not a live precompile; used exclusively as a test model in fork environment.
contract ArbSysMockV3 {
    function arbBlockNumber() external view returns (uint256) {
        return block.number;
    }
}

/// @notice T3c/T3d review: Robinhood Chain fork test suite for ArbExecutorV3.
///         Auto-skips when RH_FORK_URL is empty (safe for offline local runs).
///         Never deploys or broadcasts to live network. Requires explicit RH_FORK_BLOCK_NUMBER.
contract ArbExecutorV3ForkTest is Test {
    // Canonical Robinhood Chain Contract Addresses
    address internal constant POOL_MANAGER = 0x8366a39CC670B4001A1121B8F6A443A643e40951;
    address internal constant WETH = 0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73;
    address internal constant MORPHO_BLUE = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;
    address internal constant ARBSYS = 0x0000000000000000000000000000000000000064;

    // Common Token Addresses
    address internal constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;
    address internal constant TOKEN_2E08 = 0x2e0847E8910a9732eB3fb1bb4b70a580ADAD4FE3;
    address internal constant ROO = 0x3458e003F6ED93df0F537b8AcaC6FbE08E41247f;
    address internal constant TOKEN_7163 = 0x7163aE1B5AeA2f09EBc609C52b4dcAc0a7a4bC2d;
    address internal constant TOKEN_6B1D = 0x6b1d42927B1a84eC28Fa88d4fC6FA7AF404966be;
    address internal constant HOOK_E5E7 = 0xE5e702641Ea86F4ae6cC3cDaeD2B886f976Be044;

    // Uniswap V4 PoolManager Swap Event Topic
    // Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)
    bytes32 internal constant V4_SWAP_TOPIC = 0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f;

    // Venue Constants
    uint8 internal constant VENUE_V2 = 2;
    uint8 internal constant VENUE_V3 = 3;
    uint8 internal constant VENUE_V4 = 4;

    // Test Subject Instances
    ArbExecutorV3 internal exec;
    ArbExecutorV3Harness internal harness;

    // -------------------------------------------------------------------------
    // Route (a): Pure V3 3-Leg (Source: incumbent_cycles.json Rank #9)
    // -------------------------------------------------------------------------
    address internal constant POOL_A_LEG0 = 0xFAE65eAa11943f45E83D5B45DC7A7C801C51bfB0; // Ramses V3 (WETH/USDG fee: 100)
    address internal constant POOL_A_LEG1 = 0x8fB9301586f27e2cff85312F7c1d0F16C6167cdE; // Uniswap V3 (WETH/0x2e08 fee: 100)
    address internal constant POOL_A_LEG2 = 0x5c0EAa89799F7B76606f4Ff66C92a2654d178927; // Ramses V3 (0x2e08/USDG fee: 250)

    // -------------------------------------------------------------------------
    // Route (b): Pure V4 3-Leg (Source: incumbent_cycles.json Rank #6, 91 txs)
    // -------------------------------------------------------------------------
    // Leg 0: 0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e (ETH/USDG fee: 100 ts: 1)
    // Leg 1: 0x91e9823a895a2d05a2c853fbd1619da089b36054f0a342039a0e8046608bbece (ETH/ROO fee: 0 ts: 60)
    // Leg 2: 0x0e44ed3a915856c833274e7b4915ab7a0e767347e68c12678db81880d7dc0d29 (ROO/USDG fee: 10000 ts: 100)
    PoolKey internal KEY_B_LEG0 = PoolKey(address(0), USDG, 100, 1, address(0));
    PoolKey internal KEY_B_LEG1 = PoolKey(address(0), ROO, 0, 60, address(0));
    PoolKey internal KEY_B_LEG2 = PoolKey(ROO, USDG, 10000, 100, address(0));

    // -------------------------------------------------------------------------
    // Route (c): Hooked V4 3-Leg (Source: incumbent_cycles.json Rank #2)
    // -------------------------------------------------------------------------
    // Leg 0: 0xad6958fdc24fc0d8dae007d33bb42d7cb2136203288f286f0c4551b3c4f05f7e (USDG/0x7163 fee: 25000 ts: 250 hook: 0)
    // Leg 1: 0x231764ab2a3150a9b9c21c294cfe3269d7ff6933d7bbe4fc56ede6d246cb2bda (ETH/0x7163 fee: 0 ts: 200 hook: 0xe5e7)
    // Leg 2: 0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e (ETH/USDG fee: 100 ts: 1 hook: 0)
    PoolKey internal KEY_C_LEG0 = PoolKey(USDG, TOKEN_7163, 25000, 250, address(0));
    PoolKey internal KEY_C_LEG1 = PoolKey(address(0), TOKEN_7163, 0, 200, HOOK_E5E7);
    PoolKey internal KEY_C_LEG2 = PoolKey(address(0), USDG, 100, 1, address(0));

    // -------------------------------------------------------------------------
    // Route (d): Native ETH V4 3-Leg (Source: incumbent_cycles.json Rank #13)
    // -------------------------------------------------------------------------
    // Leg 0: 0x75b4c094fc280fdf7f4b887d0f5cd888c06d140ec09f077ded8232ed5d764d48 (ETH/0x6b1d fee: 9000 ts: 90 hook: 0)
    // Leg 1: 0x97f48c8d9639b7940874b6c6a43b3d606d070a694920b545acff9c35926593a6 (USDG/0x6b1d fee: 10000 ts: 100 hook: 0)
    // Leg 2: 0x387bf619da4d3fb62bb276482693dba1b9b3520f573cabdfe033384a24125982 (ETH/USDG fee: 500 ts: 10 hook: 0)
    PoolKey internal KEY_D_LEG0 = PoolKey(address(0), TOKEN_6B1D, 9000, 90, address(0));
    PoolKey internal KEY_D_LEG1 = PoolKey(USDG, TOKEN_6B1D, 10000, 100, address(0));
    PoolKey internal KEY_D_LEG2 = PoolKey(address(0), USDG, 500, 10, address(0));

    function setUp() public {
        string memory forkUrl = vm.envOr("RH_FORK_URL", string(""));
        if (bytes(forkUrl).length == 0) {
            return;
        }
        uint256 forkBlock = vm.envOr("RH_FORK_BLOCK_NUMBER", uint256(0));
        require(
            forkBlock != 0,
            "RH_FORK_BLOCK_NUMBER must be explicit and non-zero when RH_FORK_URL is supplied"
        );
        vm.createSelectFork(forkUrl, forkBlock);
        console.log("Fork active at block number: %s", block.number);
        if (block.number > 0) {
            console.logBytes32(blockhash(block.number - 1));
        }

        // ArbSys mock remains explicitly a synthetic model for Nitro precompile 0x64
        vm.etch(ARBSYS, address(new ArbSysMockV3()).code);
        exec = new ArbExecutorV3(POOL_MANAGER);
        harness = new ArbExecutorV3Harness(POOL_MANAGER);
    }

    modifier onlyFork() {
        if (bytes(vm.envOr("RH_FORK_URL", string(""))).length == 0) {
            vm.skip(true);
            return;
        }
        _;
    }

    // =========================================================================
    // Test 1: Route (a) Pure V3 3-Leg Execution & State Verification (#9)
    // =========================================================================
    function test_fork_routeA_pureV3_legs() public onlyFork {
        console.log("=== Running Route (a): Pure V3 3-Leg (Source: #9) ===");
        // Synthetic initial actor funding for test harness (1 USDG, 6 decimals)
        uint256 amountIn = 1_000_000;
        deal(USDG, address(harness), amountIn);
        assertEq(IERC20(USDG).balanceOf(address(harness)), amountIn, "USDG balance confirmed");

        // Leg 0: USDG -> WETH on Ramses V3 (token0=WETH, token1=USDG, zeroForOne=false)
        ArbExecutorV3.Leg memory leg0 = ArbExecutorV3.Leg({
            venue: VENUE_V3,
            pool: POOL_A_LEG0,
            poolKey: "",
            tokenIn: USDG,
            tokenOut: WETH,
            zeroForOne: false,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        (uint160 sqrtP0_before, , , , , , ) = IUniswapV3PoolSlot0(POOL_A_LEG0).slot0();
        uint256 poolInBefore0 = IERC20(USDG).balanceOf(POOL_A_LEG0);
        uint256 poolOutBefore0 = IERC20(WETH).balanceOf(POOL_A_LEG0);

        uint256 g0 = gasleft();
        uint256 out0 = harness.executeSingleLeg(leg0, amountIn);
        uint256 gas0 = g0 - gasleft();

        uint256 poolInAfter0 = IERC20(USDG).balanceOf(POOL_A_LEG0);
        uint256 poolOutAfter0 = IERC20(WETH).balanceOf(POOL_A_LEG0);
        (uint160 sqrtP0_after, , , , , , ) = IUniswapV3PoolSlot0(POOL_A_LEG0).slot0();

        assertEq(poolInAfter0 - poolInBefore0, amountIn, "Route A Leg 0 input transferred to pool");
        assertEq(poolOutBefore0 - poolOutAfter0, out0, "Route A Leg 0 output transferred from pool");
        assertTrue(sqrtP0_after > sqrtP0_before, "Route A Leg 0 price increased on zeroForOne=false");
        console.log("Route A Leg 0: in=%s, out=%s, gas=%s", amountIn, out0, gas0);

        // Leg 1: WETH -> 0x2e08 on Uniswap V3 (token0=WETH, token1=0x2e08, zeroForOne=true)
        ArbExecutorV3.Leg memory leg1 = ArbExecutorV3.Leg({
            venue: VENUE_V3,
            pool: POOL_A_LEG1,
            poolKey: "",
            tokenIn: WETH,
            tokenOut: TOKEN_2E08,
            zeroForOne: true,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        (uint160 sqrtP1_before, , , , , , ) = IUniswapV3PoolSlot0(POOL_A_LEG1).slot0();
        uint256 poolInBefore1 = IERC20(WETH).balanceOf(POOL_A_LEG1);
        uint256 poolOutBefore1 = IERC20(TOKEN_2E08).balanceOf(POOL_A_LEG1);

        uint256 g1 = gasleft();
        uint256 out1 = harness.executeSingleLeg(leg1, out0);
        uint256 gas1 = g1 - gasleft();

        uint256 poolInAfter1 = IERC20(WETH).balanceOf(POOL_A_LEG1);
        uint256 poolOutAfter1 = IERC20(TOKEN_2E08).balanceOf(POOL_A_LEG1);
        (uint160 sqrtP1_after, , , , , , ) = IUniswapV3PoolSlot0(POOL_A_LEG1).slot0();

        assertEq(poolInAfter1 - poolInBefore1, out0, "Route A Leg 1 input transferred to pool");
        assertEq(poolOutBefore1 - poolOutAfter1, out1, "Route A Leg 1 output transferred from pool");
        assertTrue(sqrtP1_after < sqrtP1_before, "Route A Leg 1 price decreased on zeroForOne=true");
        console.log("Route A Leg 1: in=%s, out=%s, gas=%s", out0, out1, gas1);

        // Leg 2: 0x2e08 -> USDG on Ramses V3 (token0=0x2e08, token1=USDG, zeroForOne=true)
        ArbExecutorV3.Leg memory leg2 = ArbExecutorV3.Leg({
            venue: VENUE_V3,
            pool: POOL_A_LEG2,
            poolKey: "",
            tokenIn: TOKEN_2E08,
            tokenOut: USDG,
            zeroForOne: true,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        (uint160 sqrtP2_before, , , , , , ) = IUniswapV3PoolSlot0(POOL_A_LEG2).slot0();
        uint256 poolInBefore2 = IERC20(TOKEN_2E08).balanceOf(POOL_A_LEG2);
        uint256 poolOutBefore2 = IERC20(USDG).balanceOf(POOL_A_LEG2);

        uint256 g2 = gasleft();
        uint256 out2 = harness.executeSingleLeg(leg2, out1);
        uint256 gas2 = g2 - gasleft();

        uint256 poolInAfter2 = IERC20(TOKEN_2E08).balanceOf(POOL_A_LEG2);
        uint256 poolOutAfter2 = IERC20(USDG).balanceOf(POOL_A_LEG2);
        (uint160 sqrtP2_after, , , , , , ) = IUniswapV3PoolSlot0(POOL_A_LEG2).slot0();

        assertEq(poolInAfter2 - poolInBefore2, out1, "Route A Leg 2 input transferred to pool");
        assertEq(poolOutBefore2 - poolOutAfter2, out2, "Route A Leg 2 output transferred from pool");
        assertTrue(sqrtP2_after < sqrtP2_before, "Route A Leg 2 price decreased on zeroForOne=true");
        console.log("Route A Leg 2: in=%s, out=%s, gas=%s", out1, out2, gas2);
    }

    // =========================================================================
    // Test 2: Route (b) Pure V4 3-Leg Execution & Swap Events (#6)
    // =========================================================================
    function test_fork_routeB_pureV4_legs() public onlyFork {
        console.log("=== Running Route (b): Pure V4 3-Leg (Source: #6, 91 txs) ===");
        // Synthetic initial actor funding for test harness (1 USDG, 6 decimals)
        uint256 amountIn = 1_000_000;
        deal(USDG, address(harness), amountIn);
        assertEq(IERC20(USDG).balanceOf(address(harness)), amountIn, "USDG balance confirmed");

        // Verify poolIds and extsload slot0 for each key
        _verifyV4PoolIdAndSlot0(KEY_B_LEG0, 0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e);
        _verifyV4PoolIdAndSlot0(KEY_B_LEG1, 0x91e9823a895a2d05a2c853fbd1619da089b36054f0a342039a0e8046608bbece);
        _verifyV4PoolIdAndSlot0(KEY_B_LEG2, 0x0e44ed3a915856c833274e7b4915ab7a0e767347e68c12678db81880d7dc0d29);

        // Leg 0: USDG -> ETH (c0=0x0, c1=USDG, zeroForOne=false)
        ArbExecutorV3.Leg memory leg0 = ArbExecutorV3.Leg({
            venue: VENUE_V4,
            pool: address(0),
            poolKey: abi.encode(KEY_B_LEG0),
            tokenIn: USDG,
            tokenOut: address(0),
            zeroForOne: false,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        vm.recordLogs();
        uint256 g0 = gasleft();
        uint256 out0 = harness.executeSingleLeg(leg0, amountIn);
        uint256 gas0 = g0 - gasleft();
        _verifyV4SwapLogs(0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e, false, amountIn, out0);
        console.log("Route B Leg 0: in=%s, out=%s, gas=%s", amountIn, out0, gas0);

        // Leg 1: ETH -> ROO (c0=0x0, c1=ROO, zeroForOne=true)
        ArbExecutorV3.Leg memory leg1 = ArbExecutorV3.Leg({
            venue: VENUE_V4,
            pool: address(0),
            poolKey: abi.encode(KEY_B_LEG1),
            tokenIn: address(0),
            tokenOut: ROO,
            zeroForOne: true,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        vm.recordLogs();
        uint256 g1 = gasleft();
        uint256 out1 = harness.executeSingleLeg(leg1, out0);
        uint256 gas1 = g1 - gasleft();
        _verifyV4SwapLogs(0x91e9823a895a2d05a2c853fbd1619da089b36054f0a342039a0e8046608bbece, true, out0, out1);
        console.log("Route B Leg 1: in=%s, out=%s, gas=%s", out0, out1, gas1);

        // Leg 2: ROO -> USDG (c0=ROO, c1=USDG, zeroForOne=true)
        ArbExecutorV3.Leg memory leg2 = ArbExecutorV3.Leg({
            venue: VENUE_V4,
            pool: address(0),
            poolKey: abi.encode(KEY_B_LEG2),
            tokenIn: ROO,
            tokenOut: USDG,
            zeroForOne: true,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        vm.recordLogs();
        uint256 g2 = gasleft();
        uint256 out2 = harness.executeSingleLeg(leg2, out1);
        uint256 gas2 = g2 - gasleft();
        _verifyV4SwapLogs(0x0e44ed3a915856c833274e7b4915ab7a0e767347e68c12678db81880d7dc0d29, true, out1, out2);
        console.log("Route B Leg 2: in=%s, out=%s, gas=%s", out1, out2, gas2);
    }

    // =========================================================================
    // Test 3: Route (c) Hooked V4 3-Leg (0xe5e7... Hook Models Check) (#2)
    // =========================================================================
    function test_fork_routeC_hookedV4_legs() public onlyFork {
        console.log("=== Running Route (c): Hooked V4 3-Leg (Source: #2, Hook: 0xe5e7) ===");
        // Synthetic initial actor funding for test harness (1 USDG, 6 decimals)
        uint256 amountIn = 1_000_000;
        deal(USDG, address(harness), amountIn);
        assertEq(IERC20(USDG).balanceOf(address(harness)), amountIn, "USDG balance confirmed");

        _verifyV4PoolIdAndSlot0(KEY_C_LEG0, 0xad6958fdc24fc0d8dae007d33bb42d7cb2136203288f286f0c4551b3c4f05f7e);
        _verifyV4PoolIdAndSlot0(KEY_C_LEG1, 0x231764ab2a3150a9b9c21c294cfe3269d7ff6933d7bbe4fc56ede6d246cb2bda);
        _verifyV4PoolIdAndSlot0(KEY_C_LEG2, 0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e);

        // Leg 0: USDG -> 0x7163 (c0=USDG, c1=0x7163, zeroForOne=true)
        ArbExecutorV3.Leg memory leg0 = ArbExecutorV3.Leg({
            venue: VENUE_V4,
            pool: address(0),
            poolKey: abi.encode(KEY_C_LEG0),
            tokenIn: USDG,
            tokenOut: TOKEN_7163,
            zeroForOne: true,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        vm.recordLogs();
        uint256 g0 = gasleft();
        uint256 out0 = harness.executeSingleLeg(leg0, amountIn);
        uint256 gas0 = g0 - gasleft();
        _verifyV4SwapLogs(0xad6958fdc24fc0d8dae007d33bb42d7cb2136203288f286f0c4551b3c4f05f7e, true, amountIn, out0);
        console.log("Route C Leg 0: in=%s, out=%s, gas=%s", amountIn, out0, gas0);

        // Leg 1: 0x7163 -> ETH with Hook 0xe5e7 (c0=0x0, c1=0x7163, zeroForOne=false)
        ArbExecutorV3.Leg memory leg1 = ArbExecutorV3.Leg({
            venue: VENUE_V4,
            pool: address(0),
            poolKey: abi.encode(KEY_C_LEG1),
            tokenIn: TOKEN_7163,
            tokenOut: address(0),
            zeroForOne: false,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        vm.recordLogs();
        uint256 g1 = gasleft();
        uint256 out1 = harness.executeSingleLeg(leg1, out0);
        uint256 gas1 = g1 - gasleft();

        bytes32 poolId1 = 0x231764ab2a3150a9b9c21c294cfe3269d7ff6933d7bbe4fc56ede6d246cb2bda;
        uint256 pureOut = _getV4SwapPureOut(poolId1, false);
        _verifyHookModel0xe5e7(poolId1, pureOut, out1);
        console.log("Route C Leg 1 (Hooked): in=%s, out=%s", out0, out1);
        console.log("Route C Leg 1 (Hooked): pureOut=%s, gas=%s", pureOut, gas1);

        // Leg 2: ETH -> USDG (c0=0x0, c1=USDG, zeroForOne=true)
        ArbExecutorV3.Leg memory leg2 = ArbExecutorV3.Leg({
            venue: VENUE_V4,
            pool: address(0),
            poolKey: abi.encode(KEY_C_LEG2),
            tokenIn: address(0),
            tokenOut: USDG,
            zeroForOne: true,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        vm.recordLogs();
        uint256 g2 = gasleft();
        uint256 out2 = harness.executeSingleLeg(leg2, out1);
        uint256 gas2 = g2 - gasleft();
        _verifyV4SwapLogs(0x24107d152f14a76d292123265ae3f3c71f863fc2f4ef7ba49d64e78d28ea379e, true, out1, out2);
        console.log("Route C Leg 2: in=%s, out=%s, gas=%s", out1, out2, gas2);
    }

    // =========================================================================
    // Test 4: Route (d) Native ETH Quoted V4 3-Leg Execution (#13)
    // =========================================================================
    function test_fork_routeD_nativeETH_legs() public onlyFork {
        console.log("=== Running Route (d): Native ETH Quoted V4 3-Leg (Source: #13) ===");
        // Synthetic initial actor funding for test harness (0.01 ETH)
        uint256 amountIn = 0.01 ether;
        vm.deal(address(harness), amountIn);

        _verifyV4PoolIdAndSlot0(KEY_D_LEG0, 0x75b4c094fc280fdf7f4b887d0f5cd888c06d140ec09f077ded8232ed5d764d48);
        _verifyV4PoolIdAndSlot0(KEY_D_LEG1, 0x97f48c8d9639b7940874b6c6a43b3d606d070a694920b545acff9c35926593a6);
        _verifyV4PoolIdAndSlot0(KEY_D_LEG2, 0x387bf619da4d3fb62bb276482693dba1b9b3520f573cabdfe033384a24125982);

        // Leg 0: ETH -> 0x6b1d (c0=0x0, c1=0x6b1d, zeroForOne=true)
        ArbExecutorV3.Leg memory leg0 = ArbExecutorV3.Leg({
            venue: VENUE_V4,
            pool: address(0),
            poolKey: abi.encode(KEY_D_LEG0),
            tokenIn: address(0),
            tokenOut: TOKEN_6B1D,
            zeroForOne: true,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        vm.recordLogs();
        uint256 g0 = gasleft();
        uint256 out0 = harness.executeSingleLeg(leg0, amountIn);
        uint256 gas0 = g0 - gasleft();
        _verifyV4SwapLogs(0x75b4c094fc280fdf7f4b887d0f5cd888c06d140ec09f077ded8232ed5d764d48, true, amountIn, out0);
        console.log("Route D Leg 0: in=%s, out=%s, gas=%s", amountIn, out0, gas0);

        // Leg 1: 0x6b1d -> USDG (c0=USDG, c1=0x6b1d, zeroForOne=false)
        ArbExecutorV3.Leg memory leg1 = ArbExecutorV3.Leg({
            venue: VENUE_V4,
            pool: address(0),
            poolKey: abi.encode(KEY_D_LEG1),
            tokenIn: TOKEN_6B1D,
            tokenOut: USDG,
            zeroForOne: false,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        vm.recordLogs();
        uint256 g1 = gasleft();
        uint256 out1 = harness.executeSingleLeg(leg1, out0);
        uint256 gas1 = g1 - gasleft();
        _verifyV4SwapLogs(0x97f48c8d9639b7940874b6c6a43b3d606d070a694920b545acff9c35926593a6, false, out0, out1);
        console.log("Route D Leg 1: in=%s, out=%s, gas=%s", out0, out1, gas1);

        // Leg 2: USDG -> ETH (c0=0x0, c1=USDG, zeroForOne=false)
        ArbExecutorV3.Leg memory leg2 = ArbExecutorV3.Leg({
            venue: VENUE_V4,
            pool: address(0),
            poolKey: abi.encode(KEY_D_LEG2),
            tokenIn: USDG,
            tokenOut: address(0),
            zeroForOne: false,
            sqrtPriceLimitX96: 0,
            minOut: 1
        });

        vm.recordLogs();
        uint256 g2 = gasleft();
        uint256 out2 = harness.executeSingleLeg(leg2, out1);
        uint256 gas2 = g2 - gasleft();
        _verifyV4SwapLogs(0x387bf619da4d3fb62bb276482693dba1b9b3520f573cabdfe033384a24125982, false, out1, out2);
        console.log("Route D Leg 2: in=%s, out=%s, gas=%s", out1, out2, gas2);
    }

    // =========================================================================
    // Test 5: Full executeArbN Path on Route (b) with Morpho Flash Loan (#6)
    // =========================================================================
    function test_fork_routeB_fullExecuteArbN_morphoLoan() public onlyFork {
        console.log("=== Testing Full executeArbN Path on Route (b) with Morpho Loan ===");
        uint256 amountIn = 1_000_000; // 1 USDG (6 decimals)

        ArbExecutorV3.ArbPlanN memory plan;
        plan.legs = new ArbExecutorV3.Leg[](3);
        plan.legs[0] = ArbExecutorV3.Leg(VENUE_V4, address(0), abi.encode(KEY_B_LEG0), USDG, address(0), false, 0, 1);
        plan.legs[1] = ArbExecutorV3.Leg(VENUE_V4, address(0), abi.encode(KEY_B_LEG1), address(0), ROO, true, 0, 1);
        plan.legs[2] = ArbExecutorV3.Leg(VENUE_V4, address(0), abi.encode(KEY_B_LEG2), ROO, USDG, true, 0, 1);
        plan.tokenQuote = USDG;
        plan.amountIn = amountIn;
        plan.minProfit = 0;
        plan.deadline = block.timestamp + 3600;
        plan.maxBlockNumber = type(uint256).max;

        // Synthetic initial actor funding: deal amountIn buffer to exec harness so that
        // Morpho flash repayment succeeds when market slippage/fees produce output < amountIn.
        // NOTE: Artificial deal(USDG, MORPHO_BLUE, ...) reserve injection has been strictly removed.
        // Authentic Morpho Blue pool liquidity at the explicit fork block must be used;
        // if Morpho Blue lacks liquidity upstream, the flash loan failure must propagate authentically.
        deal(USDG, address(exec), amountIn);
        assertEq(IERC20(USDG).balanceOf(address(exec)), amountIn, "USDG balance confirmed");

        uint256 gasStart = gasleft();
        try exec.executeArbN(plan) {
            uint256 gasUsed = gasStart - gasleft();
            console.log("Full executeArbN succeeded! Gas used: %s", gasUsed);
        } catch Error(string memory reason) {
            uint256 gasUsed = gasStart - gasleft();
            console.log("Full executeArbN reverted as expected with reason: %s, gas: %s", reason, gasUsed);
            assertEq(reason, "INSUFFICIENT_PROFIT", "Expected revert on INSUFFICIENT_PROFIT");
        } catch (bytes memory lowLevelData) {
            console.log("Full executeArbN reverted with low-level data length: %s", lowLevelData.length);
            revert("Unexpected low-level revert in executeArbN");
        }
    }

    // =========================================================================
    // Internal Helper Assertions & State Library Checks
    // =========================================================================

    function _verifyV4PoolIdAndSlot0(PoolKey memory key, bytes32 expectedPoolId) internal view {
        bytes32 computedId = keccak256(abi.encode(key));
        assertEq(computedId, expectedPoolId, "Computed poolId matches expected");

        bytes32 slot = keccak256(abi.encode(computedId, uint256(6)));
        (bool ok, bytes memory data) = POOL_MANAGER.staticcall{gas: 20000}(
            abi.encodeWithSelector(bytes4(0x1e2eaeaf), slot)
        );
        require(ok && data.length >= 32, "extsload slot0 failed");
        uint256 observed;
        assembly {
            observed := mload(add(data, 32))
        }
        assertGt(observed, 0, "Slot0 state exists and non-zero");
    }

    function _verifyV4SwapLogs(
        bytes32 expectedPoolId,
        bool zeroForOne,
        uint256 expectedIn,
        uint256 expectedOut
    ) internal {
        Vm.Log[] memory entries = vm.getRecordedLogs();
        bool found = false;
        for (uint256 i = 0; i < entries.length; ++i) {
            if (
                entries[i].emitter == POOL_MANAGER &&
                entries[i].topics.length >= 2 &&
                entries[i].topics[0] == V4_SWAP_TOPIC &&
                entries[i].topics[1] == expectedPoolId
            ) {
                (int128 amount0, int128 amount1, , , , ) = abi.decode(
                    entries[i].data,
                    (int128, int128, uint160, uint128, int24, uint24)
                );
                if (zeroForOne) {
                    assertEq(uint256(int256(-amount0)), expectedIn, "V4 -amount0 equals input");
                    assertEq(uint256(int256(amount1)), expectedOut, "V4 amount1 equals output");
                } else {
                    assertEq(uint256(int256(-amount1)), expectedIn, "V4 -amount1 equals input");
                    assertEq(uint256(int256(amount0)), expectedOut, "V4 amount0 equals output");
                }
                found = true;
                break;
            }
        }
        assertTrue(found, "PoolManager Swap event found and verified");
    }

    function _getV4SwapPureOut(bytes32 expectedPoolId, bool zeroForOne) internal returns (uint256) {
        Vm.Log[] memory entries = vm.getRecordedLogs();
        for (uint256 i = 0; i < entries.length; ++i) {
            if (
                entries[i].emitter == POOL_MANAGER &&
                entries[i].topics.length >= 2 &&
                entries[i].topics[0] == V4_SWAP_TOPIC &&
                entries[i].topics[1] == expectedPoolId
            ) {
                (int128 amount0, int128 amount1, , , , ) = abi.decode(
                    entries[i].data,
                    (int128, int128, uint160, uint128, int24, uint24)
                );
                return zeroForOne ? uint256(int256(amount1)) : uint256(int256(amount0));
            }
        }
        revert("Swap event not found");
    }

    function _verifyHookModel0xe5e7(bytes32 poolId, uint256 pureOut, uint256 actualOut) internal view {
        (bool okCreator, bytes memory dataCreator) = HOOK_E5E7.staticcall(
            abi.encodeWithSelector(bytes4(0xad091230), poolId)
        );
        (bool okFee, bytes memory dataFee) = HOOK_E5E7.staticcall(
            abi.encodeWithSelector(bytes4(0xea26abcf))
        );

        if (okCreator && dataCreator.length >= 256 && okFee && dataFee.length >= 32) {
            uint256 creatorBps;
            assembly {
                // Word 7 (0-indexed) starts at 32 + 7*32 = 256
                creatorBps := mload(add(dataCreator, 256))
            }
            uint256 hookFeeBps = abi.decode(dataFee, (uint256));
            uint256 cutCreator = (pureOut * creatorBps) / 10000;
            uint256 cutHook = (pureOut * hookFeeBps) / 10000;
            uint256 expectedOut = pureOut > (cutCreator + cutHook) ? pureOut - cutCreator - cutHook : 0;
            assertEq(actualOut, expectedOut, "Actual output matches 0xe5e7 model formula exact to 1 wei");
        } else {
            assertGt(actualOut, 0, "Hooked output > 0");
        }
    }
}
