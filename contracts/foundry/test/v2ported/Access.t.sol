// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ExecBaseV2Ported} from "./ExecBase.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {ProgrammableOwner, MockWETH, MockERC20} from "./mocks/Mocks.sol";

/// Owner-only entry points, two-step ownership, pause, withdraw-only-to-owner, re-entrancy lock.
contract V2PortedAccessTest is ExecBaseV2Ported {
    event OwnershipTransferStarted(address indexed previousOwner, address indexed newOwner);
    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);
    event PausedStateChanged(bool paused);
    event Withdrawn(address indexed token, address indexed recipient, uint256 amount);

    // ------------------------------------------------------------- owner-only gates

    function test_executeArb_onlyOwner() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        Bals memory before_ = _bals(address(exec));
        vm.prank(attacker);
        vm.expectRevert("ONLY_OWNER");
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), before_, "exec");
    }

    function test_withdraw_onlyOwner() public {
        Bals memory before_ = _bals(address(exec));
        vm.prank(attacker);
        vm.expectRevert("ONLY_OWNER");
        exec.withdraw(address(Q), 1);
        vm.prank(attacker);
        vm.expectRevert("ONLY_OWNER");
        exec.withdraw(address(0), type(uint256).max);
        _assertEq(_bals(address(exec)), before_, "exec");
        assertEq(Q.balanceOf(attacker), 0);
        assertEq(attacker.balance, 0);
    }

    function test_setPaused_onlyOwner() public {
        vm.prank(attacker);
        vm.expectRevert("ONLY_OWNER");
        exec.setPaused(true);
        assertFalse(exec.paused());
    }

    function test_transferOwnership_onlyOwner() public {
        vm.prank(attacker);
        vm.expectRevert("ONLY_OWNER");
        exec.transferOwnership(attacker);
        assertEq(exec.pendingOwner(), address(0));
    }

    function test_pendingOwner_cannotActBeforeAccept() public {
        address next = makeAddr("next");
        vm.prank(owner);
        exec.transferOwnership(next);
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        vm.startPrank(next);
        vm.expectRevert("ONLY_OWNER");
        exec.executeArb(p);
        vm.expectRevert("ONLY_OWNER");
        exec.withdraw(address(Q), 1);
        vm.expectRevert("ONLY_OWNER");
        exec.setPaused(true);
        vm.stopPrank();
        assertEq(exec.owner(), owner);
    }

    // ------------------------------------------------------------- two-step ownership (F5)

    function test_twoStep_happyPath_andEvents() public {
        address next = makeAddr("next");
        vm.expectEmit(true, true, false, false);
        emit OwnershipTransferStarted(owner, next);
        vm.prank(owner);
        exec.transferOwnership(next);
        assertEq(exec.owner(), owner, "owner unchanged until accept");
        assertEq(exec.pendingOwner(), next);

        vm.expectEmit(true, true, false, false);
        emit OwnershipTransferred(owner, next);
        vm.prank(next);
        exec.acceptOwnership();
        assertEq(exec.owner(), next);
        assertEq(exec.pendingOwner(), address(0));

        // old owner lost every right, new owner has them
        vm.prank(owner);
        vm.expectRevert("ONLY_OWNER");
        exec.setPaused(true);
        vm.prank(next);
        exec.setPaused(true);
        assertTrue(exec.paused());
    }

    function test_acceptOwnership_onlyPendingOwner() public {
        address next = makeAddr("next");
        vm.prank(owner);
        exec.transferOwnership(next);
        vm.prank(attacker);
        vm.expectRevert("ONLY_PENDING_OWNER");
        exec.acceptOwnership();
        vm.prank(owner); // even the current owner cannot accept on behalf of the pending one
        vm.expectRevert("ONLY_PENDING_OWNER");
        exec.acceptOwnership();
        assertEq(exec.owner(), owner);
    }

    function test_acceptOwnership_withNothingStaged_reverts() public {
        // pendingOwner == address(0): nobody (incl. address(0) cannot be msg.sender) can accept
        vm.prank(attacker);
        vm.expectRevert("ONLY_PENDING_OWNER");
        exec.acceptOwnership();
        vm.prank(owner);
        vm.expectRevert("ONLY_PENDING_OWNER");
        exec.acceptOwnership();
    }

    function test_transferOwnership_zeroAddressRejected() public {
        vm.prank(owner);
        vm.expectRevert("ZERO_OWNER");
        exec.transferOwnership(address(0));
    }

    function test_transferOwnership_restageOverridesPending() public {
        address a = makeAddr("a");
        address b = makeAddr("b");
        vm.startPrank(owner);
        exec.transferOwnership(a);
        exec.transferOwnership(b);
        vm.stopPrank();
        vm.prank(a);
        vm.expectRevert("ONLY_PENDING_OWNER");
        exec.acceptOwnership();
        vm.prank(b);
        exec.acceptOwnership();
        assertEq(exec.owner(), b);
    }

    function test_acceptOwnership_cannotBeReplayed() public {
        address next = makeAddr("next");
        vm.prank(owner);
        exec.transferOwnership(next);
        vm.prank(next);
        exec.acceptOwnership();
        vm.prank(next);
        vm.expectRevert("ONLY_PENDING_OWNER");
        exec.acceptOwnership();
    }

    function test_withdraw_goesToNewOwnerAfterTransfer() public {
        address next = makeAddr("next");
        vm.prank(owner);
        exec.transferOwnership(next);
        vm.prank(next);
        exec.acceptOwnership();
        vm.prank(next);
        exec.withdraw(address(Q), type(uint256).max);
        assertEq(Q.balanceOf(next), SEED_Q);
        assertEq(Q.balanceOf(owner), 0);
    }

    // ------------------------------------------------------------- pause

    function test_paused_blocksExecuteArb_butNotWithdraw() public {
        (, , ArbExecutorV2.ArbPlan memory p) = _honest();
        vm.expectEmit(false, false, false, true);
        emit PausedStateChanged(true);
        vm.prank(owner);
        exec.setPaused(true);
        assertTrue(exec.paused());

        Bals memory before_ = _bals(address(exec));
        vm.prank(owner);
        vm.expectRevert("PAUSED");
        exec.executeArb(p);
        _assertEq(_bals(address(exec)), before_, "exec");

        // rescue path still works while paused
        vm.prank(owner);
        exec.withdraw(address(Q), 1e18);
        assertEq(Q.balanceOf(owner), 1e18);

        // unpause restores execution
        vm.prank(owner);
        exec.setPaused(false);
        _run(p);
    }

    // ------------------------------------------------------------- withdraw only to owner

    function test_withdraw_erc20_toOwnerOnly_exactAndMax() public {
        vm.expectEmit(true, true, false, true);
        emit Withdrawn(address(Q), owner, 2e18);
        vm.prank(owner);
        exec.withdraw(address(Q), 2e18);
        assertEq(Q.balanceOf(owner), 2e18);
        assertEq(Q.balanceOf(address(exec)), SEED_Q - 2e18);

        vm.prank(owner);
        exec.withdraw(address(Q), type(uint256).max);
        assertEq(Q.balanceOf(owner), SEED_Q);
        assertEq(Q.balanceOf(address(exec)), 0);
    }

    function test_withdraw_eth_toOwner() public {
        uint256 ob = owner.balance;
        vm.prank(owner);
        exec.withdraw(address(0), type(uint256).max);
        assertEq(owner.balance, ob + SEED_ETH);
        assertEq(address(exec).balance, 0);
    }

    function test_withdraw_insufficient_reverts() public {
        vm.prank(owner);
        vm.expectRevert("INSUFFICIENT_BALANCE");
        exec.withdraw(address(Q), SEED_Q + 1);
        vm.prank(owner);
        vm.expectRevert("INSUFFICIENT_BALANCE");
        exec.withdraw(address(0), SEED_ETH + 1);
    }

    function test_withdraw_tokenFalseReturn_reverts() public {
        Q.setFlags(false, true);
        vm.prank(owner);
        vm.expectRevert("TRANSFER_FAILED");
        exec.withdraw(address(Q), 1);
    }

    function test_withdraw_noReturnToken_ok() public {
        Q.setFlags(true, false); // USDT-style: no return data
        vm.prank(owner);
        exec.withdraw(address(Q), 1e18);
        assertEq(Q.balanceOf(owner), 1e18);
    }

    function test_withdraw_ownerRejectingEth_reverts_noLoss() public {
        ProgrammableOwner po = new ProgrammableOwner();
        vm.prank(owner);
        exec.transferOwnership(address(po));
        po.exec(address(exec), abi.encodeCall(ArbExecutorV2.acceptOwnership, ()));
        assertEq(exec.owner(), address(po));
        po.configure(true, false, address(exec));
        (bool ok, bytes memory ret) = po.exec(address(exec), abi.encodeCall(ArbExecutorV2.withdraw, (address(0), 1)));
        assertFalse(ok);
        assertEq(_errStr(ret), "ETH_TRANSFER_FAILED");
        assertEq(address(exec).balance, SEED_ETH);
    }

    function test_withdraw_reentrancyFromOwnerReceiveHook_blocked() public {
        ProgrammableOwner po = new ProgrammableOwner();
        vm.prank(owner);
        exec.transferOwnership(address(po));
        po.exec(address(exec), abi.encodeCall(ArbExecutorV2.acceptOwnership, ()));
        po.configure(false, true, address(exec));
        (bool ok, ) = po.exec(address(exec), abi.encodeCall(ArbExecutorV2.withdraw, (address(0), 1 ether)));
        assertTrue(ok, "outer withdraw succeeds");
        assertFalse(po.reenterOk(), "inner re-entrant withdraw must fail");
        // Error(string) "REENTRANT_CALL"
        assertEq(po.reenterRet(), abi.encodeWithSignature("Error(string)", "REENTRANT_CALL"));
        assertEq(address(po).balance, 1 ether, "owner got exactly one withdrawal");
        assertEq(address(exec).balance, SEED_ETH - 1 ether);
    }

    // ------------------------------------------------------------- ETH intake / no generic call surface

    function test_receive_acceptsPlainEth() public {
        vm.deal(attacker, 1 ether);
        vm.prank(attacker);
        (bool ok, ) = address(exec).call{value: 1 ether}("");
        assertTrue(ok);
        assertEq(address(exec).balance, SEED_ETH + 1 ether);
    }

    function test_unknownSelector_fromEoa_reverts() public {
        vm.prank(attacker);
        (bool ok, bytes memory ret) = address(exec).call(abi.encodeWithSelector(0xdeadbeef, uint256(1), uint256(2)));
        assertFalse(ok);
        assertEq(_errStr(ret), "UNEXPECTED_CALLBACK_POOL");
        vm.prank(attacker);
        (ok, ) = address(exec).call(hex"01");
        assertFalse(ok);
    }
}
