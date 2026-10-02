// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ExecBaseV2} from "./ExecBaseV2.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {PoolKey} from "arb/ExecSimArbV4.sol";
import {MockV3PoolWithSlot0, MockPoolManagerV2} from "./mocks/MocksV2.sol";
import {MockV2Pair, MockERC20} from "./mocks/Mocks.sol";

contract ArbExecutorV2PythonE2ETest is ExecBaseV2 {
    event ArbSkipped(uint8 guardIndex, uint256 observed);
    event ArbExecuted(
        address indexed tokenQuote,
        address indexed tokenBase,
        uint8 direction,
        uint256 amountIn,
        uint256 minProfit,
        uint256 realizedProfit
    );

    address internal constant FIXTURE_DEPLOYER = 0x000000000000000000000000000000000000bEEF;

    MockERC20 internal qE2E;
    MockERC20 internal bE2E;
    MockV3PoolWithSlot0 internal v3E2E;
    MockV2Pair internal v2E2E;

    function setUp() public override {
        super.setUp();

        vm.startPrank(FIXTURE_DEPLOYER);
        qE2E = new MockERC20();
        bE2E = new MockERC20();
        v3E2E = new MockV3PoolWithSlot0(address(qE2E), address(bE2E));
        v2E2E = new MockV2Pair(address(bE2E), address(qE2E));
        vm.stopPrank();

        // Setup pool states and liquidity
        v3E2E.setRates(10000, 10000);
        v3E2E.setSqrtPriceX96(79228162514264337593543950336); // 1.0
        bE2E.mint(address(v3E2E), 1_000_000e18);

        bE2E.mint(address(v2E2E), 1000e18);
        qE2E.mint(address(v2E2E), 1100e18);
        v2E2E.sync();

        // Seed execV2 with qE2E and bE2E
        qE2E.mint(address(execV2), 100e18);
        bE2E.mint(address(execV2), 100e18);

        // Seed MORPHO with qE2E for flashLoan
        qE2E.mint(MORPHO, 1_000_000e18);

        // Seed PM with qE2E and bE2E for V4 swaps
        qE2E.mint(PM, 1_000_000e18);
        bE2E.mint(PM, 1_000_000e18);
    }

    function test_e2e_python_calldata_pass_executes() public {
        bytes memory calldataPass = _readHex("test/fixtures/guarded_calldata_pass.hex");

        vm.expectEmit(true, true, false, false);
        emit ArbExecuted(address(qE2E), address(bE2E), 1, 10e18, 1000, 0);

        vm.prank(owner);
        (bool ok, ) = address(execV2).call(calldataPass);
        assertTrue(ok, "executeArbGuarded call failed");
    }

    function test_e2e_python_calldata_fail_skips() public {
        bytes memory calldataFail = _readHex("test/fixtures/guarded_calldata_fail.hex");

        // Expect ArbSkipped for guard index 0 with observed sqrtPriceX96
        vm.expectEmit(true, true, true, true);
        emit ArbSkipped(0, 79228162514264337593543950336);

        uint256 qBefore = qE2E.balanceOf(address(execV2));

        vm.prank(owner);
        (bool ok, ) = address(execV2).call(calldataFail);
        assertTrue(ok, "executeArbGuarded skipped call should return true");

        // Verify state is clean and no funds were spent
        assertEq(qE2E.balanceOf(address(execV2)), qBefore, "balance should not change on skip");
    }

    function test_e2e_python_calldata_fail_second_skips() public {
        bytes memory calldataFailSecond = _readHex("test/fixtures/guarded_calldata_fail_second.hex");

        // Expect ArbSkipped for guard index 1 with observed reserve0 (1000e18)
        vm.expectEmit(true, true, true, true);
        emit ArbSkipped(1, 1000000000000000000000);

        uint256 qBefore = qE2E.balanceOf(address(execV2));

        vm.prank(owner);
        (bool ok, ) = address(execV2).call(calldataFailSecond);
        assertTrue(ok, "executeArbGuarded skipped second call should return true");

        assertEq(qE2E.balanceOf(address(execV2)), qBefore, "balance should not change on skip");
    }

    function test_e2e_python_calldata_v4_pass_executes() public {
        PoolKey memory key = PoolKey({
            currency0: address(qE2E),
            currency1: address(bE2E),
            fee: 500,
            tickSpacing: 10,
            hooks: address(0)
        });
        bytes32 pId = keccak256(abi.encode(key));
        MockPoolManagerV2(payable(PM)).setPoolSlot0(pId, 79228162514264337593543950336, 0, 0, 0);

        bytes memory calldataPass = _readHex("test/fixtures/guarded_calldata_v4_pass.hex");

        vm.expectEmit(true, true, false, false);
        emit ArbExecuted(address(qE2E), address(bE2E), 1, 10e18, 1000, 0);

        vm.prank(owner);
        (bool ok, ) = address(execV2).call(calldataPass);
        assertTrue(ok, "executeArbGuarded v4 pass call failed");
    }

    function test_e2e_python_calldata_v4_fail_skips() public {
        PoolKey memory key = PoolKey({
            currency0: address(qE2E),
            currency1: address(bE2E),
            fee: 500,
            tickSpacing: 10,
            hooks: address(0)
        });
        bytes32 pId = keccak256(abi.encode(key));
        MockPoolManagerV2(payable(PM)).setPoolSlot0(pId, 79228162514264337593543950336, 0, 0, 0);

        bytes memory calldataFail = _readHex("test/fixtures/guarded_calldata_v4_fail.hex");

        // Expect ArbSkipped for guard index 0 with observed sqrtPriceX96
        vm.expectEmit(true, true, true, true);
        emit ArbSkipped(0, 79228162514264337593543950336);

        uint256 qBefore = qE2E.balanceOf(address(execV2));

        vm.prank(owner);
        (bool ok, ) = address(execV2).call(calldataFail);
        assertTrue(ok, "executeArbGuarded v4 skipped call should return true");

        assertEq(qE2E.balanceOf(address(execV2)), qBefore, "balance should not change on skip");
    }
}
