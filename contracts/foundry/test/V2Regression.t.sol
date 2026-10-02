// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ExecBaseV2} from "./ExecBaseV2.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {MockERC20, MockV2Pair, MockV3Pool, MockPoolManager, ProgrammableOwner} from "./mocks/Mocks.sol";
import {MockV3PoolWithSlot0, MockPoolManagerV2} from "./mocks/MocksV2.sol";
import {PoolKey} from "arb/ExecSimArbV4.sol";

contract V2RegressionTest is ExecBaseV2 {
    // -------------------------------------------------------------------------
    // 1. Access & Admin Tests on V2
    // -------------------------------------------------------------------------

    function test_v2_executeArb_onlyOwner() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        vm.prank(attacker);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeCall(execV2.executeArb, (p))
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "ONLY_OWNER");
    }

    function test_v2_withdraw_onlyOwner() public {
        vm.prank(attacker);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeWithSignature("withdraw(address,uint256)", address(Q), 1e18)
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "ONLY_OWNER");
    }

    function test_v2_setPaused_onlyOwner() public {
        vm.prank(attacker);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeWithSignature("setPaused(bool)", true)
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "ONLY_OWNER");
    }

    function test_v2_paused_blocksExecuteArb_butNotWithdraw() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        vm.prank(owner);
        execV2.setPaused(true);

        vm.prank(owner);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeCall(execV2.executeArb, (p))
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "PAUSED");

        // Withdraw remains functional while paused
        uint256 ownerBalBefore = Q.balanceOf(owner);
        vm.prank(owner);
        execV2.withdraw(address(Q), 1e18);
        assertEq(Q.balanceOf(owner), ownerBalBefore + 1e18);
    }

    function test_v2_twoStep_ownership_transfer() public {
        address newOwner = makeAddr("newOwner");

        vm.prank(owner);
        execV2.transferOwnership(newOwner);
        assertEq(execV2.owner(), owner, "owner does not change until accepted");
        assertEq(execV2.pendingOwner(), newOwner, "pendingOwner set");

        vm.prank(newOwner);
        execV2.acceptOwnership();
        assertEq(execV2.owner(), newOwner, "owner updated");
        assertEq(execV2.pendingOwner(), address(0), "pendingOwner cleared");
    }

    function test_v2_receive_acceptsPlainEth() public {
        uint256 balBefore = address(execV2).balance;
        vm.deal(attacker, 1 ether);
        vm.prank(attacker);
        (bool ok, ) = address(execV2).call{value: 1 ether}("");
        assertTrue(ok);
        assertEq(address(execV2).balance, balBefore + 1 ether);
    }

    // -------------------------------------------------------------------------
    // 2. Callbacks & In-flight Protections on V2
    // -------------------------------------------------------------------------

    function test_v2_morphoCallback_onlyMorpho() public {
        vm.prank(attacker);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeWithSignature("onMorphoFlashLoan(uint256,bytes)", 100, "")
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "ONLY_MORPHO");
    }

    function test_v2_morphoCallback_rejectedWhenNotInsideExecuteArb() public {
        vm.prank(MORPHO);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeWithSignature("onMorphoFlashLoan(uint256,bytes)", 100, "")
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "UNEXPECTED_FLASHLOAN");
    }

    function test_v2_v3Callbacks_rejectedWhenNoSwapInFlight() public {
        vm.prank(attacker);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeWithSignature("uniswapV3SwapCallback(int256,int256,bytes)", 100, -100, "")
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "UNEXPECTED_CALLBACK_POOL");
    }

    function test_v2_v4Callback_onlyPoolManager() public {
        vm.prank(attacker);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeWithSignature("unlockCallback(bytes)", "")
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "ONLY_PM");
    }

    function test_v2_v4Callback_rejectedWhenNoUnlockInFlight() public {
        vm.prank(PM);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeWithSignature("unlockCallback(bytes)", "")
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "UNEXPECTED_V4_UNLOCK");
    }

    // -------------------------------------------------------------------------
    // 3. Execution Flows on V2
    // -------------------------------------------------------------------------

    function test_v2_happy_direction1_v3_then_v2() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        uint256 qBefore = Q.balanceOf(address(execV2));

        vm.prank(owner);
        execV2.executeArb(p);

        uint256 qAfter = Q.balanceOf(address(execV2));
        assertGt(qAfter, qBefore, "profit realized via V2 executeArb");
    }

    function test_v2_minProfit_enforced() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        p.minProfit = 1000e18; // impossible profit

        vm.prank(owner);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeCall(execV2.executeArb, (p))
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "INSUFFICIENT_PROFIT");
    }

    function test_v2_deadline_boundaryAndExpiry() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honestV2();
        p.deadline = block.timestamp;

        // Exactly at deadline -> passes
        vm.prank(owner);
        execV2.executeArb(p);

        // 1 second later -> reverts EXPIRED
        vm.warp(block.timestamp + 1);
        vm.prank(owner);
        (bool ok, bytes memory ret) = address(execV2).call(
            abi.encodeCall(execV2.executeArb, (p))
        );
        assertFalse(ok);
        assertEq(_errStr(ret), "EXPIRED");
    }

    // -------------------------------------------------------------------------
    // 4. Invariant: Non-owner calls never move funds
    // -------------------------------------------------------------------------

    function test_v2_nonOwnerCalls_neverMoveFunds() public {
        Bals memory beforeBals = _bals(address(execV2));

        vm.prank(attacker);
        (bool ok1, ) = address(execV2).call(
            abi.encodeWithSignature("withdraw(address,uint256)", address(Q), type(uint256).max)
        );
        assertFalse(ok1);

        vm.prank(attacker);
        (bool ok2, ) = address(execV2).call(
            abi.encodeWithSignature("setPaused(bool)", true)
        );
        assertFalse(ok2);

        Bals memory afterBals = _bals(address(execV2));
        _assertEq(afterBals, beforeBals, "non-owner calls cannot alter balances");
    }
}
