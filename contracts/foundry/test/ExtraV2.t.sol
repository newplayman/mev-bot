// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ExecBaseV2} from "./ExecBaseV2.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {MockV3PoolWithSlot0, MockPoolManagerV2} from "./mocks/MocksV2.sol";
import {MockV2Pair, MockERC20} from "./mocks/Mocks.sol";
import {PoolKey} from "arb/ExecSimArbV4.sol";

/// reviewer-written gap tests (scratch only; not part of the repo)
contract MutatingV3Pool is MockV3PoolWithSlot0 {
    uint256 public touched;
    constructor(address t0, address t1) MockV3PoolWithSlot0(t0, t1) {}
    // NOTE: slot0 in the base is `view`; this override-free variant exposes a state-mutating slot0 under a distinct
    // implementation via fallback is not possible, so we use MutatingSlot0Pool below.
}

/// slot0()/getReserves() both attempt an SSTORE before returning an in-range answer.
contract MutatingSlot0Pool {
    address public token0;
    address public token1;
    uint256 public touched;
    uint160 public px;
    constructor(address t0, address t1, uint160 p) { token0 = t0; token1 = t1; px = p; }
    function slot0() external returns (uint160, int24, uint16, uint16, uint16, uint8, bool) {
        touched += 1;
        return (px, 0, 0, 1, 1, 0, true);
    }
    function getReserves() external returns (uint112, uint112, uint32) {
        touched += 1;
        return (uint112(px), uint112(px), 0);
    }
}

/// returns only 64 bytes for getReserves (short)
contract ShortPair {
    fallback() external {
        assembly { mstore(0, 5) mstore(32, 5) return(0, 64) }
    }
}

/// PoolManager whose extsload mutates state; returns a fixed in-range word.
contract MutatingPM {
    uint256 public touched;
    function extsload(bytes32) external returns (bytes32) {
        touched += 1;
        return bytes32(uint256(1000));
    }
}

/// PoolManager whose extsload returns 2 bytes only.
contract ShortPM {
    fallback() external {
        assembly { mstore(0, 0x1234) return(30, 2) }
    }
}

/// Pool that is the executor owner and re-enters owner functions from inside swap().
contract ReentrantOwnerPool {
    address public token0;
    address public token1;
    address public ex;
    bool[3] public ok;
    bytes[3] internal _ret;
    constructor(address t0, address t1) { token0 = t0; token1 = t1; }
    function acceptOn(address e) external { ex = e; ArbExecutorV2(payable(e)).acceptOwnership(); }
    function retOf(uint256 i) external view returns (bytes memory) { return _ret[i]; }
    function slot0() external pure returns (uint160, int24, uint16, uint16, uint16, uint8, bool) {
        return (79228162514264337593543950336, 0, 0, 1, 1, 0, true);
    }
    function swap(address recipient, bool zeroForOne, int256 amt, uint160, bytes calldata data) external returns (int256, int256) {
        ArbExecutorV2.ArbPlan memory p;
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](0);
        (ok[0], _ret[0]) = ex.call(abi.encodeCall(ArbExecutorV2.executeArbGuarded, (p, g)));
        (ok[1], _ret[1]) = ex.call(abi.encodeCall(ArbExecutorV2.executeArb, (p)));
        (ok[2], _ret[2]) = ex.call(abi.encodeWithSignature("withdraw(address,uint256)", token0, uint256(1)));
        uint256 a = uint256(amt);
        address tOut = zeroForOne ? token1 : token0;
        MockERC20(tOut).transfer(recipient, a);
        (bool k,) = msg.sender.call(abi.encodeWithSelector(0xfa461e33, zeroForOne ? int256(a) : -int256(a), zeroForOne ? -int256(a) : int256(a), data));
        require(k, "cb");
        return (zeroForOne ? int256(a) : -int256(a), zeroForOne ? -int256(a) : int256(a));
    }
}

