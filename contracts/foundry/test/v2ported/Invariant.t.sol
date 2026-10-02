// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {StdInvariant} from "forge-std/StdInvariant.sol";
import {V2PortedScnBase} from "./Fuzz.t.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {MockV3Pool, MockERC20} from "./mocks/Mocks.sol";

/// Stateful invariant fuzzing. The fuzzer interleaves (a) arbitrary non-owner calls (real selectors, random
/// args, from EOAs and from the trusted Morpho / PoolManager / pool addresses) and (b) owner-signed arbs against
/// randomly honest/malicious pools, plus pause toggles / time / ArbSys block moves, and after EVERY call the
/// invariants below must hold. The owner never withdraws here, so executor balances must be monotone.
contract V2PortedInvariantTest is StdInvariant, V2PortedScnBase {
    Bals internal initial;
    Bals internal last;
    uint256 internal morphoQ0;
    uint256 internal violations;
    bool internal ghostPaused;
    address internal a2;
    address internal poolActor;
    mapping(address => uint256) internal ethGiven;

    function setUp() public override {
        super.setUp();
        a2 = makeAddr("a2");
        poolActor = address(_mkV3(address(Q), address(B), 10000, 10000, 1e24, 1e24));
        initial = _bals(address(exec));
        last = initial;
        morphoQ0 = Q.balanceOf(MORPHO);

        targetContract(address(this));
        bytes4[] memory sels = new bytes4[](5);
        sels[0] = this.h_attack.selector;
        sels[1] = this.h_ownerArb.selector;
        sels[2] = this.h_setBlock.selector;
        sels[3] = this.h_warp.selector;
        sels[4] = this.h_togglePause.selector;
        targetSelector(FuzzSelector({addr: address(this), selectors: sels}));
    }

    function _track() internal {
        Bals memory now_ = _bals(address(exec));
        if (now_.q < last.q || now_.b < last.b || now_.x < last.x || now_.w < last.w || now_.eth < last.eth) {
            violations++;
        }
        last = now_;
    }

    // ------------------------------------------------------------------ handlers

    function h_attack(uint8 actorSeed, uint8 which, bytes memory args, uint96 ethIn) external {
        address[6] memory actors = [attacker, a2, MORPHO, PM, WETH, poolActor];
        address actor = actors[actorSeed % 6];
        bytes4[17] memory sels = [
            ArbExecutorV2.executeArb.selector,
            ArbExecutorV2.executeArbGuarded.selector,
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
        if (actor == attacker || actor == a2) {
            uint256 v = uint256(ethIn) % 1 ether;
            vm.deal(actor, actor.balance + v);
            ethGiven[actor] += v;
        }
        vm.prank(actor);
        (bool ok, ) = address(exec).call(abi.encodePacked(sels[which % 17], args));
        ok;
        _track();
    }

    function h_ownerArb(Scn memory s) external {
        s = _norm(s);
        _runScn(s); // the owner itself signs; pools may be malicious
        _track();
    }

    function h_setBlock(uint32 b) external {
        MockArbSysLike(ARBSYS).setBlock(uint256(b) % 5000);
    }

    function h_warp(uint32 dt) external {
        vm.warp(block.timestamp + (uint256(dt) % 3000));
    }

    function h_togglePause(bool p) external {
        vm.prank(owner);
        exec.setPaused(p);
        ghostPaused = p;
    }

    // ------------------------------------------------------------------ invariants

    function invariant_executorBalancesNeverDecrease() public view {
        assertEq(violations, 0, "a balance dropped between two calls");
        Bals memory now_ = _bals(address(exec));
        assertGe(now_.q, initial.q);
        assertGe(now_.b, initial.b);
        assertGe(now_.x, initial.x);
        assertGe(now_.w, initial.w);
        assertGe(now_.eth, initial.eth);
    }

    function invariant_flashLoanAlwaysRepaid() public view {
        assertEq(Q.balanceOf(MORPHO), morphoQ0, "Morpho Q balance changed");
        assertEq(Q.allowance(address(exec), MORPHO), 0);
    }

    function invariant_noNonOwnerEoaEverHoldsTokens() public view {
        address[2] memory eoas = [attacker, a2];
        for (uint256 i; i < 2; i++) {
            assertEq(Q.balanceOf(eoas[i]), 0);
            assertEq(B.balanceOf(eoas[i]), 0);
            assertEq(X.balanceOf(eoas[i]), 0);
            assertEq(MockERC20(WETH).balanceOf(eoas[i]), 0);
            assertLe(eoas[i].balance, ethGiven[eoas[i]], "EOA gained ETH");
        }
        assertEq(Q.balanceOf(owner), 0, "owner never withdrew here");
    }

    function invariant_adminStateUntouchedByNonOwners() public view {
        assertEq(exec.owner(), owner);
        assertEq(exec.pendingOwner(), address(0));
        assertEq(exec.paused(), ghostPaused);
    }

    function invariant_noTransientStateLeaksBetweenCalls() public view {
        // slot1 = _locked (must be _NOT_ENTERED = 1)
        assertEq(uint256(vm.load(address(exec), bytes32(uint256(1)))), 1, "_locked");
        // slot2 low 22 bytes = _expectedV3Callback(20) + _inFlashLoan(1) + _inV4Unlock(1) (byte 22 = zeroForOne is stale-ok)
        uint256 s2 = uint256(vm.load(address(exec), bytes32(uint256(2))));
        assertEq(s2 & ((uint256(1) << 176) - 1), 0, "callback/flash/v4 flags");
        assertEq(uint256(vm.load(address(exec), bytes32(uint256(3)))), 0, "_expectedV3TokenIn");
        assertEq(uint256(vm.load(address(exec), bytes32(uint256(4)))), 0, "_expectedV3MaxPay");
        assertEq(uint256(vm.load(address(exec), bytes32(uint256(5)))) & 0xff, 0, "_expectedV3Paid");
    }
}

interface MockArbSysLike {
    function setBlock(uint256) external;
}
