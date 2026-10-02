// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ExecBaseV2Ported} from "./ExecBase.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {
    MockERC20,
    MockV3Pool,
    MockV2Pair,
    MockPoolManager,
    MockMorpho,
    CallbackAccomplice,
    TK
} from "./mocks/Mocks.sol";

/// Callback authentication: Morpho flash-loan callback, V3-style swap callbacks (F1 + F1 follow-up),
/// V4 unlock callback and the F2 exact-input settlement assertions.
contract V2PortedCallbacksTest is ExecBaseV2Ported {
    uint256 internal constant A = 10e18;

    string[6] internal sigs = [
        "uniswapV3SwapCallback(int256,int256,bytes)",
        "pancakeV3SwapCallback(int256,int256,bytes)",
        "algebraSwapCallback(int256,int256,bytes)",
        "ramsesV3SwapCallback(int256,int256,bytes)",
        "ramsesSwapCallback(int256,int256,bytes)",
        "swapCallback(int256,int256,bytes)"
    ];

    /// Q -> B on a (possibly malicious) V3 pool, then B -> Q on an honest V2 pair.
    function _mal() internal returns (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) {
        v3 = _mkV3(address(Q), address(B), 10000, 10000, 0, 1_000_000e18);
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        p = _plan(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, A, 0);
    }

    function _expectRevertAtomic(ArbExecutorV2.ArbPlan memory p, string memory reason, MockV3Pool v3) internal {
        Bals memory e0 = _bals(address(exec));
        Bals memory p0 = _bals(address(v3));
        vm.prank(owner);
        vm.expectRevert(bytes(reason));
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "executor unchanged");
        _assertEq(_bals(address(v3)), p0, "malicious pool received nothing");
        assertEq(Q.allowance(address(exec), MORPHO), 0);
    }

    // =========================================================== Morpho callback

    function test_morphoCallback_onlyMorpho() public {
        (, ArbExecutorV2.ArbPlan memory p) = _mal();
        vm.prank(attacker);
        vm.expectRevert("ONLY_MORPHO");
        exec.onMorphoFlashLoan(A, abi.encode(p));
        vm.prank(owner);
        vm.expectRevert("ONLY_MORPHO");
        exec.onMorphoFlashLoan(A, abi.encode(p));
    }

    function test_morphoCallback_rejectedWhenNotInsideExecuteArb() public {
        (, ArbExecutorV2.ArbPlan memory p) = _mal();
        Bals memory e0 = _bals(address(exec));
        vm.prank(MORPHO); // even the genuine Morpho address
        vm.expectRevert("UNEXPECTED_FLASHLOAN");
        exec.onMorphoFlashLoan(A, abi.encode(p));
        _assertEq(_bals(address(exec)), e0, "exec");
    }

    function test_morphoCallback_thirdPartyCannotTargetExecutorViaMorpho() public {
        (, ArbExecutorV2.ArbPlan memory p) = _mal();
        vm.prank(attacker);
        vm.expectRevert("UNEXPECTED_FLASHLOAN");
        MockMorpho(MORPHO).flashLoanTo(address(exec), A, abi.encode(p));
    }

    function test_morphoCallback_flagClearedAfterSuccessfulArb() public {
        (, ArbExecutorV2.ArbPlan memory p) = _mal();
        _run(p);
        vm.prank(MORPHO);
        vm.expectRevert("UNEXPECTED_FLASHLOAN");
        exec.onMorphoFlashLoan(A, abi.encode(p));
    }

    function test_morphoCallback_assetsMustEqualPlanAmount() public {
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        MockMorpho(MORPHO).setSkew(1);
        _expectRevertAtomic(p, "AMOUNT_MISMATCH", v3);
    }

    // =========================================================== V3 callbacks: authentication

    function test_v3Callbacks_rejectedWhenNoSwapInFlight() public {
        address[4] memory callers = [attacker, owner, MORPHO, PM];
        for (uint256 c; c < callers.length; c++) {
            for (uint256 i; i < sigs.length; i++) {
                vm.prank(callers[c]);
                (bool ok, bytes memory ret) = address(exec).call(
                    abi.encodeWithSelector(bytes4(keccak256(bytes(sigs[i]))), int256(1), int256(-1), bytes(""))
                );
                assertFalse(ok, sigs[i]);
                assertEq(_errStr(ret), "UNEXPECTED_CALLBACK_POOL", sigs[i]);
            }
            vm.prank(callers[c]);
            (bool ok2, bytes memory ret2) =
                address(exec).call(abi.encodeWithSelector(0xdeadbeef, int256(1), int256(-1), bytes("")));
            assertFalse(ok2);
            assertEq(_errStr(ret2), "UNEXPECTED_CALLBACK_POOL");
        }
    }

    function test_v3Callbacks_fakePoolContractRejected_evenWithPlausibleDeltas() public {
        MockV3Pool fake = _mkV3(address(Q), address(B), 10000, 10000, 1e24, 1e24);
        Bals memory e0 = _bals(address(exec));
        for (uint256 i; i < sigs.length; i++) {
            vm.prank(address(fake));
            (bool ok, bytes memory ret) = address(exec).call(
                abi.encodeWithSelector(bytes4(keccak256(bytes(sigs[i]))), int256(e0.q), int256(0), bytes(""))
            );
            assertFalse(ok);
            assertEq(_errStr(ret), "UNEXPECTED_CALLBACK_POOL");
        }
        _assertEq(_bals(address(exec)), e0, "exec");
        assertEq(Q.balanceOf(address(fake)), 1e24, "fake pool received nothing");
    }

    function test_v3_accomplice_callbackFromThirdPartyDuringSwapRejected() public {
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        v3.setAccomplice(address(new CallbackAccomplice()));
        v3.setEnforcePay(false);
        _expectRevertAtomic(p, "UNEXPECTED_CALLBACK_POOL", v3);
    }

    // =========================================================== F1: pool-reported amounts / sides

    function test_F1_overclaimedAmount_reverts() public {
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        int256[5] memory claims = [
            int256(A + 1),
            int256(A - 1),
            int256(SEED_Q + A), // the executor's entire Q balance at callback time
            int256(1_000_000e18),
            type(int256).max
        ];
        for (uint256 i; i < claims.length; i++) {
            v3.setClaim(true, claims[i], -int256(A));
            v3.setEnforcePay(false);
            _expectRevertAtomic(p, "V3_CALLBACK_AMOUNT_MISMATCH", v3);
        }
    }

    function test_F1_wrongSideAndOtherDelta_revert() public {
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        v3.setEnforcePay(false);
        // zeroForOne leg (Q = token0): payment demanded on token1 side only
        v3.setClaim(true, 0, int256(A));
        _expectRevertAtomic(p, "V3_CALLBACK_NO_PAY_DELTA", v3);
        v3.setClaim(true, -int256(A), int256(A));
        _expectRevertAtomic(p, "V3_CALLBACK_NO_PAY_DELTA", v3);
        // exact pay on the right side but ALSO asks for the other token
        v3.setClaim(true, int256(A), int256(1));
        _expectRevertAtomic(p, "V3_CALLBACK_UNEXPECTED_OTHER_DELTA", v3);
        // zero / negative pay delta
        v3.setClaim(true, 0, 0);
        _expectRevertAtomic(p, "V3_CALLBACK_NO_PAY_DELTA", v3);
        v3.setClaim(true, -1, -1);
        _expectRevertAtomic(p, "V3_CALLBACK_NO_PAY_DELTA", v3);
    }

    function test_F1_wrongSide_whenQuoteIsToken1() public {
        // token0 = B, token1 = Q  => oneForZero: the only authorised pay side is amount1
        MockV3Pool v3 = _mkV3(address(B), address(Q), 10000, 10000, 1_000_000e18, 0);
        MockV2Pair v2 = _mkV2(address(Q), address(B), 1100e18, 1000e18);
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, A, 0);
        v3.setEnforcePay(false);
        v3.setClaim(true, int256(A), 0); // demands payment on token0 (B) side
        _expectRevertAtomic(p, "V3_CALLBACK_NO_PAY_DELTA", v3);
        v3.setClaim(true, int256(1), int256(A)); // right side, extra demand on token0
        _expectRevertAtomic(p, "V3_CALLBACK_UNEXPECTED_OTHER_DELTA", v3);
    }

    function test_F1_poolReportsDifferentTokenPair_cannotRedirectPaymentToOtherToken() public {
        // The pool advertises (X, Q) instead of (Q, B). The executor decides tokenIn = Q (the pool's token1,
        // oneForZero) BEFORE the swap, and the callback never re-queries the pool: a demand for the executor's
        // X balance on the token0 side is rejected and X is never touched.
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        v3.setTokens(address(X), address(Q));
        X.mint(address(v3), 1e24);
        v3.setEnforcePay(false);
        uint256 xBefore = X.balanceOf(address(exec));
        v3.setClaim(true, int256(xBefore), 0); // "pay me all your X"
        Bals memory e0 = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert("V3_CALLBACK_NO_PAY_DELTA");
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "executor unchanged");
        assertEq(X.balanceOf(address(v3)), 1e24, "pool got none of the executor's X");
    }

    // =========================================================== F1 follow-up: repeated callbacks

    function test_F1b_doubleCallback_secondOneReverts_nothingPaid() public {
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        v3.setCalls(2);
        _expectRevertAtomic(p, "V3_CALLBACK_AMOUNT_MISMATCH", v3);
        v3.setCalls(5);
        _expectRevertAtomic(p, "V3_CALLBACK_AMOUNT_MISMATCH", v3);
    }

    function test_F1b_doubleCallback_swallowedRevert_paysExactlyOnce() public {
        // Malicious pool tries the 2nd callback inside try/catch so the swap itself does not revert.
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        v3.setCalls(3);
        v3.setSwallow(true);
        uint256 q0 = Q.balanceOf(address(exec));
        _run(p);
        assertEq(v3.swallowedCount(), 2, "2nd and 3rd callback were rejected");
        assertEq(Q.balanceOf(address(v3)), A, "pool collected amountIn exactly once, never more");
        assertGe(Q.balanceOf(address(exec)), q0, "executor Q did not decrease");
    }

    function test_F1b_swallowedRejectedCallback_leavesNoPayment_reverts() public {
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        v3.setEnforcePay(false);
        v3.setClaim(true, int256(A * 2), -int256(A));
        v3.setSwallow(true); // pool hides the revert and just returns
        _expectRevertAtomic(p, "V3_CALLBACK_NOT_CALLED", v3);
    }

    function test_F1b_poolNeverCallsBack_reverts() public {
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        v3.setCalls(0);
        v3.setEnforcePay(false);
        _expectRevertAtomic(p, "V3_CALLBACK_NOT_CALLED", v3);
    }

    // =========================================================== all callback names + fallback work for an honest pool

    function test_v3_everyCallbackSelectorAndFallback_workForHonestPool() public {
        for (uint256 i; i < sigs.length; i++) {
            (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
            v3.setCbSel(bytes4(keccak256(bytes(sigs[i]))));
            uint256 s = vm.snapshotState();
            _run(p);
            assertEq(Q.balanceOf(address(v3)), A, sigs[i]);
            vm.revertToState(s);
        }
        // unknown fork selector -> `fallback`
        (MockV3Pool v3b, ArbExecutorV2.ArbPlan memory pb) = _mal();
        v3b.setCbSel(0xdeadbeef);
        _run(pb);
        assertEq(Q.balanceOf(address(v3b)), A, "fallback selector");
    }

    function test_v3_fallbackShortCalldata_rejected() public {
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        v3.setEnforcePay(false);
        v3.setRawCb(abi.encodePacked(bytes4(0xdeadbeef), int256(A))); // 36 bytes < 68
        _expectRevertAtomic(p, "INVALID_CALLBACK_DATA", v3);
        v3.setRawCb(hex"deadbe"); // < 4 bytes
        _expectRevertAtomic(p, "INVALID_CALLBACK_DATA", v3);
    }

    // =========================================================== pool tries owner functions from inside the swap

    function test_poolCannotCallOwnerFunctionsDuringSwap() public {
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        v3.setAttackAdmin(true);
        _run(p);
        for (uint256 i; i < 5; i++) {
            assertFalse(v3.attackOk(i), "owner-only call from pool must fail");
        }
        assertEq(_errStr(v3.attackRet(0)), "ONLY_OWNER"); // withdraw
        assertEq(_errStr(v3.attackRet(1)), "ONLY_OWNER"); // executeArb
        assertEq(_errStr(v3.attackRet(2)), "ONLY_OWNER"); // setPaused
        assertEq(_errStr(v3.attackRet(3)), "ONLY_OWNER"); // transferOwnership
        assertEq(_errStr(v3.attackRet(4)), "ONLY_PENDING_OWNER"); // acceptOwnership
        assertEq(exec.owner(), owner);
        assertFalse(exec.paused());
        assertEq(exec.pendingOwner(), address(0));
    }

    function test_ownerIsPool_reentrantWithdrawAndExecuteArbBlockedByLock() public {
        (MockV3Pool v3, ArbExecutorV2.ArbPlan memory p) = _mal();
        vm.prank(owner);
        exec.transferOwnership(address(v3));
        v3.acceptOn(address(exec));
        assertEq(exec.owner(), address(v3));
        v3.setAttackAdmin(true);
        vm.prank(address(v3));
        exec.executeArb(p);
        assertFalse(v3.attackOk(0), "re-entrant withdraw must fail");
        assertEq(_errStr(v3.attackRet(0)), "REENTRANT_CALL");
        assertFalse(v3.attackOk(1), "re-entrant executeArb must fail");
        assertEq(_errStr(v3.attackRet(1)), "REENTRANT_CALL");
    }

    // =========================================================== FINDING characterisation

    // =========================================================== F6 (FINDING-1 fix): leg output token binding

    /// Pre-fix this plan SUCCEEDED and sold the executor's held tokenBase to attacker pool2 (FINDING-1).
    /// F6: leg1's actual output (X) != plan.tokenBase => LEG_TOKEN_OUT_MISMATCH, nothing moves.
    function test_F6_bothMaliciousPools_drainAttemptReverts() public {
        MockV3Pool pool1 = _mkV3(address(Q), address(X), 3000, 10000, 0, 1_000_000e18); // 10e18 Q -> 3e18 X
        MockV3Pool pool2 = _mkV3(address(B), address(Q), 40000, 10000, 0, 1_000_000e18); // 3e18 B -> 12e18 Q
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v3Leg(address(pool1)), _v3Leg(address(pool2)), address(Q), address(B), 1, A, 1);
        Bals memory e0 = _bals(address(exec));
        Bals memory p2 = _bals(address(pool2));
        vm.prank(owner);
        vm.expectRevert("LEG_TOKEN_OUT_MISMATCH");
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "executor unchanged (base kept)");
        _assertEq(_bals(address(pool2)), p2, "pool2 got nothing");
        assertEq(B.balanceOf(address(exec)), SEED_B);
    }

    /// Variant A: only leg1 is wrong-token (leg2 honest) -> leg1 mismatch.
    function test_F6_variantA_leg1OutputsWrongToken_reverts() public {
        MockV3Pool pool1 = _mkV3(address(Q), address(X), 3000, 10000, 0, 1_000_000e18);
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v3Leg(address(pool1)), _v2Leg(address(v2), 30), address(Q), address(B), 1, A, 0);
        Bals memory e0 = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert("LEG_TOKEN_OUT_MISMATCH");
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "executor unchanged");
    }

    /// Variant B: leg1 honest (Q->B) but leg2 pays out a junk token instead of tokenQuote
    /// (the executor would otherwise repay Morpho from its own seeded Q).
    function test_F6_variantB_leg2OutputsWrongToken_reverts() public {
        MockV3Pool pool1 = _mkV3(address(Q), address(B), 10000, 10000, 0, 1_000_000e18);
        MockV2Pair v2 = _mkV2(address(B), address(X), 1000e18, 1100e18); // B -> X (not Q)
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v3Leg(address(pool1)), _v2Leg(address(v2), 30), address(Q), address(B), 1, A, 0);
        Bals memory e0 = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert("LEG_TOKEN_OUT_MISMATCH");
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "executor unchanged");
    }

    /// Variant C: wrong-token output via V4 (key pairs tokenIn with a junk currency).
    function test_F6_variantC_v4LegOutputsWrongToken_reverts() public {
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        // leg1: V4 key (Q, X): tokenIn Q is in the key but output currency is X, not tokenBase B
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v4Leg(address(Q), address(X)), _v2Leg(address(v2), 30), address(Q), address(B), 1, A, 0);
        X.mint(PM, 1_000_000e18);
        MockPoolManager(payable(PM)).setRates(10000, 10000); // etched mock has empty storage
        Bals memory e0 = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert("LEG_TOKEN_OUT_MISMATCH");
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "executor unchanged");
    }

    /// Positive control: with the correct tokens the honest path still succeeds and keeps the base balance.
    function test_F6_honestPath_stillSucceeds_baseKept() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        p.minProfit = 1;
        uint256 b0 = B.balanceOf(address(exec));
        _run(p);
        assertEq(B.balanceOf(address(exec)), b0, "base balance unchanged");
        assertGt(Q.balanceOf(address(exec)), SEED_Q);
    }

    /// ETH<->WETH adaptation semantics unchanged: quote is the WETH token, leg2's V4 native key outputs ETH
    /// and is wrapped; the leg-token check must still accept it.
    function test_F6_wethQuote_v4NativeOutput_adaptedAndAccepted() public {
        MockV3Pool v3 = _mkV3(WETH, address(B), 10000, 10000, 0, 1_000_000e18);
        MockPoolManager(payable(PM)).setRates(10000, 12000);
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v3Leg(address(v3)), _v4Leg(address(0), address(B)), WETH, address(B), 1, 1e18, 0);
        uint256 w0 = MockERC20(WETH).balanceOf(address(exec));
        _run(p);
        assertEq(MockERC20(WETH).balanceOf(address(exec)) - w0, 0.2e18, "profit in WETH");
    }

    /// BASE_BALANCE_DECREASED: a base token that burns an extra wei from the sender on every transfer makes the
    /// executor's base balance fall during leg2 while the quote floor is still met. Pre-F6 this succeeded.
    function test_F6_baseBalanceMayNotDecrease() public {
        B.setPenalty(1);
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        // seed pool/pair so that their own penalty burns do not matter; the executor's burn is what we detect
        Bals memory e0 = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert("BASE_BALANCE_DECREASED");
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "executor unchanged");
    }

    // =========================================================== V4 callback authentication + F2

    function test_v4Callback_onlyPoolManager() public {
        vm.prank(attacker);
        vm.expectRevert("ONLY_PM");
        exec.unlockCallback("");
        vm.prank(owner);
        vm.expectRevert("ONLY_PM");
        exec.unlockCallback("");
    }

    function test_v4Callback_rejectedWhenNoUnlockInFlight() public {
        bytes memory data = abi.encode(
            ExecBaseKey(address(Q), address(B), 500, 10, address(0)), address(Q), uint256(1e18)
        );
        vm.prank(PM); // the genuine PoolManager address, but not from within executeArb
        vm.expectRevert("UNEXPECTED_V4_UNLOCK");
        exec.unlockCallback(data);
    }

    function test_v4_tokenNotInKey_reverts() public {
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p =
            _plan(_v4Leg(address(X), address(B)), _v2Leg(address(v2), 30), address(Q), address(B), 1, A, 0);
        vm.prank(owner);
        vm.expectRevert("TOKEN_NOT_IN_V4_KEY");
        exec.executeArb(p);
    }

    function _v4Plan(bool qIsCurrency0) internal returns (ArbExecutorV2.ArbPlan memory p) {
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        bytes memory leg = qIsCurrency0 ? _v4Leg(address(Q), address(B)) : _v4Leg(address(B), address(Q));
        p = _plan(leg, _v2Leg(address(v2), 30), address(Q), address(B), 1, A, 0);
    }

    function _expectV4Revert(ArbExecutorV2.ArbPlan memory p, string memory reason) internal {
        Bals memory e0 = _bals(address(exec));
        Bals memory pm0 = _bals(PM);
        vm.prank(owner);
        vm.expectRevert(bytes(reason));
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "executor unchanged");
        _assertEq(_bals(PM), pm0, "PoolManager unchanged");
    }

    function test_F2_v4_deltaIn_mustBeNegativeAndExactlyAmountIn_deltaOutPositive() public {
        MockPoolManager pm = MockPoolManager(payable(PM));
        // orientation 1: Q = currency0 (zeroForOne). deltas are (amount0, amount1) = (in, out).
        ArbExecutorV2.ArbPlan memory p = _v4Plan(true);
        int128 a = int128(int256(A));

        pm.setOverride(true, a, a); // pays POSITIVE
        _expectV4Revert(p, "V4_DELTA_IN_NOT_NEGATIVE");
        pm.setOverride(true, 0, a);
        _expectV4Revert(p, "V4_DELTA_IN_NOT_NEGATIVE");
        pm.setOverride(true, -(a - 1), a); // under-charges by 1 wei
        _expectV4Revert(p, "V4_DELTA_IN_MISMATCH");
        pm.setOverride(true, -(a + 1), a); // over-charges by 1 wei
        _expectV4Revert(p, "V4_DELTA_IN_MISMATCH");
        pm.setOverride(true, -2 * a, a);
        _expectV4Revert(p, "V4_DELTA_IN_MISMATCH");
        pm.setOverride(true, -a, 0); // gives nothing back
        _expectV4Revert(p, "V4_DELTA_OUT_NOT_POSITIVE");
        pm.setOverride(true, -a, -1);
        _expectV4Revert(p, "V4_DELTA_OUT_NOT_POSITIVE");

        // int128.min: -deltaIn overflows int128 -> still a revert (checked arithmetic)
        pm.setOverride(true, type(int128).min, a);
        Bals memory e0 = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert();
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), e0, "int128.min");

        // control: exact honest deltas pass
        pm.setOverride(true, -a, a);
        _run(p);
    }

    function test_F2_v4_oppositeOrientation_currency1IsQuote() public {
        MockPoolManager pm = MockPoolManager(payable(PM));
        ArbExecutorV2.ArbPlan memory p = _v4Plan(false); // Q = currency1 (oneForZero): deltas (out, in)
        int128 a = int128(int256(A));

        pm.setOverride(true, a, a); // pays positive on amount1
        _expectV4Revert(p, "V4_DELTA_IN_NOT_NEGATIVE");
        pm.setOverride(true, a, -(a - 1));
        _expectV4Revert(p, "V4_DELTA_IN_MISMATCH");
        pm.setOverride(true, a, -(a + 1));
        _expectV4Revert(p, "V4_DELTA_IN_MISMATCH");
        pm.setOverride(true, 0, -a);
        _expectV4Revert(p, "V4_DELTA_OUT_NOT_POSITIVE");
        // the "pays on the wrong side" case: amount0 negative (-A) but amount1 (the actual input side) = +A
        pm.setOverride(true, -a, a);
        _expectV4Revert(p, "V4_DELTA_IN_NOT_NEGATIVE");

        pm.setOverride(true, a, -a); // control
        _run(p);
    }
}

struct ExecBaseKey {
    address currency0;
    address currency1;
    uint24 fee;
    int24 tickSpacing;
    address hooks;
}