contract ExtraV2Test is ExecBaseV2 {
    event ArbSkipped(uint8 guardIndex, uint256 observed);

    function _g(uint8 kind, address t, uint256 lo, uint256 hi, uint8 which) internal pure returns (ArbExecutorV2.PoolGuard memory) {
        return ArbExecutorV2.PoolGuard({kind: kind, target: t, poolId: bytes32(0), lo: lo, hi: hi, which: which});
    }

    // after a skip: lock released, transient flags clean, executor immediately usable again
    function test_extra_afterSkip_lockAndFlagsClean_andReusable() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        uint160 px = v3.sqrtPriceX96();
        ArbExecutorV2.PoolGuard[] memory bad = new ArbExecutorV2.PoolGuard[](1);
        bad[0] = _g(2, address(v3), uint256(px) + 1, uint256(px) + 2, 0);
        _runGuarded(p, bad);
        assertEq(uint256(vm.load(address(execV2), bytes32(uint256(1)))), 1, "_locked back to NOT_ENTERED");
        assertEq(uint256(vm.load(address(execV2), bytes32(uint256(2)))), 0, "slot2 (v3cb + flags) clean");
        assertEq(uint256(vm.load(address(execV2), bytes32(uint256(3)))), 0, "slot3 clean");
        assertEq(uint256(vm.load(address(execV2), bytes32(uint256(4)))), 0, "slot4 clean");
        // Morpho callback must still be refused
        vm.prank(MORPHO);
        (bool ok, bytes memory ret) = address(execV2).call(abi.encodeWithSignature("onMorphoFlashLoan(uint256,bytes)", 1, ""));
        assertFalse(ok);
        assertEq(_errStr(ret), "UNEXPECTED_FLASHLOAN");
        // and both entrypoints still work afterwards (V3 leg => needs _expectedV3Callback==0)
        ArbExecutorV2.PoolGuard[] memory good = new ArbExecutorV2.PoolGuard[](1);
        good[0] = _g(2, address(v3), uint256(px), uint256(px), 0);
        uint256 q0 = Q.balanceOf(address(execV2));
        _runGuarded(p, good);
        assertGt(Q.balanceOf(address(execV2)), q0, "guarded arb works after a skip");
        q0 = Q.balanceOf(address(execV2));
        _runV2ExecuteArb(p);
        assertGt(Q.balanceOf(address(execV2)), q0, "executeArb works after a skip");
    }

    function test_extra_skipEventIndex_second_and_fourth() public {
        (MockV3PoolWithSlot0 v3, MockV2Pair v2, ArbExecutorV2.ArbPlan memory p) = _honestV2();
        uint160 px = v3.sqrtPriceX96();
        (uint112 r0, uint112 r1, ) = v2.getReserves();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](2);
        g[0] = _g(2, address(v3), 0, type(uint256).max, 0);
        g[1] = _g(1, address(v2), uint256(r1) + 5, uint256(r1) + 6, 1);
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(1, uint256(r1));
        _runGuarded(p, g);

        ArbExecutorV2.PoolGuard[] memory g4 = new ArbExecutorV2.PoolGuard[](4);
        g4[0] = _g(1, address(v2), uint256(r0), uint256(r0), 0);
        g4[1] = _g(1, address(v2), uint256(r1), uint256(r1), 1);
        g4[2] = _g(2, address(v3), uint256(px), uint256(px), 0);
        g4[3] = _g(2, address(v3), uint256(px) + 1, uint256(px) + 2, 0);
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(3, uint256(px));
        _runGuarded(p, g4);
    }

    function test_extra_bounds_inclusive_exact() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        uint256 px = uint256(v3.sqrtPriceX96());
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        // [px, px] passes
        g[0] = _g(2, address(v3), px, px, 0);
        uint256 q0 = Q.balanceOf(address(execV2));
        _runGuarded(p, g);
        assertGt(Q.balanceOf(address(execV2)), q0, "lo==hi==observed executes");
        // lo == observed passes
        g[0] = _g(2, address(v3), px, px + 10, 0);
        q0 = Q.balanceOf(address(execV2));
        _runGuarded(p, g);
        assertGt(Q.balanceOf(address(execV2)), q0, "lo==observed executes");
        // hi == observed passes
        g[0] = _g(2, address(v3), px - 10, px, 0);
        q0 = Q.balanceOf(address(execV2));
        _runGuarded(p, g);
        assertGt(Q.balanceOf(address(execV2)), q0, "hi==observed executes");
        // lo = observed+1 skips; hi = observed-1 skips
        g[0] = _g(2, address(v3), px + 1, px + 10, 0);
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, px);
        _runGuarded(p, g);
        g[0] = _g(2, address(v3), px - 10, px - 1, 0);
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, px);
        _runGuarded(p, g);
    }

    function test_extra_deadline_and_block_precede_valid_failing_guard() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        uint256 px = uint256(v3.sqrtPriceX96());
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = _g(2, address(v3), px + 1, px + 2, 0); // valid, but fails its range
        p.deadline = block.timestamp - 1;
        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok, "expired plan must revert even if the guard would skip");
        assertEq(_errStr(ret), "EXPIRED");
        p.deadline = block.timestamp + 1000;
        p.maxBlockNumber = BLOCK_NOW - 1;
        (ok, ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "BLOCK_TOO_HIGH");
    }

    function test_extra_guardRead_isStatic_k2() public {
        MutatingSlot0Pool mp = new MutatingSlot0Pool(address(Q), address(B), 1000);
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(abi.encode(address(mp)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = _g(2, address(mp), 0, type(uint256).max, 0);
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, type(uint256).max);
        (bool ok, ) = _tryRunGuarded(p, g);
        assertTrue(ok, "skip must be status 1");
        assertEq(mp.touched(), 0, "slot0() read must not be able to write state (staticcall)");
    }

    function test_extra_guardRead_isStatic_k1() public {
        MutatingSlot0Pool mp = new MutatingSlot0Pool(address(B), address(Q), 1000);
        MockV3PoolWithSlot0 v3 = _mkV3WithSlot0(address(Q), address(B), 10000, 10000, 0, 1_000_000e18, 1000);
        ArbExecutorV2.ArbPlan memory p = _planV2(_v3Leg(address(v3)), _v2Leg(address(mp), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = _g(1, address(mp), 0, type(uint256).max, 0);
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, type(uint256).max);
        (bool ok, ) = _tryRunGuarded(p, g);
        assertTrue(ok);
        assertEq(mp.touched(), 0, "getReserves() must not write state");
    }

    function test_extra_guardRead_isStatic_k3() public {
        PoolKey memory key = PoolKey({currency0: address(Q), currency1: address(B), fee: 500, tickSpacing: 10, hooks: address(0)});
        bytes32 pId = keccak256(abi.encode(key));
        vm.etch(PM, address(new MutatingPM()).code);
        uint256 touchedBefore = MutatingPM(PM).touched();
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(abi.encode(key), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 3, target: PM, poolId: pId, lo: 0, hi: type(uint256).max, which: 0});
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, type(uint256).max);
        (bool ok, ) = _tryRunGuarded(p, g);
        assertTrue(ok);
        assertEq(MutatingPM(PM).touched(), touchedBefore, "extsload read must not write state");
    }

    function test_extra_short_return_k1() public {
        ShortPair sp = new ShortPair();
        MockV3PoolWithSlot0 v3 = _mkV3WithSlot0(address(Q), address(B), 10000, 10000, 0, 1_000_000e18, 1000);
        ArbExecutorV2.ArbPlan memory p = _planV2(_v3Leg(address(v3)), _v2Leg(address(sp), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = _g(1, address(sp), 0, type(uint256).max, 0);
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, type(uint256).max);
        (bool ok, ) = _tryRunGuarded(p, g);
        assertTrue(ok, "64-byte getReserves answer must be treated as failed read");
    }

    function test_extra_short_return_k3() public {
        PoolKey memory key = PoolKey({currency0: address(Q), currency1: address(B), fee: 500, tickSpacing: 10, hooks: address(0)});
        bytes32 pId = keccak256(abi.encode(key));
        vm.etch(PM, address(new ShortPM()).code);
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(abi.encode(key), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 3, target: PM, poolId: pId, lo: 0, hi: type(uint256).max, which: 0});
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, type(uint256).max);
        (bool ok, ) = _tryRunGuarded(p, g);
        assertTrue(ok, "2-byte extsload answer must be treated as failed read");
    }

    function test_extra_reentrancy_from_owner_pool_blocked() public {
        ReentrantOwnerPool rp = new ReentrantOwnerPool(address(Q), address(B));
        B.mint(address(rp), 1_000_000e18);
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        vm.prank(owner);
        execV2.transferOwnership(address(rp));
        rp.acceptOn(address(execV2));
        assertEq(execV2.owner(), address(rp));
        ArbExecutorV2.ArbPlan memory p = _planV2(_v3Leg(address(rp)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = _g(2, address(rp), 0, type(uint256).max, 0);
        vm.prank(address(rp));
        execV2.executeArbGuarded(p, g);
        assertFalse(rp.ok(0), "re-entrant executeArbGuarded must fail");
        assertEq(_errStr(rp.retOf(0)), "REENTRANT_CALL");
        assertFalse(rp.ok(1), "re-entrant executeArb must fail");
        assertEq(_errStr(rp.retOf(1)), "REENTRANT_CALL");
        assertFalse(rp.ok(2), "re-entrant withdraw must fail");
        assertEq(_errStr(rp.retOf(2)), "REENTRANT_CALL");
    }

    function test_extra_validation_covers_every_guard_before_any_read() public {
        (MockV3PoolWithSlot0 v3, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        uint256 px = uint256(v3.sqrtPriceX96());
        // guard[0] valid and FAILING, guard[1] malformed => must revert BAD_GUARD, not skip
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](2);
        g[0] = _g(2, address(v3), px + 1, px + 2, 0);
        g[1] = _g(9, address(v3), 0, 1, 0);
        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "BAD_GUARD");
        // guard[1] not in plan
        g[1] = _g(2, makeAddr("elsewhere"), 0, 1, 0);
        (ok, ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "GUARD_NOT_IN_PLAN");
        // guard[1] lo>hi
        g[1] = _g(2, address(v3), 5, 4, 0);
        (ok, ret) = _tryRunGuarded(p, g);
        assertFalse(ok);
        assertEq(_errStr(ret), "BAD_GUARD");
    }

    /// Independent known-answer vector: slot = keccak256(bytes32(1) ++ bytes32(6)) computed with `cast keccak`
    /// (NOT with the same Solidity expression the contract/mock use).
    function test_extra_k3_known_answer_slot() public {
        bytes32 knownSlot = 0x3e5fec24aa4dc4e5aee2e025e51e1392c72a2500577559fae9665c6d52bd6a31;
        bytes32 pId = bytes32(uint256(1));
        vm.store(PM, knownSlot, bytes32(uint256(777)));
        PoolKey memory key = PoolKey({currency0: address(Q), currency1: address(B), fee: 500, tickSpacing: 10, hooks: address(0)});
        // plan with a V4 leg whose id is NOT pId would be rejected; so craft legs so that keccak(leg)==pId is impossible.
        // => call extsload path through a plan whose V4 leg hashes to the id we store at: store at the slot for the real id too.
        bytes32 realId = keccak256(abi.encode(key));
        bytes32 realSlot = keccak256(abi.encodePacked(realId, bytes32(uint256(6))));
        // sanity: abi.encode == abi.encodePacked for two bytes32
        assertEq(keccak256(abi.encode(pId, bytes32(uint256(6)))), knownSlot, "cast-derived vector equals solidity derivation");
        vm.store(PM, realSlot, bytes32(uint256(4242)));
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(abi.encode(key), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 3, target: PM, poolId: realId, lo: 4243, hi: 5000, which: 0});
        vm.expectEmit(false, false, false, true);
        emit ArbSkipped(0, 4242);
        _runGuarded(p, g);
    }

    /// m2: 192 bytes (padded) V4 leg accepts the real poolId and rejects forged keccak(paddedLeg)
    function test_extra_v4_leg_padded_poolId_realAccepted_forgedRejected() public {
        PoolKey memory key = PoolKey({currency0: address(Q), currency1: address(B), fee: 500, tickSpacing: 10, hooks: address(0)});
        bytes32 realId = keccak256(abi.encode(key));
        bytes memory padded = bytes.concat(abi.encode(key), bytes32(0)); // 192 bytes, still decodes as PoolKey in _executeLeg
        MockPoolManagerV2(payable(PM)).setPoolSlot0(realId, 1000, 0, 0, 0);
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(padded, _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 3, target: PM, poolId: realId, lo: 0, hi: type(uint256).max, which: 0});
        // the REAL pool id of the traded pool is accepted:
        (bool ok, bytes memory ret) = _tryRunGuarded(p, g);
        assertTrue(ok, "guard with real pool id must be accepted for padded V4 leg");

        // ... while keccak256(paddedLeg) (a forged pool id) is rejected as GUARD_NOT_IN_PLAN:
        g[0].poolId = keccak256(padded);
        (ok, ret) = _tryRunGuarded(p, g);
        assertFalse(ok, "guard with forged pool id must be rejected");
        assertEq(_errStr(ret), "GUARD_NOT_IN_PLAN");
    }
}

