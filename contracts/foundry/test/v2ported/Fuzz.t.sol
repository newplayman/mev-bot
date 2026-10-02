// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ExecBaseV2Ported} from "./ExecBase.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {
    MockERC20,
    MockV3Pool,
    MockV2Pair,
    MockPoolManager,
    CallbackAccomplice,
    TK
} from "./mocks/Mocks.sol";

/// Randomised scenario: honest..malicious V3 pool (leg Q->B) + honest..malicious V2 pair (leg B->Q).
abstract contract V2PortedScnBase is ExecBaseV2Ported {
    struct Scn {
        uint256 amountIn;
        uint256 minProfit;
        bool dir2;
        uint8 claimMode; // 0 honest, 1 random claims, 2 exact pay + random other, 3 near-miss pay
        int256 c0;
        int256 c1;
        uint8 calls; // 0..4 callbacks inside one swap
        bool swallow;
        uint16 outBps1; // V3 output scaling
        uint8 selIdx; // callback flavour 0..6 (6 = fallback selector)
        bool enforcePay;
        bool accomplice;
        bool attackAdmin;
        uint16 outBps2; // V2 delivers this share of requested output
        bool steal;
        uint16 pairFee;
        uint16 legFee;
        uint16 v3Bps;
        uint112 r2B;
        uint112 r2Q;
        uint16 maskA;
        uint16 maskB;
    }

    struct Res {
        bool ok;
        bytes ret;
        MockV3Pool v3;
        MockV2Pair v2;
    }

    bytes4[7] internal selectors = [
        bytes4(keccak256("uniswapV3SwapCallback(int256,int256,bytes)")),
        bytes4(keccak256("pancakeV3SwapCallback(int256,int256,bytes)")),
        bytes4(keccak256("algebraSwapCallback(int256,int256,bytes)")),
        bytes4(keccak256("ramsesV3SwapCallback(int256,int256,bytes)")),
        bytes4(keccak256("ramsesSwapCallback(int256,int256,bytes)")),
        bytes4(keccak256("swapCallback(int256,int256,bytes)")),
        bytes4(0xdeadbeef)
    ];

    /// Mostly-honest scenarios with a sparse random subset of misbehaviours (each knob deviates only if its
    /// bit is set in maskA & maskB, ~1/4 probability each) so both success and revert outcomes are well covered.
    function _norm(Scn memory s) internal pure returns (Scn memory) {
        uint16 m = s.maskA & s.maskB;
        s.amountIn = bound(s.amountIn, 1, 100e18);
        s.minProfit = s.minProfit % 2 == 0 ? 0 : bound(s.minProfit, 0, 3e18);
        s.v3Bps = uint16(bound(s.v3Bps, 9500, 12000));
        s.r2B = uint112(bound(s.r2B, 800e18, 1200e18));
        s.r2Q = uint112(bound(s.r2Q, 900e18, 1500e18));
        s.pairFee = uint16(bound(s.pairFee, 1, 100));

        if (m & 1 == 0) s.claimMode = 0; else s.claimMode = 1 + (s.claimMode % 3);
        if (m & 2 == 0) s.calls = 1; else s.calls = s.calls % 5;
        if (m & 4 == 0) s.swallow = false;
        if (m & 8 == 0) s.outBps1 = 10000; else s.outBps1 = uint16(bound(s.outBps1, 0, 15000));
        if (m & 16 == 0) s.selIdx = 0; else s.selIdx = s.selIdx % 7;
        if (m & 32 == 0) s.enforcePay = true;
        if (m & 64 == 0) s.accomplice = false;
        if (m & 128 == 0) s.attackAdmin = false;
        if (m & 256 == 0) s.outBps2 = 10000; else s.outBps2 = uint16(bound(s.outBps2, 0, 10000));
        if (m & 512 == 0) s.steal = false;
        if (m & 1024 == 0) s.legFee = s.pairFee; else s.legFee = uint16(bound(s.legFee, 0, 9999));
        return s;
    }

    function bound(uint256 x, uint256 lo, uint256 hi) internal pure override returns (uint256) {
        if (hi <= lo) return lo;
        return lo + (x % (hi - lo + 1));
    }

    function _runScn(Scn memory s) internal returns (Res memory r) {
        r.v3 = _mkV3(address(Q), address(B), s.v3Bps, 10000, 0, 10_000_000e18);
        r.v2 = _mkV2(address(B), address(Q), s.r2B, s.r2Q);
        r.v2.setFee(s.pairFee);
        r.v2.setOutBps(s.outBps2);
        r.v2.setSteal(s.steal);

        r.v3.setOutBps(s.outBps1);
        r.v3.setCbSel(selectors[s.selIdx]);
        r.v3.setCalls(s.calls);
        r.v3.setSwallow(s.swallow);
        r.v3.setEnforcePay(s.enforcePay);
        r.v3.setAttackAdmin(s.attackAdmin);
        if (s.accomplice) r.v3.setAccomplice(address(new CallbackAccomplice()));
        if (s.claimMode == 1) {
            r.v3.setClaim(true, s.c0, s.c1);
        } else if (s.claimMode == 2) {
            r.v3.setClaim(true, int256(s.amountIn), int256(int128(s.c1)));
        } else if (s.claimMode == 3) {
            int256 delta = int256(int8(int256(s.c0) % 3)); // -2..2
            r.v3.setClaim(true, int256(s.amountIn) + delta, -int256(s.amountIn));
        }

        bytes memory v3leg = _v3Leg(address(r.v3));
        bytes memory v2leg = _v2Leg(address(r.v2), s.legFee);
        ArbExecutorV2.ArbPlan memory p = s.dir2
            ? _plan(v2leg, v3leg, address(Q), address(B), 2, s.amountIn, s.minProfit)
            : _plan(v3leg, v2leg, address(Q), address(B), 1, s.amountIn, s.minProfit);
        (r.ok, r.ret) = _tryRun(p);
    }
}

