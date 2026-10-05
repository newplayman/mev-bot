// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {VmSafe} from "forge-std/Vm.sol";
import {ExecBaseV2} from "./ExecBaseV2.sol";
import {ArbExecutorV1} from "arb/ArbExecutorV1.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {MockV3PoolWithSlot0, MockPoolManagerV2} from "./mocks/MocksV2.sol";
import {MockV2Pair} from "./mocks/Mocks.sol";
import {PoolKey} from "arb/ExecSimArbV4.sol";

contract ConstArbSys {
    function arbBlockNumber() external pure returns (uint256) { return 500; }
}

contract GasRealTest is ExecBaseV2 {
    MockV3PoolWithSlot0 v3;
    MockV2Pair v2;
    ArbExecutorV2.ArbPlan p;
    ArbExecutorV2.ArbPlan pV4;
    bytes32 pId;

    function _cdCost(bytes memory cd) internal pure returns (uint256 nz, uint256 z, uint256 gasCost) {
        for (uint256 i; i < cd.length; i++) { if (cd[i] != 0) nz++; else z++; }
        gasCost = nz * 16 + z * 4;
    }

    function setUp() public override {
        super.setUp();
        if (vm.envOr("CONST_ARBSYS", false)) { vm.etch(ARBSYS, address(new ConstArbSys()).code); }
        (v3, v2, ) = _honestV2();
        p = _planV2(_v3Leg(address(v3)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        PoolKey memory key = PoolKey({currency0: address(Q), currency1: address(B), fee: 500, tickSpacing: 10, hooks: address(0)});
        pId = keccak256(abi.encode(key));
        MockPoolManagerV2(payable(PM)).setPoolSlot0(pId, 1000, 0, 0, 0);
        pV4 = _planV2(abi.encode(key), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
    }

    function _report(string memory tag, ArbExecutorV2.ArbPlan memory pl, ArbExecutorV2.PoolGuard[] memory g) internal returns (VmSafe.Gas memory lg) {
        bytes memory cd = abi.encodeCall(execV2.executeArbGuarded, (pl, g));
        (uint256 nz, uint256 z, uint256 cdGas) = _cdCost(cd);
        vm.prank(owner);
        execV2.executeArbGuarded(pl, g);
        lg = vm.lastCallGas();
        assertGe(lg.gasTotalUsed, 21000, "gasTotalUsed must be >= 21000 base tx gas (requires isolate mode)");
        emit log_named_string("case", tag);
        emit log_named_uint("  calldata_len", cd.length);
        emit log_named_uint("  calldata_nonzero_bytes", nz);
        emit log_named_uint("  calldata_zero_bytes", z);
        emit log_named_uint("  calldata_intrinsic_gas(16/4)", cdGas);
        emit log_named_uint("  21000+calldata intrinsic", 21000 + cdGas);
        emit log_named_uint("  lastCallGas.gasTotalUsed", lg.gasTotalUsed);
        emit log_named_uint("  lastCallGas.gasLimit", lg.gasLimit);
        emit log_named_uint("  lastCallGas.gasMemoryUsed", lg.gasMemoryUsed);
    }

    function test_real_kind1() public {
        (uint112 r0, , ) = v2.getReserves();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: uint256(r0) + 100, hi: uint256(r0) + 200, which: 0});
        VmSafe.Gas memory lg = _report("kind1 fail", p, g);
        // 防退化阈值（非验收目标）
        assertLe(lg.gasTotalUsed, 50000, "regression ceiling: single guard <= 50,000");
    }

    function test_real_kind2() public {
        uint160 x = v3.sqrtPriceX96();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 2, target: address(v3), poolId: bytes32(0), lo: uint256(x) + 100, hi: uint256(x) + 200, which: 0});
        VmSafe.Gas memory lg = _report("kind2 fail", p, g);
        // 防退化阈值（非验收目标）
        assertLe(lg.gasTotalUsed, 50000, "regression ceiling: single guard <= 50,000");
    }

    function test_real_kind3() public {
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 3, target: PM, poolId: pId, lo: 2000, hi: 3000, which: 0});
        VmSafe.Gas memory lg = _report("kind3 fail", pV4, g);
        // 防退化阈值（非验收目标）
        assertLe(lg.gasTotalUsed, 50000, "regression ceiling: single guard <= 50,000");
    }

    function test_real_2guards() public {
        (uint112 r0, , ) = v2.getReserves();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](2);
        g[0] = ArbExecutorV2.PoolGuard({kind: 2, target: address(v3), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        g[1] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: uint256(r0) + 100, hi: uint256(r0) + 200, which: 0});
        VmSafe.Gas memory lg = _report("2 guards 2nd fail", p, g);
        // 防退化阈值（非验收目标）
        assertLe(lg.gasTotalUsed, 60000, "regression ceiling: 2 guards <= 60,000");
    }

    function test_real_4guards() public {
        uint160 x = v3.sqrtPriceX96();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](4);
        g[0] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        g[1] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 1});
        g[2] = ArbExecutorV2.PoolGuard({kind: 2, target: address(v3), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        g[3] = ArbExecutorV2.PoolGuard({kind: 2, target: address(v3), poolId: bytes32(0), lo: uint256(x) + 10, hi: uint256(x) + 20, which: 0});
        VmSafe.Gas memory lg = _report("4 guards 4th fail", p, g);
        // 防退化阈值（非验收目标）
        assertLe(lg.gasTotalUsed, 70000, "regression ceiling: 4 guards <= 70,000");
    }

    function test_real_guard_pass_overhead_vs_v1() public {
        ArbExecutorV1.ArbPlan memory pV1 = ArbExecutorV1.ArbPlan({
            legA: p.legA,
            legB: p.legB,
            tokenQuote: p.tokenQuote,
            tokenBase: p.tokenBase,
            direction: p.direction,
            amountIn: p.amountIn,
            minProfit: p.minProfit,
            deadline: p.deadline,
            maxBlockNumber: p.maxBlockNumber
        });

        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](2);
        g[0] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        g[1] = ArbExecutorV2.PoolGuard({kind: 2, target: address(v3), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});

        bytes memory cdV1 = abi.encodeCall(exec.executeArb, (pV1));
        bytes memory cdV2 = abi.encodeCall(execV2.executeArb, (p));
        bytes memory cdGuarded = abi.encodeCall(execV2.executeArbGuarded, (p, g));

        emit log_named_uint("calldata len V1 executeArb", cdV1.length);
        emit log_named_uint("calldata len V2 executeArb", cdV2.length);
        emit log_named_uint("calldata len V2 guarded(2 guards)", cdGuarded.length);
        assertEq(cdV1.length, 516, "V1 calldata len must be 516 B");
        assertEq(cdV2.length, 516, "V2 calldata len must be 516 B");
        assertEq(cdGuarded.length, 964, "V2 guarded calldata len must be 964 B");

        // Measure on identical starting state via snapshot/revert
        uint256 s0 = vm.snapshotState();
        vm.prank(owner);
        exec.executeArb(pV1);
        uint256 gasV1 = vm.lastCallGas().gasTotalUsed;
        vm.revertToState(s0);

        s0 = vm.snapshotState();
        vm.prank(owner);
        execV2.executeArb(p);
        uint256 gasV2Plain = vm.lastCallGas().gasTotalUsed;
        vm.revertToState(s0);

        s0 = vm.snapshotState();
        vm.prank(owner);
        execV2.executeArbGuarded(p, g);
        uint256 gasGuarded = vm.lastCallGas().gasTotalUsed;
        vm.revertToState(s0);

        assertGe(gasV1, 21000, "isolate mode required: gasV1 >= 21000");
        assertGe(gasV2Plain, 21000, "isolate mode required: gasV2Plain >= 21000");
        assertGe(gasGuarded, 21000, "isolate mode required: gasGuarded >= 21000");

        emit log_named_uint("[same-state] V1 executeArb", gasV1);
        emit log_named_uint("[same-state] V2 executeArb (no guards)", gasV2Plain);
        emit log_named_uint("[same-state] V2 guarded 2 pass", gasGuarded);
        emit log_named_uint("[same-state] guarded - V1", gasGuarded - gasV1);
        emit log_named_uint("[same-state] guarded - V2 unguarded", gasGuarded - gasV2Plain);

        assertEq(gasV1, 306409, "V1 executeArb gas on same-state");
        assertEq(gasV2Plain, 306543, "V2 unguarded executeArb gas on same-state");
        assertEq(gasGuarded, 314991, "V2 guarded 2-pass gas on same-state");
        assertEq(gasGuarded - gasV1, 8582, "guard overhead vs V1 must be +8,582 gas");
    }

    function test_real_kind1_in_gasleft_style() public {
        (uint112 r0, , ) = v2.getReserves();
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 1, target: address(v2), poolId: bytes32(0), lo: uint256(r0) + 100, hi: uint256(r0) + 200, which: 0});
        vm.prank(owner);
        uint256 a = gasleft();
        execV2.executeArbGuarded(p, g);
        emit log_named_uint("gasleft-style kind1 exec gas (setUp-created, not in-test-created pools)", a - gasleft());
    }
}
