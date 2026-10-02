// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Vm} from "forge-std/Vm.sol";
import {ExecBaseV2Ported} from "./ExecBase.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {
    MockERC20,
    MockWETH,
    MockArbSys,
    MockV3Pool,
    MockV2Pair,
    MockPoolManager,
    MockMorpho,
    TK
} from "./mocks/Mocks.sol";

/// Happy paths across every venue combination + every guard of executeArb (deadline, ArbSys block,
/// zero amount, minProfit floor with atomic rollback, repay shortfall, malformed legs).
contract V2PortedFlowsTest is ExecBaseV2Ported {
    // ------------------------------------------------------------- helpers

    function _snapWorld(address[] memory a) internal view returns (bytes32 h) {
        Bals[] memory all = new Bals[](a.length);
        for (uint256 i; i < a.length; i++) all[i] = _bals(a[i]);
        h = keccak256(abi.encode(all));
    }

    function _profitOf(ArbExecutorV2.ArbPlan memory p) internal returns (uint256) {
        uint256 s = vm.snapshotState();
        uint256 before_ = TK.bal(p.tokenQuote, address(exec));
        _run(p);
        uint256 profit = TK.bal(p.tokenQuote, address(exec)) - before_;
        vm.revertToState(s);
        return profit;
    }

    function _runAndCheckProfit(ArbExecutorV2.ArbPlan memory p, string memory tag)
        internal
        returns (uint256 profit)
    {
        Bals memory e0 = _bals(address(exec));
        uint256 morphoQ0 = Q.balanceOf(MORPHO);
        uint256 morphoW0 = MockERC20(WETH).balanceOf(MORPHO);
        vm.recordLogs();
        _run(p);
        Vm.Log[] memory logs = vm.getRecordedLogs();
        Bals memory e1 = _bals(address(exec));

        // ArbExecuted event is the last log emitted by the executor
        Vm.Log memory last = logs[logs.length - 1];
        assertEq(last.emitter, address(exec), tag);
        assertEq(last.topics[0], keccak256("ArbExecuted(address,address,uint8,uint256,uint256,uint256)"), tag);
        (, , , uint256 realized) = abi.decode(last.data, (uint8, uint256, uint256, uint256));

        profit = TK.bal(p.tokenQuote, address(exec)) - (p.tokenQuote == address(0) ? e0.eth : e0.q);
        assertGt(profit, 0, string.concat(tag, ": profit>0"));
        assertEq(realized, profit, string.concat(tag, ": event profit == balance delta"));
        // flash loan is repaid exactly (zero-fee Morpho) and nothing else moved
        assertEq(Q.balanceOf(MORPHO), morphoQ0, string.concat(tag, ": morpho Q"));
        assertEq(MockERC20(WETH).balanceOf(MORPHO), morphoW0, string.concat(tag, ": morpho WETH"));
        assertEq(e1.b, e0.b, string.concat(tag, ": B unchanged"));
        assertEq(e1.x, e0.x, string.concat(tag, ": X unchanged"));
        if (p.tokenQuote != address(0)) {
            assertEq(e1.w, e0.w, string.concat(tag, ": WETH unchanged"));
            assertEq(e1.eth, e0.eth, string.concat(tag, ": ETH unchanged"));
        } else {
            assertEq(e1.q, e0.q, string.concat(tag, ": Q unchanged"));
            assertEq(e1.w, e0.w, string.concat(tag, ": WETH unchanged"));
        }
        // allowance fully consumed
        assertEq(Q.allowance(address(exec), MORPHO), 0, string.concat(tag, ": no residual allowance Q"));
    }

    // ------------------------------------------------------------- happy paths

    function test_happy_v3_then_v2_direction1() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        uint256 profit = _runAndCheckProfit(p, "v3->v2");
        assertGt(profit, 0.8e18);
        assertLt(profit, 0.9e18);
    }

    function test_happy_direction2_runsLegBFirst() public {
        MockV3Pool v3 = _mkV3(address(Q), address(B), 10000, 10000, 0, 1_000_000e18);
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        // legA = V2 (B->Q, executed second), legB = V3 (Q->B, executed first)
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v2Leg(address(v2), 30), _v3Leg(address(v3)), address(Q), address(B), 2, 10e18, 0);
        _runAndCheckProfit(p, "dir2");
        assertEq(v3.swapCount(), 1);
    }

    function test_happy_v3Leg_20byteEncoding_andReversedTokenOrder() public {
        // token0 = B, token1 = Q  => leg1 is oneForZero; 20-byte packed address leg encoding
        MockV3Pool v3 = _mkV3(address(B), address(Q), 10000, 10000, 1_000_000e18, 0);
        MockV2Pair v2 = _mkV2(address(Q), address(B), 1100e18, 1000e18);
        ArbExecutorV2.ArbPlan memory p = _plan(
            abi.encodePacked(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0
        );
        assertEq(p.legA.length, 20);
        _runAndCheckProfit(p, "20B/rev");
    }

    function test_happy_v3_then_v4_exactProfit() public {
        MockV3Pool v3 = _mkV3(address(Q), address(B), 10000, 10000, 0, 1_000_000e18);
        MockPoolManager(payable(PM)).setRates(10000, 11000);
        // key: currency0 = Q, currency1 = B  -> leg2 sells B (currency1) for Q: oneForZero at rate 1.1
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v3Leg(address(v3)), _v4Leg(address(Q), address(B)), address(Q), address(B), 1, 10e18, 0);
        uint256 profit = _runAndCheckProfit(p, "v3->v4");
        assertEq(profit, 1e18);
    }

    function test_happy_v4_then_v2_bothCurrencyOrders() public {
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        MockPoolManager(payable(PM)).setRates(10000, 10000);
        // order 1: currency0 = Q (leg1 zeroForOne)
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v4Leg(address(Q), address(B)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        uint256 s = vm.snapshotState();
        _runAndCheckProfit(p, "v4(c0=Q)");
        vm.revertToState(s);
        // order 2: currency0 = B (leg1 oneForZero)
        p = _plan(_v4Leg(address(B), address(Q)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        _runAndCheckProfit(p, "v4(c0=B)");
    }

    function test_happy_ethQuote_v3_then_v4Native() public {
        // quote = native ETH (borrow WETH, unwrap), leg1 V3(WETH,B), leg2 V4 native(ETH,B) at 1.2
        MockV3Pool v3 = _mkV3(WETH, address(B), 10000, 10000, 0, 1_000_000e18);
        MockPoolManager(payable(PM)).setRates(10000, 12000);
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v3Leg(address(v3)), _v4Leg(address(0), address(B)), address(0), address(B), 1, 1e18, 0);
        uint256 profit = _runAndCheckProfit(p, "eth: v3->v4native");
        assertEq(profit, 0.2e18);
    }

    function test_happy_ethQuote_v4Native_then_v3() public {
        MockPoolManager(payable(PM)).setRates(10000, 10000);
        // leg2: V3 (B, WETH) at 1.2 B->WETH, the output WETH is unwrapped to ETH by _adaptTokenOut
        MockV3Pool v3 = _mkV3(address(B), WETH, 12000, 10000, 0, 1000e18);
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v4Leg(address(0), address(B)), _v3Leg(address(v3)), address(0), address(B), 1, 1e18, 0);
        uint256 profit = _runAndCheckProfit(p, "eth: v4native->v3");
        assertEq(profit, 0.2e18);
    }

    function test_happy_usdtStyleNoReturnQuoteToken() public {
        Q.setFlags(true, false);
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        _runAndCheckProfit(p, "noReturn Q");
    }

    // ------------------------------------------------------------- minProfit floor (atomic)

    function test_minProfit_boundary_exactPasses_oneWeiMoreRollsBack() public {
        (MockV3Pool v3, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honest();
        uint256 profit = _profitOf(p);
        assertGt(profit, 0);

        // minProfit == realized profit => passes
        p.minProfit = profit;
        uint256 s = vm.snapshotState();
        _run(p);
        vm.revertToState(s);

        // minProfit == profit + 1 => whole tx reverts and NOTHING moved anywhere
        p.minProfit = profit + 1;
        address[] memory world = new address[](6);
        world[0] = address(exec);
        world[1] = MORPHO;
        world[2] = PM;
        world[3] = address(v3);
        world[4] = address(v2);
        world[5] = owner;
        bytes32 h0 = _snapWorld(world);
        vm.prank(owner);
        vm.expectRevert("INSUFFICIENT_PROFIT");
        exec.executeArb(p);
        assertEq(_snapWorld(world), h0, "no balance moved anywhere");
        assertEq(Q.allowance(address(exec), MORPHO), 0);
        assertEq(v3.swapCount(), 0, "pool swap rolled back");
    }

    function test_minProfit_overflowingFloor_reverts() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        p.minProfit = type(uint256).max; // balanceBefore + minProfit overflows -> panic, still a clean revert
        Bals memory e0 = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert(); // Panic(0x11)
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "exec");
    }

    function test_unprofitable_withSeededBalance_revertsINSUFFICIENT_PROFIT_notSilentLoss() public {
        // V2 priced against us: the leg-2 output is < amountIn. The executor's own seeded Q would let the
        // Morpho repayment succeed, but the final floor (balanceAfter >= before + minProfit) must still revert.
        MockV3Pool v3 = _mkV3(address(Q), address(B), 10000, 10000, 0, 1_000_000e18);
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 900e18);
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        Bals memory e0 = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert("INSUFFICIENT_PROFIT");
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "exec");
    }

    function test_unprofitable_noSeed_revertsRepayShortfall() public {
        vm.prank(owner);
        exec.withdraw(address(Q), type(uint256).max);
        MockV3Pool v3 = _mkV3(address(Q), address(B), 10000, 10000, 0, 1_000_000e18);
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 900e18);
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        vm.prank(owner);
        vm.expectRevert("INSUFFICIENT_QUOTE_FOR_REPAY");
        exec.executeArb(p);
        assertEq(Q.balanceOf(address(exec)), 0);
        assertEq(Q.balanceOf(MORPHO), 1_000_000e18);
    }

    // ------------------------------------------------------------- deadline & ArbSys block

    function test_deadline_boundaryAndExpiry() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        uint256 s = vm.snapshotState();
        vm.warp(p.deadline); // == deadline is still valid
        _run(p);
        vm.revertToState(s);

        vm.warp(p.deadline + 1);
        Bals memory e0 = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert("EXPIRED");
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "exec");
    }

    function test_maxBlockNumber_usesArbSys_boundaryAndExpiry() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        uint256 s = vm.snapshotState();
        MockArbSys(ARBSYS).setBlock(p.maxBlockNumber); // equal passes
        _run(p);
        vm.revertToState(s);

        MockArbSys(ARBSYS).setBlock(p.maxBlockNumber + 1);
        Bals memory e0 = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert("BLOCK_TOO_HIGH");
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "exec");
    }

    function test_maxBlockNumber_ignoresSolidityBlockNumber() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        // Huge block.number (like an L1-derived value would be) must NOT matter: only ArbSys does.
        uint256 s = vm.snapshotState();
        vm.roll(10_000_000_000);
        _run(p); // ArbSys still says 500 <= maxBlockNumber
        vm.revertToState(s);

        // And a tiny block.number cannot rescue an expired ArbSys height.
        vm.roll(1);
        MockArbSys(ARBSYS).setBlock(p.maxBlockNumber + 1);
        vm.prank(owner);
        vm.expectRevert("BLOCK_TOO_HIGH");
        exec.executeArb(p);
    }

    function test_arbSysMissing_failsClosed() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        vm.etch(ARBSYS, "");
        Bals memory e0 = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert(); // call to a no-code address => abi decode / extcodesize revert
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "exec");
    }

    function test_zeroAmountIn_reverts() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        p.amountIn = 0;
        vm.prank(owner);
        vm.expectRevert("ZERO_AMOUNT_IN");
        exec.executeArb(p);
    }

    // ------------------------------------------------------------- malformed / hostile legs (all roll back)

    function _expectPlanRevert(ArbExecutorV2.ArbPlan memory p, string memory reason) internal {
        Bals memory e0 = _bals(address(exec));
        uint256 morphoQ = Q.balanceOf(MORPHO);
        vm.prank(owner);
        vm.expectRevert(bytes(reason));
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, reason);
        assertEq(Q.balanceOf(MORPHO), morphoQ, "morpho unchanged");
    }

    function test_leg_invalidV3Length() public {
        (, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honest();
        p = _plan(hex"01020304050607", _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        _expectPlanRevert(p, "INVALID_V3_LEG_LENGTH");
    }

    function test_leg_v2BadKindAndFee() public {
        (MockV3Pool v3, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honest();
        p = _plan(_v3Leg(address(v3)), abi.encode(uint8(3), address(v2), uint16(30)), address(Q), address(B), 1, 10e18, 0);
        _expectPlanRevert(p, "INVALID_V2_LEG_KIND");
        p = _plan(_v3Leg(address(v3)), _v2Leg(address(v2), 10000), address(Q), address(B), 1, 10e18, 0);
        _expectPlanRevert(p, "INVALID_V2_FEE_BPS");
    }

    function test_leg_tokenNotInPool() public {
        (, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honest();
        MockV3Pool wrong = _mkV3(address(B), address(X), 10000, 10000, 1e24, 1e24);
        p = _plan(_v3Leg(address(wrong)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        _expectPlanRevert(p, "TOKEN_NOT_IN_V3_POOL");

        MockV3Pool v3 = _mkV3(address(Q), address(B), 10000, 10000, 0, 1e24);
        MockV2Pair wrong2 = _mkV2(address(X), address(Q), 1000e18, 1000e18); // does not contain tokenIn=B
        p = _plan(_v3Leg(address(v3)), _v2Leg(address(wrong2), 30), address(Q), address(B), 1, 10e18, 0);
        _expectPlanRevert(p, "TOKEN_NOT_IN_V2_PAIR");
    }

    function test_leg_v2EmptyReserves() public {
        MockV3Pool v3 = _mkV3(address(Q), address(B), 10000, 10000, 0, 1e24);
        MockV2Pair v2 = new MockV2Pair(address(B), address(Q)); // never synced: zero reserves
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        _expectPlanRevert(p, "V2_ZERO_RESERVES");
    }

    function test_leg_v2FeeUnderstated_pairKCheckRollsBack() public {
        (MockV3Pool v3, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honest();
        v2.setFee(100); // real fee 1% but leg says 0.30%
        p = _plan(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        _expectPlanRevert(p, "K");
    }

    function test_leg_v2StealsInput_noOutput_rollsBack() public {
        (MockV3Pool v3, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honest();
        v2.setSteal(true);
        p = _plan(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        _expectPlanRevert(p, "V2_ZERO_RECEIVED");
    }

    function test_leg_v2UnderDelivers_failsProfitFloor() public {
        (MockV3Pool v3, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honest();
        v2.setOutBps(5000);
        p = _plan(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        _expectPlanRevert(p, "INSUFFICIENT_PROFIT");
    }

    function test_leg_v3ZeroOutput_rollsBack() public {
        MockV3Pool v3 = _mkV3(address(Q), address(B), 10000, 10000, 0, 1e24);
        v3.setOutBps(0);
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        _expectPlanRevert(p, "V3_ZERO_RECEIVED");
    }
}