contract V2PortedFuzzTest is V2PortedScnBase {
    // -------------------------------------------------------------- honest pools

    /// Honest venues, random sizes/prices/fees/minProfit/direction: the call either reverts (and then
    /// nothing changed) or succeeds with Q >= before + minProfit and every other balance >= before.
    function testFuzz_honestPools_balancesOnlyGrowOrWholeCallReverts(
        uint256 amountIn,
        uint16 v3Bps,
        uint112 r2B,
        uint112 r2Q,
        uint256 minProfit,
        bool dir2,
        uint16 fee
    ) public {
        Scn memory s;
        s.amountIn = amountIn;
        s.minProfit = minProfit;
        s.dir2 = dir2;
        s.v3Bps = v3Bps;
        s.r2B = r2B;
        s.r2Q = r2Q;
        s.pairFee = fee;
        s = _norm(s); // maskA/maskB == 0 => every knob honest
        s.calls = 1;
        s.outBps1 = 10000;
        s.outBps2 = 10000;
        s.enforcePay = true;
        s.legFee = s.pairFee;

        Bals memory e0 = _bals(address(exec));
        uint256 morphoQ0 = Q.balanceOf(MORPHO);
        Res memory r = _runScn(s);
        Bals memory e1 = _bals(address(exec));
        if (r.ok) {
            assertGe(e1.q, e0.q + s.minProfit, "profit floor");
            _assertGe(e1, e0, "exec");
            assertEq(Q.balanceOf(MORPHO), morphoQ0, "flash loan repaid exactly");
            assertEq(Q.allowance(address(exec), MORPHO), 0);
        } else {
            _assertEq(e1, e0, "reverted => executor untouched");
            assertEq(Q.balanceOf(MORPHO), morphoQ0);
        }
    }

    // -------------------------------------------------------------- malicious pools

    function testFuzz_maliciousPools_neverLoseBalanceOrWholeCallReverts(Scn memory s) public {
        s = _norm(s);
        Bals memory e0 = _bals(address(exec));
        uint256 morphoQ0 = Q.balanceOf(MORPHO);
        Res memory r = _runScn(s);
        Bals memory e1 = _bals(address(exec));

        if (r.ok) {
            assertGe(e1.q, e0.q + s.minProfit, "profit floor must hold on success");
            _assertGe(e1, e0, "no token balance may decrease on success");
            assertEq(Q.balanceOf(MORPHO), morphoQ0, "flash loan repaid");
            // the malicious V3 pool can never have collected more than amountIn of Q in total
            assertLe(Q.balanceOf(address(r.v3)), s.amountIn, "V3 pool collected at most one amountIn");
            assertEq(exec.owner(), owner);
            assertEq(exec.pendingOwner(), address(0));
            assertFalse(exec.paused());
            for (uint256 i; i < 5; i++) assertFalse(r.v3.attackOk(i));
        } else {
            _assertEq(e1, e0, "reverted => executor untouched");
            assertEq(Q.balanceOf(MORPHO), morphoQ0, "reverted => morpho untouched");
            assertEq(Q.balanceOf(address(r.v3)), 0, "reverted => pool kept nothing");
        }
        // regardless of outcome nothing is left authorised / in-flight
        assertEq(Q.allowance(address(exec), MORPHO), 0);
        assertEq(uint256(vm.load(address(exec), bytes32(uint256(1)))), 1, "_locked reset");
        assertEq(uint256(vm.load(address(exec), bytes32(uint256(4)))), 0, "_expectedV3MaxPay cleared");
    }

    /// Any claim that is not exactly (amountIn on the authorised side, <= 0 on the other) can never succeed.
    function testFuzz_V3_invalidClaims_alwaysRevert(uint256 amountIn, int256 c0, int256 c1, uint8 pick) public {
        amountIn = bound(amountIn, 1, 100e18);
        // bias towards near-miss claims around the single acceptable shape (c0 == amountIn, c1 <= 0)
        if (pick % 4 == 0) c0 = int256(amountIn);
        else if (pick % 4 == 1) c0 = int256(amountIn) + int256(int8(int256(c0) % 5));
        else if (pick % 4 == 2) { c0 = int256(amountIn); c1 = int256(uint256(uint128(uint256(c1))) % 3); }
        vm.assume(!(c0 == int256(amountIn) && c1 <= 0));
        Scn memory s;
        s.amountIn = amountIn;
        s.claimMode = 1;
        s.c0 = c0;
        s.c1 = c1;
        s.calls = 1;
        s.outBps1 = 10000;
        s.outBps2 = 10000;
        s.pairFee = 30;
        s.legFee = 30;
        s.v3Bps = 10000;
        s.r2B = 1000e18;
        s.r2Q = 1100e18;
        s.enforcePay = false;
        Bals memory e0 = _bals(address(exec));
        Res memory r = _runScn(s); // no _norm: every field already in range
        assertFalse(r.ok, "claim that deviates from the authorised amount must revert");
        _assertEq(_bals(address(exec)), e0, "executor untouched");
    }

    // -------------------------------------------------------------- V4 settlement (F2)

    function testFuzz_F2_v4_succeedsOnlyOnExactInputDeltas(int128 d0, int128 d1, bool qIsC0, bool bias, uint256 amountIn)
        public
    {
        amountIn = bound(amountIn, 1, 400e18);
        if (bias) {
            // bias half the runs towards "almost right"
            if (qIsC0) d0 = -int128(int256(amountIn));
            else d1 = -int128(int256(amountIn));
        }
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1_000_000e18, 2_000_000e18);
        MockPoolManager(payable(PM)).setOverride(true, d0, d1);
        bytes memory leg = qIsC0 ? _v4Leg(address(Q), address(B)) : _v4Leg(address(B), address(Q));
        ArbExecutorV2.ArbPlan memory p = _plan(leg, _v2Leg(address(v2), 30), address(Q), address(B), 1, amountIn, 0);

        Bals memory e0 = _bals(address(exec));
        Bals memory pm0 = _bals(PM);
        (bool ok, ) = _tryRun(p);
        Bals memory e1 = _bals(address(exec));
        if (ok) {
            int256 dIn = int256(qIsC0 ? d0 : d1);
            int256 dOut = int256(qIsC0 ? d1 : d0);
            assertEq(dIn, -int256(amountIn), "accepted only exact-input delta");
            assertGt(dOut, 0, "accepted only positive output");
            _assertGe(e1, e0, "exec");
        } else {
            _assertEq(e1, e0, "exec untouched");
            _assertEq(_bals(PM), pm0, "PM untouched");
        }
    }

    // -------------------------------------------------------------- non-owner can never move funds

    bytes4[16] internal known = [
        ArbExecutorV2.executeArb.selector,
        ArbExecutorV2.withdraw.selector,
        ArbExecutorV2.setPaused.selector,
        ArbExecutorV2.transferOwnership.selector,
        ArbExecutorV2.acceptOwnership.selector,
        ArbExecutorV2.onMorphoFlashLoan.selector,
        ArbExecutorV2.unlockCallback.selector,
        ArbExecutorV2.uniswapV3SwapCallback.selector,
        ArbExecutorV2.pancakeV3SwapCallback.selector,
        ArbExecutorV2.algebraSwapCallback.selector,
        ArbExecutorV2.ramsesV3SwapCallback.selector,
        ArbExecutorV2.ramsesSwapCallback.selector,
        ArbExecutorV2.swapCallback.selector,
        bytes4(0xdeadbeef),
        bytes4(0x00000000),
        bytes4(0xa9059cbb)
    ];

    /// Random caller (EOA or the trusted Morpho / PoolManager address), real selectors with random args
    /// (including `withdraw(token, amount)` with random recipients-irrelevant args): executor balances can
    /// never decrease and the caller never gains anything.
    function testFuzz_nonOwnerCalls_neverMoveFunds(address caller, uint8 which, bytes memory args, uint96 ethIn) public {
        vm.assume(caller != owner && caller != address(exec) && uint160(caller) > 0xff && caller != address(vm));
        vm.assume(caller.code.length == 0 || caller == MORPHO || caller == PM);
        bytes4 sel = known[which % 16];
        bytes memory data = abi.encodePacked(sel, args);
        Bals memory e0 = _bals(address(exec));
        Bals memory c0 = _bals(caller);
        vm.deal(caller, uint256(ethIn) % 2 ether);
        c0.eth = caller.balance;
        vm.prank(caller);
        (bool ok, ) = address(exec).call(data);
        ok; // outcome irrelevant: only balances matter
        _assertGe(_bals(address(exec)), e0, "executor balances can never decrease via a non-owner call");
        Bals memory c1 = _bals(caller);
        assertLe(c1.q, c0.q, "caller must not gain Q");
        assertLe(c1.b, c0.b);
        assertLe(c1.x, c0.x);
        assertLe(c1.w, c0.w);
        assertLe(c1.eth, c0.eth);
    }
}
