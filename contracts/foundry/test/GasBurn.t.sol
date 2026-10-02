// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {VmSafe} from "forge-std/Vm.sol";
import {ExecBaseV2} from "./ExecBaseV2.sol";
import {ArbExecutorV2} from "arb/ArbExecutorV2.sol";
import {MockV2Pair} from "./mocks/Mocks.sol";

/// slot0() executes INVALID (0xfe): consumes all gas forwarded to it, like any out-of-gas / invalid-opcode pool.
contract InvalidOpPool {
    address public token0;
    address public token1;
    constructor(address t0, address t1) { token0 = t0; token1 = t1; }
    fallback() external { assembly { invalid() } }
}

contract GasBurnTest is ExecBaseV2 {
    function _run(uint256 gasLimit) internal returns (uint256 used, bool ok) {
        InvalidOpPool bp = new InvalidOpPool(address(Q), address(B));
        MockV2Pair v2 = _mkV2(address(B), address(Q), 1000e18, 1100e18);
        ArbExecutorV2.ArbPlan memory p = _planV2(abi.encode(address(bp)), _v2Leg(address(v2), 30), address(Q), address(B), 1, 10e18, 0);
        ArbExecutorV2.PoolGuard[] memory g = new ArbExecutorV2.PoolGuard[](1);
        g[0] = ArbExecutorV2.PoolGuard({kind: 2, target: address(bp), poolId: bytes32(0), lo: 0, hi: type(uint256).max, which: 0});
        vm.prank(owner);
        uint256 a = gasleft();
        execV2.executeArbGuarded{gas: gasLimit}(p, g);
        used = a - gasleft();
        ok = true;
    }
    function test_burn_500k() public {
        (uint256 u, bool ok) = _run(500_000);
        emit log_named_uint("gasLimit", 500_000);
        emit log_named_uint("gasTotalUsed", u);
        emit log_named_uint("call ok (1=status1)", ok ? 1 : 0);
        assertLe(u, 100_000, "skip path gas must be <= 100,000 when pool burns gas");
    }
    function test_burn_1M() public {
        (uint256 u, bool ok) = _run(1_000_000);
        emit log_named_uint("gasLimit", 1_000_000);
        emit log_named_uint("gasTotalUsed", u);
        emit log_named_uint("call ok (1=status1)", ok ? 1 : 0);
        assertLe(u, 100_000, "m1: skip path gas must be <= 100,000 under 1M limit");
    }
    function test_burn_300k() public {
        (uint256 u, bool ok) = _run(300_000);
        emit log_named_uint("gasLimit", 300_000);
        emit log_named_uint("gasTotalUsed", u);
        emit log_named_uint("call ok (1=status1)", ok ? 1 : 0);
        assertLe(u, 100_000, "skip path gas must be <= 100,000 when pool burns gas");
    }
}
