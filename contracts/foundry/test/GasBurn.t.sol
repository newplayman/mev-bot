// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {VmSafe} from "forge-std/Vm.sol";
import {ExecBaseV2} from "./ExecBaseV2.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {MockV2Pair} from "./mocks/Mocks.sol";
import {MockV3PoolWithSlot0, MockPoolManagerV2} from "./mocks/MocksV2.sol";
import {PoolKey} from "arb/ExecSimArbV4.sol";

/// invalid opcode / out of gas fallback
contract BurnAny {
    fallback() external { assembly { invalid() } }
}

contract BurnPair {
    address public token0;
    address public token1;
    constructor(address a, address b) { token0 = a; token1 = b; }
    fallback() external { assembly { invalid() } }
}

contract GasBurnTest is ExecBaseV2 {
    MockV3PoolWithSlot0 v3;
    MockV2Pair v2;
    ArbExecutorV2.ArbPlan p;

    function setUp() public override {
        super.setUp();
        (v3, v2, ) = _honestV2();
        p = _planV2(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
    }

    function _burnOut(ArbExecutorV2.ArbPlan memory pl, ArbExecutorV2.PoolGuard[] memory g, string memory tag) internal {
        bytes memory cd = abi.encodeCall(execV2.executeArbGuarded, (pl, g));
        vm.prank(owner);
        (bool ok, ) = address(execV2).call{gas: 1_000_000}(cd);
        VmSafe.Gas memory lg = vm.lastCallGas();
        assertGe(lg.gasTotalUsed, 21000, "gasTotalUsed must be >= 21000 base tx gas (requires isolate mode)");
        emit log_named_string("burn case", tag);
        emit log_named_uint("  call ok", ok ? 1 : 0);
        emit log_named_uint("  gasLimit", lg.gasLimit);
        emit log_named_uint("  lastCallGas.gasTotalUsed", lg.gasTotalUsed);
        assertTrue(ok, "must return cleanly on invalid pool burn");
        assertLe(lg.gasTotalUsed, 100_000, "m1/F3: skip path total gas must be <= 100,000 under isolate mode");
    }

    /// kind 1 (Uniswap V2 reserves) INVALID opcode pool burn
    function test_burn_k1_invalid_pair() public {
        BurnPair bp = new BurnPair(address(B), address(Q));
        ArbExecutorV2.ArbPlan memory pl = _planV2(_v3Leg(address(v3)), _v2Leg(address(bp), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 1, target: address(bp), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        _burnOut(pl, g, "k1 INVALID pair");
    }

    /// kind 2 (Uniswap V3 slot0) INVALID opcode pool burn
    function test_burn_k2_invalid_pool() public {
        BurnPair bp = new BurnPair(address(Q), address(B));
        ArbExecutorV2.ArbPlan memory pl = _planV2(abi.encode(address(bp)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 2, target: address(bp), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        _burnOut(pl, g, "k2 INVALID pool");
    }

    /// kind 3 (Uniswap V4 extsload) INVALID opcode PoolManager burn
    function test_burn_k3_invalid_pm() public {
        PoolKey memory key = PoolKey({currency0: address(Q), currency1: address(B), fee: 500, tickSpacing: 10, hooks: address(0)});
        bytes32 pId = keccak256(abi.encode(key));
        vm.etch(PM, address(new BurnAny()).code);
        ArbExecutorV2.ArbPlan memory pl = _planV2(abi.encode(key), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 3, target: PM, poolId: pId, lo: 0, hi: type(uint256).max, which: 0});
        _burnOut(pl, g, "k3 INVALID PoolManager");
    }

    /// Worst-case scenario: 3 guards pass, 4th guard burns in an INVALID pool
    function test_burn_4th_guard() public {
        BurnPair bp = new BurnPair(address(Q), address(B));
        ArbExecutorV2.ArbPlan memory pl = _planV2(abi.encode(address(bp)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](4);
        g[0] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        g[1] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 1});
        g[2] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        g[3] = ArbExecutorV2.PoolGuard({kind: 2, target: address(bp), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        _burnOut(pl, g, "3 pass then k2 burn on 4th");
    }

    /// Cold read test under isolate mode:
    /// In an isolated environment without pre-warmed cache, legitimate guard reads (kind 1, 2, 3) must
    /// succeed within the allocated gas budgets (30k/30k/15k) and NOT fail or revert.
    /// This locks in the constraint: guard gas limits must never be set lower than true cold-read cost.
    function test_cold_read_guards_pass_under_caps() public {
        // Prepare freshly deployed pools for true cold reading
        MockV3PoolWithSlot0 coldV3 = new MockV3PoolWithSlot0(address(Q), address(B));
        Q.mint(address(coldV3), 1000e18);
        B.mint(address(coldV3), 1000e18);
        MockV2Pair coldV2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);

        PoolKey memory key = PoolKey({currency0: address(Q), currency1: address(B), fee: 500, tickSpacing: 10, hooks: address(0)});
        bytes32 pId = keccak256(abi.encode(key));
        MockPoolManagerV2(payable(PM)).setPoolSlot0(pId, 79228162514264337593543950336, 0, 0, 0);

        // Guard for kind 1 (V2 pair reserves)
        (uint112 r0, , ) = coldV2.getReserves();
        ArbExecutorV2.PoolGuard[] memory g1 = new ArbExecutorV2.PoolGuard[](1);
        g1[0] = ArbExecutorV2.PoolGuard({kind: 1, target: address(coldV2), poolId: bytes32(0), lo: uint256(r0), hi: uint256(r0), which: 0});
        ArbExecutorV2.ArbPlan memory pl1 = _planV2(_v3Leg(address(v3)), _v2Leg(address(coldV2), 30), address(Q), address(B), 1, 10e18, 0);

        bytes memory cd1 = abi.encodeCall(execV2.executeArbGuarded, (pl1, g1));
        vm.prank(owner);
        (bool ok1, ) = address(execV2).call{gas: 1_000_000}(cd1);
        VmSafe.Gas memory lg1 = vm.lastCallGas();
        assertGe(lg1.gasTotalUsed, 21000, "gasTotalUsed must be >= 21000 base tx gas (requires isolate mode)");
        assertTrue(ok1, "kind1 cold read must succeed within 30k gas cap");

        // Guard for kind 2 (V3 slot0)
        uint160 pX96 = coldV3.sqrtPriceX96();
        ArbExecutorV2.PoolGuard[] memory g2 = new ArbExecutorV2.PoolGuard[](1);
        g2[0] = ArbExecutorV2.PoolGuard({kind: 2, target: address(coldV3), poolId: bytes32(0), lo: uint256(pX96), hi: uint256(pX96), which: 0});
        ArbExecutorV2.ArbPlan memory pl2 = _planV2(_v3Leg(address(coldV3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);

        bytes memory cd2 = abi.encodeCall(execV2.executeArbGuarded, (pl2, g2));
        vm.prank(owner);
        (bool ok2, ) = address(execV2).call{gas: 1_000_000}(cd2);
        VmSafe.Gas memory lg2 = vm.lastCallGas();
        assertGe(lg2.gasTotalUsed, 21000, "gasTotalUsed must be >= 21000 base tx gas (requires isolate mode)");
        assertTrue(ok2, "kind2 cold read must succeed within 30k gas cap");

        // Guard for kind 3 (V4 extsload)
        ArbExecutorV2.PoolGuard[] memory g3 = new ArbExecutorV2.PoolGuard[](1);
        g3[0] = ArbExecutorV2.PoolGuard({kind: 3, target: PM, poolId: pId, lo: 1, hi: type(uint256).max, which: 0});
        ArbExecutorV2.ArbPlan memory pl3 = _planV2(abi.encode(key), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);

        bytes memory cd3 = abi.encodeCall(execV2.executeArbGuarded, (pl3, g3));
        vm.prank(owner);
        (bool ok3, ) = address(execV2).call{gas: 1_000_000}(cd3);
        VmSafe.Gas memory lg3 = vm.lastCallGas();
        assertGe(lg3.gasTotalUsed, 21000, "gasTotalUsed must be >= 21000 base tx gas (requires isolate mode)");
        assertTrue(ok3, "kind3 cold read must succeed within 15k gas cap");
    }
}
