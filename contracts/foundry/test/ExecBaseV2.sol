// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ExecBase} from "./ExecBase.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {
    MockV3PoolWithSlot0,
    MockPancakeV3PoolWithSlot0,
    MockPoolManagerV2,
    RevertingPool,
    ShortDataPool
} from "./mocks/MocksV2.sol";
import {MockERC20, MockV2Pair} from "./mocks/Mocks.sol";

abstract contract ExecBaseV2 is ExecBase {
    ArbExecutorV2 internal execV2;

    function setUp() public virtual override {
        super.setUp();

        // Upgrade PM etched code with MockPoolManagerV2 (inherits MockPoolManager + adds extsload)
        vm.etch(PM, address(new MockPoolManagerV2()).code);
        MockPoolManagerV2(payable(PM)).setRates(10000, 10000);

        // Deploy pinned ArbExecutorV2
        execV2 = _deployPinnedV2(owner);
        require(execV2.owner() == owner, "fixture: execV2 owner");

        // Seed execV2 balances identical to execV1
        Q.mint(address(execV2), SEED_Q);
        B.mint(address(execV2), SEED_B);
        X.mint(address(execV2), SEED_X);
        MockERC20(WETH).mint(address(execV2), SEED_WETH);
        vm.deal(address(execV2), SEED_ETH);
    }

    function _deployPinnedV2(address deployer) internal returns (ArbExecutorV2 e) {
        bytes memory code = _readHex("../build/ArbExecutorV2.creation.hex");
        vm.startPrank(deployer);
        address a;
        assembly {
            a := create(0, add(code, 0x20), mload(code))
        }
        vm.stopPrank();
        require(a != address(0), "pinned V2 creation failed");
        e = ArbExecutorV2(payable(a));
    }

    function _mkV3WithSlot0(
        address t0,
        address t1,
        uint256 bps01,
        uint256 bps10,
        uint256 liq0,
        uint256 liq1,
        uint160 sqrtP
    ) internal returns (MockV3PoolWithSlot0 p) {
        p = new MockV3PoolWithSlot0(t0, t1);
        p.setRates(bps01, bps10);
        p.setSqrtPriceX96(sqrtP);
        if (liq0 > 0) MockERC20(t0).mint(address(p), liq0);
        if (liq1 > 0) MockERC20(t1).mint(address(p), liq1);
    }

    function _mkPancakeV3WithSlot0(
        address t0,
        address t1,
        uint256 bps01,
        uint256 bps10,
        uint256 liq0,
        uint256 liq1,
        uint160 sqrtP
    ) internal returns (MockPancakeV3PoolWithSlot0 p) {
        p = new MockPancakeV3PoolWithSlot0(t0, t1);
        p.setRates(bps01, bps10);
        p.setSqrtPriceX96(sqrtP);
        if (liq0 > 0) MockERC20(t0).mint(address(p), liq0);
        if (liq1 > 0) MockERC20(t1).mint(address(p), liq1);
    }

    function _planV2(
        bytes memory legA,
        bytes memory legB,
        address quote,
        address base,
        uint8 dir,
        uint256 amountIn,
        uint256 minProfit
    ) internal view returns (ArbExecutorV2.ArbPlan memory p) {
        p.legA = legA;
        p.legB = legB;
        p.tokenQuote = quote;
        p.tokenBase = base;
        p.direction = dir;
        p.amountIn = amountIn;
        p.minProfit = minProfit;
        p.deadline = block.timestamp + 1000;
        p.maxBlockNumber = BLOCK_NOW + 1000;
    }

    function _honestV2()
        internal
        returns (
            MockV3PoolWithSlot0 v3,
            MockV2Pair v2,
            ArbExecutorV2.ArbPlan memory p
        )
    {
        v3 = _mkV3WithSlot0(address(Q), address(B), 10000, 10000, 0, 1_000_000e18, 79228162514264337593543950336);
        v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        p = _planV2(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
    }

    function _runGuarded(
        ArbExecutorV2.ArbPlan memory p,
        ArbExecutorV2.PoolGuard[] memory g
    ) internal {
        vm.prank(owner);
        execV2.executeArbGuarded(p, g);
    }

    function _tryRunGuarded(
        ArbExecutorV2.ArbPlan memory p,
        ArbExecutorV2.PoolGuard[] memory g
    ) internal returns (bool ok, bytes memory ret) {
        vm.prank(owner);
        (ok, ret) = address(execV2).call(
            abi.encodeCall(execV2.executeArbGuarded, (p, g))
        );
    }

    function _runV2ExecuteArb(ArbExecutorV2.ArbPlan memory p) internal {
        vm.prank(owner);
        execV2.executeArb(p);
    }
}
