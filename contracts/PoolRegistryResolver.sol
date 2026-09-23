// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

contract PoolRegistryResolver {
    struct PoolInfo {
        address pool;
        address token0;
        address token1;
        uint24 fee;
        address factory;
        bool isV3;
        bool ok;
    }

    function resolveBatch(address[] calldata pools) external view returns (PoolInfo[] memory res) {
        res = new PoolInfo[](pools.length);
        for (uint256 i = 0; i < pools.length; i++) {
            address p = pools[i];
            res[i].pool = p;
            
            // token0() = 0x0dfe1681
            (bool ok0, bytes memory d0) = p.staticcall(hex"0dfe1681");
            if (!ok0 || d0.length < 32) {
                continue;
            }
            res[i].token0 = abi.decode(d0, (address));

            // token1() = 0xd21220a7
            (bool ok1, bytes memory d1) = p.staticcall(hex"d21220a7");
            if (!ok1 || d1.length < 32) {
                continue;
            }
            res[i].token1 = abi.decode(d1, (address));

            // fee() = 0xddca3f43
            (bool okFee, bytes memory dFee) = p.staticcall(hex"ddca3f43");
            if (okFee && dFee.length >= 32) {
                res[i].fee = abi.decode(dFee, (uint24));
                res[i].isV3 = true;
            } else {
                res[i].fee = 0;
                res[i].isV3 = false;
            }

            // factory() = 0xc45a0155
            (bool okFact, bytes memory dFact) = p.staticcall(hex"c45a0155");
            if (okFact && dFact.length >= 32) {
                res[i].factory = abi.decode(dFact, (address));
            }

            res[i].ok = true;
        }
    }
}
