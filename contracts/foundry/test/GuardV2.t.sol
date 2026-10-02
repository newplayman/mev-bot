// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ExecBaseV2} from "./ExecBaseV2.sol";
import {ArbExecutorV1} from "arb/ArbExecutorV1.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {
    MockV3PoolWithSlot0,
    MockPancakeV3PoolWithSlot0,
    MockPoolManagerV2,
    RevertingPool,
    ShortDataPool
} from "./mocks/MocksV2.sol";
import {MockV2Pair, MockERC20, MockMorpho, MockArbSys} from "./mocks/Mocks.sol";
import {PoolKey} from "arb/ExecSimArbV4.sol";

contract GuardV2Test is ExecBaseV2 {
    event ArbSkipped(uint8 guardIndex, uint256 observed);
    event ArbExecuted(
        address indexed tokenQuote,
        address indexed tokenBase,
        uint8 direction,
        uint256 amountIn,
        uint256 minProfit,
        uint256 realizedProfit
    );

    // -------------------------------------------------------------------------
    // 1. Kind 1 / 2 / 3: Inside -> Execute Arb, Outside -> ArbSkipped (No-op)
    // -------------------------------------------------------------------------

    function test_guard_v2_inside_executesArb() public {
        (, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honestV2();

        (uint112 r0, uint112 r1, ) = v2.getReserves();
        ArbExecutorV2.PoolGuard[] memory guards = new ArbExecutorV2.PoolGuard[](2);
        // Guard 0: V2 reserve0 within bounds
        guards[0] = ArbExecutorV2.PoolGuard({
            kind: 1,
            target: address(v2),
            poolId: bytes32(0),
            lo: uint256(r0) - 10e18,
            hi: uint256(r0) + 10e18,
            which: 0
        });
        // Guard 1: V2 reserve1 within bounds
        guards[1] = ArbExecutorV2.PoolGuard({
            kind: 1,
            target: address(v2),
            poolId: bytes32(0),
            lo: uint256(r1) - 10e18,
            hi: uint256(r1) + 10e18,
            which: 1
        });

        Bals memory bBefore = _bals(address(execV2));
        vm.expectEmit(true, true, false, false);
        emit ArbExecuted(address(Q), address(B), 1, 10e18, 0, 0);

        _runGuarded(p, guards);

        Bals memory bAfter = _bals(address(execV2));
        assertGt(bAfter.q, bBefore.q, "realized profit in quote");
        assertEq(bAfter.b, bBefore.b, "base token untouched");
    }

    function test_guard_v2_outside_skipsArb_andPreservesBalances() public {
        (, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honestV2();

        (uint112 r0, , ) = v2.getReserves();
        ArbExecutorV2.PoolGuard[] memory guards = new ArbExecutorV2.PoolGuard[](1);
        // Guard reserve0: current is r0, but set bounds strictly below r0
        guards[0] = ArbExecutorV2.PoolGuard({
            kind: 1,
            target: address(v2),
            poolId: bytes32(0),
            lo: uint256(r0) + 1,
            hi: uint256(r0) + 100e18,
            which: 0
        });

        Bals memory bBefore = _bals(address(execV2));
        uint256 morphoBalBefore = Q.balanceOf(MORPHO);

        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, uint256(r0));

        _runGuarded(p, guards);

        Bals memory bAfter = _bals(address(execV2));
        _assertEq(bAfter, bBefore, "exec balances must be strictly identical on skip");
        assertEq(Q.balanceOf(MORPHO), morphoBalBefore, "no morpho flash loan took place");
    }

    function test_guard_v3_inside_executesArb() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();

        uint160 pX96 = v3.sqrtPriceX96();
        ArbExecutorV2.PoolGuard[] memory guards = new ArbExecutorV2.PoolGuard[](1);
        guards[0] = ArbExecutorV2.PoolGuard({
            kind: 2,
            target: address(v3),
            poolId: bytes32(0),
            lo: uint256(pX96) - 1000,
            hi: uint256(pX96) + 1000,
            which: 0
        });

        Bals memory bBefore = _bals(address(execV2));
        _runGuarded(p, guards);
        Bals memory bAfter = _bals(address(execV2));
        assertGt(bAfter.q, bBefore.q, "arb executed profitably");
    }

    function test_guard_v3_outside_skipsArb() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();

        uint160 pX96 = v3.sqrtPriceX96();
        ArbExecutorV2.PoolGuard[] memory guards = new ArbExecutorV2.PoolGuard[](1);
        guards[0] = ArbExecutorV2.PoolGuard({
            kind: 2,
            target: address(v3),
            poolId: bytes32(0),
            lo: uint256(pX96) + 100,
            hi: uint256(pX96) + 1000,
            which: 0
        });

        Bals memory bBefore = _bals(address(execV2));
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, uint256(pX96));

        _runGuarded(p, guards);

        Bals memory bAfter = _bals(address(execV2));
        _assertEq(bAfter, bBefore, "balances strictly unchanged");
    }

    function test_guard_v4_inside_executesArb() public {
        PoolKey memory key = PoolKey({
            currency0: address(Q),
            currency1: address(B),
            fee: 500,
            tickSpacing: 10,
            hooks: address(0)
        });
        bytes32 pId = keccak256(abi.encode(key));
        uint160 targetPrice = 79228162514264337593543950336;

        MockPoolManagerV2(payable(PM)).setPoolSlot0(pId, targetPrice, 0, 0, 0);

        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(
            abi.encode(key),
            _v2Leg(address(v2), 30),
            address(Q),
            address(B),
            1,
            10e18,
            0
        );

        ArbExecutorV2.PoolGuard[] memory guards = new ArbExecutorV2.PoolGuard[](1);
        guards[0] = ArbExecutorV2.PoolGuard({
            kind: 3,
            target: PM,
            poolId: pId,
            lo: uint256(targetPrice) - 500,
            hi: uint256(targetPrice) + 500,
            which: 0
        });

        Bals memory bBefore = _bals(address(execV2));
        _runGuarded(p, guards);
        Bals memory bAfter = _bals(address(execV2));
        assertGt(bAfter.q, bBefore.q, "v4+v2 arb executed profitably");
    }

    function test_guard_v4_outside_skipsArb() public {
        PoolKey memory key = PoolKey({
            currency0: address(Q),
            currency1: address(B),
            fee: 500,
            tickSpacing: 10,
            hooks: address(0)
        });
        bytes32 pId = keccak256(abi.encode(key));
        uint160 targetPrice = 79228162514264337593543950336;

        MockPoolManagerV2(payable(PM)).setPoolSlot0(pId, targetPrice, 100, 20, 10);

        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(
            abi.encode(key),
            _v2Leg(address(v2), 30),
            address(Q),
            address(B),
            1,
            10e18,
            0
        );

        ArbExecutorV2.PoolGuard[] memory guards = new ArbExecutorV2.PoolGuard[](1);
        // Bounds set higher than current price
        guards[0] = ArbExecutorV2.PoolGuard({
            kind: 3,
            target: PM,
            poolId: pId,
            lo: uint256(targetPrice) + 1000,
            hi: uint256(targetPrice) + 5000,
            which: 0
        });

        Bals memory bBefore = _bals(address(execV2));
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, uint256(targetPrice));

        _runGuarded(p, guards);

        Bals memory bAfter = _bals(address(execV2));
        _assertEq(bAfter, bBefore, "balances strictly unchanged on v4 guard skip");
    }

    // -------------------------------------------------------------------------
    // 2. Gas Measurements & Assertions (≤ 45k total with 21k base fee)
    // -------------------------------------------------------------------------

    function test_gas_guard_failure_under_limit() public {
        (MockV3PoolWithSlot0 v3, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honestV2();

        // 1. Kind 1 (V2) guard fail
        (uint112 r0, , ) = v2.getReserves();
        ArbExecutorV2.PoolGuard[] memory gV2 = new ArbExecutorV2.PoolGuard[](1);
        gV2[0] = ArbExecutorV2.PoolGuard({
            kind: 1,
            target: address(v2),
            poolId: bytes32(0),
            lo: uint256(r0) + 100,
            hi: uint256(r0) + 200,
            which: 0
        });

        vm.prank(owner);
        uint256 gasBefore1 = gasleft();
        execV2.executeArbGuarded(p, gV2);
        uint256 execGas1 = gasBefore1 - gasleft();

        // 2. Kind 2 (V3) guard fail
        uint160 pX96 = v3.sqrtPriceX96();
        ArbExecutorV2.PoolGuard[] memory gV3 = new ArbExecutorV2.PoolGuard[](1);
        gV3[0] = ArbExecutorV2.PoolGuard({
            kind: 2,
            target: address(v3),
            poolId: bytes32(0),
            lo: uint256(pX96) + 100,
            hi: uint256(pX96) + 200,
            which: 0
        });

        vm.prank(owner);
        uint256 gasBefore2 = gasleft();
        execV2.executeArbGuarded(p, gV3);
        uint256 execGas2 = gasBefore2 - gasleft();

        // 3. Kind 3 (V4) guard fail
        PoolKey memory key = PoolKey({
            currency0: address(Q),
            currency1: address(B),
            fee: 500,
            tickSpacing: 10,
            hooks: address(0)
        });
        bytes32 pId = keccak256(abi.encode(key));
        MockPoolManagerV2(payable(PM)).setPoolSlot0(pId, 1000, 0, 0, 0);
        ArbExecutorV2.ArbPlan memory pV4 = _planV2(
            abi.encode(key),
            _v2Leg(address(v2), 30),
            address(Q),
            address(B),
            1,
            10e18,
            0
        );
        ArbExecutorV2.PoolGuard[] memory gV4 = new ArbExecutorV2.PoolGuard[](1);
        gV4[0] = ArbExecutorV2.PoolGuard({
            kind: 3,
            target: PM,
            poolId: pId,
            lo: 2000,
            hi: 3000,
            which: 0
        });

        vm.prank(owner);
        uint256 gasBefore3 = gasleft();
        execV2.executeArbGuarded(pV4, gV4);
        uint256 execGas3 = gasBefore3 - gasleft();

        // 4. 4 guards chaining: first 3 pass, 4th fails
        ArbExecutorV2.PoolGuard[] memory g4 = new ArbExecutorV2.PoolGuard[](4);
        g4[0] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        g4[1] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 1});
        g4[2] = ArbExecutorV2.PoolGuard({kind: 2, target: address(v3), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        g4[3] = ArbExecutorV2.PoolGuard({kind: 2, target: address(v3), poolId: bytes32(0), lo: uint256(pX96) + 10, hi: uint256(pX96) + 20, which: 0});

        vm.prank(owner);
        uint256 gasBefore4 = gasleft();
        execV2.executeArbGuarded(p, g4);
        uint256 execGas4 = gasBefore4 - gasleft();

        emit log_named_uint("Gas Kind 1 fail (exec)", execGas1);
        emit log_named_uint("Gas Kind 1 fail (total with 21k)", execGas1 + 21000);
        emit log_named_uint("Gas Kind 2 fail (exec)", execGas2);
        emit log_named_uint("Gas Kind 2 fail (total with 21k)", execGas2 + 21000);
        emit log_named_uint("Gas Kind 3 fail (exec)", execGas3);
        emit log_named_uint("Gas Kind 3 fail (total with 21k)", execGas3 + 21000);
        emit log_named_uint("Gas 4 guards (4th fail) (exec)", execGas4);
        emit log_named_uint("Gas 4 guards (4th fail) (total with 21k)", execGas4 + 21000);

        // Core assertions: execution gas + 21k base fee must be <= 45,000
        assertLe(execGas1 + 21000, 45000, "kind 1 fail total gas <= 45,000");
        assertLe(execGas2 + 21000, 45000, "kind 2 fail total gas <= 45,000");
        assertLe(execGas3 + 21000, 45000, "kind 3 fail total gas <= 45,000");
        assertLe(execGas4 + 21000, 45000, "4 guards fail total gas <= 45,000");
    }

    function test_gas_overhead_when_guards_pass() public {
        (MockV3PoolWithSlot0 v3, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honestV2();

        // Convert plan to V1 plan
        ArbExecutorV1.ArbPlan memory pV1 = ArbExecutorV1.ArbPlan({
            legA: p.legA,
            legB: p.legB,
            tokenQuote: p.tokenQuote,
            tokenBase: p.tokenBase,
            direction: p.direction,
            amountIn: p.amountIn,
            minProfit: p.minProfit,
            deadline: p.deadline,
            maxBlockNumber: p.maxBlockNumber
        });

        // Warmup execution on both contracts to ensure warm storage and addresses
        vm.prank(owner);
        exec.executeArb(pV1);
        vm.prank(owner);
        execV2.executeArb(p);

        // Baseline measurement: V1 executeArb (warm)
        vm.prank(owner);
        uint256 g0 = gasleft();
        exec.executeArb(pV1);
        uint256 gasV1Warm = g0 - gasleft();

        // V2 executeArb (warm, no guards)
        vm.prank(owner);
        uint256 g1 = gasleft();
        execV2.executeArb(p);
        uint256 gasV2NoGuards = g1 - gasleft();

        // V2 executeArbGuarded (warm, 2 guards pass)
        (uint112 r0, , ) = v2.getReserves();
        uint160 pX96 = v3.sqrtPriceX96();
        ArbExecutorV2.PoolGuard[] memory guards = new ArbExecutorV2.PoolGuard[](2);
        guards[0] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: uint256(r0) - 1e18, hi: uint256(r0) + 1e18, which: 0});
        guards[1] = ArbExecutorV2.PoolGuard({kind: 2, target: address(v3), poolId: bytes32(0), lo: uint256(pX96) - 100, hi: uint256(pX96) + 100, which: 0});

        vm.prank(owner);
        uint256 g2 = gasleft();
        execV2.executeArbGuarded(p, guards);
        uint256 gasV2Guarded = g2 - gasleft();

        emit log_named_uint("V1 executeArb (warm) gas", gasV1Warm);
        emit log_named_uint("V2 executeArb (warm, no guards) gas", gasV2NoGuards);
        emit log_named_uint("V2 executeArbGuarded (warm, 2 guards pass) gas", gasV2Guarded);

        uint256 extraOverheadVsV1 = gasV2Guarded > gasV1Warm ? gasV2Guarded - gasV1Warm : 0;
        uint256 extraOverheadVsV2Plain = gasV2Guarded > gasV2NoGuards ? gasV2Guarded - gasV2NoGuards : 0;
        emit log_named_uint("Extra gas vs V1 executeArb", extraOverheadVsV1);
        emit log_named_uint("Extra gas vs V2 executeArb (pure guard check cost)", extraOverheadVsV2Plain);
    }

    // -------------------------------------------------------------------------
    // 3. Staticcall Failure or Short Data -> Skip without Revert
    // -------------------------------------------------------------------------

    function test_staticcall_revert_skips_not_reverts() public {
        RevertingPool rev = new RevertingPool();
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);

        // Plan legs point to rev and v2
        ArbExecutorV2.ArbPlan memory p = _planV2(_v3Leg(address(rev)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);

        ArbExecutorV2.PoolGuard[] memory guards = new ArbExecutorV2.PoolGuard[](1);
        guards[0] = ArbExecutorV2.PoolGuard({
            kind: 2,
            target: address(rev),
            poolId: bytes32(0),
            lo: 0,
            hi: type(uint256).max,
            which: 0
        });

        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, 0);

        (bool ok, ) = _tryRunGuarded(p, guards);
        assertTrue(ok, "transaction must succeed with status=1 on staticcall failure");
    }

    function test_staticcall_short_data_skips_not_reverts() public {
        ShortDataPool shortP = new ShortDataPool();
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);

        ArbExecutorV2.ArbPlan memory p = _planV2(_v3Leg(address(shortP)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);

        ArbExecutorV2.PoolGuard[] memory guards = new ArbExecutorV2.PoolGuard[](1);
        guards[0] = ArbExecutorV2.PoolGuard({
            kind: 2,
            target: address(shortP),
            poolId: bytes32(0),
            lo: 0,
            hi: type(uint256).max,
            which: 0
        });

        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, 0);

        (bool ok, ) = _tryRunGuarded(p, guards);
        assertTrue(ok, "must succeed with status=1 when staticcall returns truncated data");
    }

    function test_staticcall_eoa_empty_skips_not_reverts() public {
        address emptyEoa = makeAddr("emptyPool");
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);

        ArbExecutorV2.ArbPlan memory p = _planV2(_v3Leg(emptyEoa), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);

        ArbExecutorV2.PoolGuard[] memory guards = new ArbExecutorV2.PoolGuard[](1);
        guards[0] = ArbExecutorV2.PoolGuard({
            kind: 2,
            target: emptyEoa,
            poolId: bytes32(0),
            lo: 0,
            hi: type(uint256).max,
            which: 0
        });

        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, 0);

        (bool ok, ) = _tryRunGuarded(p, guards);
        assertTrue(ok, "must succeed with status=1 on empty staticcall response");
    }

    // -------------------------------------------------------------------------
    // 4. BAD_GUARD & GUARD_NOT_IN_PLAN Reverts
    // -------------------------------------------------------------------------

    function test_badGuard_kindZero_reverts() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 0, target: address(v3), poolId: bytes32(0), lo: 0, hi: 100, which: 0});

        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "BAD_GUARD");
    }

    function test_badGuard_kindTooHigh_reverts() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 4, target: address(v3), poolId: bytes32(0), lo: 0, hi: 100, which: 0});

        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "BAD_GUARD");
    }

    function test_badGuard_loGreaterThanHi_reverts() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 2, target: address(v3), poolId: bytes32(0), lo: 101, hi: 100, which: 0});

        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "BAD_GUARD");
    }

    function test_badGuard_tooManyGuards_reverts() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](5);
        for (uint256 i = 0; i < 5; i++) {
            g[i] = ArbExecutorV2.PoolGuard({kind: 2, target: address(v3), poolId: bytes32(0), lo: 0, hi: 100, which: 0});
        }

        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "BAD_GUARD");
    }

    function test_badGuard_v2_whichTooHigh_reverts() public {
        (, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honestV2();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: 0, hi: 100, which: 2});

        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "BAD_GUARD");
    }

    function test_guardNotInPlan_wrongTarget_reverts() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        address outsidePool = makeAddr("outsidePool");

        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 2, target: outsidePool, poolId: bytes32(0), lo: 0, hi: 100, which: 0});

        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "GUARD_NOT_IN_PLAN");
    }

    function test_guardNotInPlan_v4_wrongPoolId_reverts() public {
        PoolKey memory key = PoolKey({currency0: address(Q), currency1: address(B), fee: 500, tickSpacing: 10, hooks: address(0)});
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(abi.encode(key), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);

        bytes32 wrongPoolId = keccak256("wrongPool");
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 3, target: PM, poolId: wrongPoolId, lo: 0, hi: 100, which: 0});

        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "GUARD_NOT_IN_PLAN");
    }

    function test_guardNotInPlan_v4_targetNotPM_reverts() public {
        PoolKey memory key = PoolKey({currency0: address(Q), currency1: address(B), fee: 500, tickSpacing: 10, hooks: address(0)});
        bytes32 pId = keccak256(abi.encode(key));
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(abi.encode(key), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);

        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 3, target: makeAddr("fakePM"), poolId: pId, lo: 0, hi: 100, which: 0});

        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "GUARD_NOT_IN_PLAN");
    }

    // -------------------------------------------------------------------------
    // 5. Access, Paused, Reentrancy & Pre-Guard Expiries
    // -------------------------------------------------------------------------

    function test_executeArbGuarded_onlyOwner() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](0);

        vm.prank(attacker);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeCall(execV2.executeArbGuarded, (p, g))
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "ONLY_OWNER");
    }

    function test_executeArbGuarded_paused() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](0);

        vm.prank(owner);
        execV2.setPaused(true);

        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "PAUSED");
    }

    function test_executeArbGuarded_expired_reverts_before_guard() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        p.deadline = block.timestamp - 1;

        // Even with an invalid guard, EXPIRED must take precedence
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 99, target: address(v3), poolId: bytes32(0), lo: 100, hi: 50, which: 0});

        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "EXPIRED");
    }

    function test_executeArbGuarded_blockTooHigh_reverts_before_guard() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        p.maxBlockNumber = BLOCK_NOW - 1;

        // Even with an invalid guard, BLOCK_TOO_HIGH must take precedence
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 99, target: address(v3), poolId: bytes32(0), lo: 100, hi: 50, which: 0});

        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "BLOCK_TOO_HIGH");
    }

    // -------------------------------------------------------------------------
    // 6. Fuzz: lo / hi / observed Consistency and Balance Immutability
    // -------------------------------------------------------------------------

    function testFuzz_guard_decision_and_balance_immutability(
        uint112 rawLo,
        uint112 rawHi,
        uint112 observed
    ) public {
        vm.assume(rawLo <= rawHi);

        MockV3PoolWithSlot0 v3 = _mkV3WithSlot0(address(Q), address(B), 10000, 10000, 0, 1_000_000e18, uint160(observed));
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);

        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({
            kind: 2,
            target: address(v3),
            poolId: bytes32(0),
            lo: uint256(rawLo),
            hi: uint256(rawHi),
            which: 0
        });

        Bals memory bBefore = _bals(address(execV2));

        if (observed < rawLo || observed > rawHi) {
            vm.expectEmit(false, false, false, true);
            emit ArbSkipped(0, uint256(observed));
            _runGuarded(p, g);

            Bals memory bAfter = _bals(address(execV2));
            _assertEq(bAfter, bBefore, "balances strictly unchanged on fuzz skip");
        } else {
            _runGuarded(p, g);
            Bals memory bAfter = _bals(address(execV2));
            assertGt(bAfter.q, bBefore.q, "arb executed profitably when guard inside");
        }
    }

    // -------------------------------------------------------------------------
    // 7. V4 Slot Derivation & extsload Storage Layout Verification
    // -------------------------------------------------------------------------

    function test_v4_slot_derivation_and_extsload() public {
        bytes32 poolId = keccak256("testPoolV4");
        uint160 expectedSqrtPrice = 1234567890123456789;
        int24 tickVal = -120;
        uint24 protoFee = 500;
        uint24 lpFee = 3000;

        // Write directly using mock that follows v4-core slot 6 State layout
        MockPoolManagerV2(payable(PM)).setPoolSlot0(poolId, expectedSqrtPrice, tickVal, protoFee, lpFee);

        bytes32 derivedSlot = keccak256(abi.encode(poolId, bytes32(uint256(6))));
        bytes32 rawWord = MockPoolManagerV2(payable(PM)).extsload(derivedSlot);

        // Lower 160 bits must strictly equal expectedSqrtPrice
        uint160 extractedPrice = uint160(uint256(rawWord));
        assertEq(extractedPrice, expectedSqrtPrice, "extsload extracted lower 160 bits match sqrtPrice");

        // High bits must be non-zero (proving tick/fees were stored and masked correctly)
        assertGt(uint256(rawWord) >> 160, 0, "higher bits contain non-zero tick/fees");
    }

    // -------------------------------------------------------------------------
    // 8. Pancake V3 Style slot0 (uint32 feeProtocol, differing layout) Compatibility
    // -------------------------------------------------------------------------

    function test_pancakeV3_slot0_compatible() public {
        uint160 targetPrice = 79228162514264337593543950336;
        MockPancakeV3PoolWithSlot0 pv3 = _mkPancakeV3WithSlot0(
            address(Q),
            address(B),
            10000,
            10000,
            0,
            1_000_000e18,
            targetPrice
        );
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(_v3Leg(address(pv3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);

        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({
            kind: 2,
            target: address(pv3),
            poolId: bytes32(0),
            lo: uint256(targetPrice) - 100,
            hi: uint256(targetPrice) + 100,
            which: 0
        });

        Bals memory bBefore = _bals(address(execV2));
        _runGuarded(p, g);
        Bals memory bAfter = _bals(address(execV2));
        assertGt(bAfter.q, bBefore.q, "pancake v3 arb executed successfully through low-level staticcall");
    }
}
