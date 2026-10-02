// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {MockV3Pool, MockPoolManager, MockV2Pair} from "./Mocks.sol";

/// @notice Mock Uniswap V3 Pool supporting slot0() with sqrtPriceX96.
contract MockV3PoolWithSlot0 is MockV3Pool {
    uint160 public sqrtPriceX96 = 79228162514264337593543950336; // 1:1 Q96
    int24 public tick = 0;
    uint16 public observationIndex = 0;
    uint16 public observationCardinality = 1;
    uint16 public observationCardinalityNext = 1;
    uint8 public feeProtocol = 0;
    bool public unlocked = true;

    constructor(address t0, address t1) MockV3Pool(t0, t1) {}

    function setSqrtPriceX96(uint160 p) external {
        sqrtPriceX96 = p;
    }

    function slot0()
        external
        view
        returns (
            uint160,
            int24,
            uint16,
            uint16,
            uint16,
            uint8,
            bool
        )
    {
        return (
            sqrtPriceX96,
            tick,
            observationIndex,
            observationCardinality,
            observationCardinalityNext,
            feeProtocol,
            unlocked
        );
    }
}

/// @notice Mock Pancake V3 Pool where feeProtocol is uint32 instead of uint8.
contract MockPancakeV3PoolWithSlot0 is MockV3Pool {
    uint160 public sqrtPriceX96 = 79228162514264337593543950336;
    int24 public tick = 0;
    uint16 public observationIndex = 0;
    uint16 public observationCardinality = 1;
    uint16 public observationCardinalityNext = 1;
    uint32 public feeProtocol = 0; // differs from Uniswap V3 (uint32 vs uint8)
    bool public unlocked = true;

    constructor(address t0, address t1) MockV3Pool(t0, t1) {}

    function setSqrtPriceX96(uint160 p) external {
        sqrtPriceX96 = p;
    }

    function slot0()
        external
        view
        returns (
            uint160,
            int24,
            uint16,
            uint16,
            uint16,
            uint32,
            bool
        )
    {
        return (
            sqrtPriceX96,
            tick,
            observationIndex,
            observationCardinality,
            observationCardinalityNext,
            feeProtocol,
            unlocked
        );
    }
}

/// @notice Mock PoolManager with v4-core slot 6 State storage and extsload.
contract MockPoolManagerV2 is MockPoolManager {
    /// @dev Storage slot 6 matches Uniswap v4-core `_pools` mapping slot.
    ///      Source: Uniswap v4-core StateLibrary.
    bytes32 internal constant POOLS_SLOT = bytes32(uint256(6));

    /// @dev Stores Slot0 into the exact EVM storage slot derived from (poolId, POOLS_SLOT).
    function setPoolSlot0(
        bytes32 poolId,
        uint160 sqrtPriceX96,
        int24 tickVal,
        uint24 protocolFeeVal,
        uint24 lpFeeVal
    ) external {
        bytes32 stateSlot = keccak256(abi.encode(poolId, POOLS_SLOT));
        // Pack into 32 bytes: uint160 sqrtPriceX96 at bits 0..159, then tick, protocolFee, lpFee
        bytes32 packedWord = bytes32(
            uint256(sqrtPriceX96) |
            (uint256(uint24(tickVal)) << 160) |
            (uint256(protocolFeeVal) << 184) |
            (uint256(lpFeeVal) << 208)
        );
        assembly {
            sstore(stateSlot, packedWord)
        }
    }

    /// @dev Reads storage slot directly, matching IPoolManager.extsload(bytes32).
    function extsload(bytes32 slot) external view returns (bytes32 val) {
        assembly {
            val := sload(slot)
        }
    }
}

/// @notice Mock pool that reverts on any call.
contract RevertingPool {
    fallback() external {
        revert("MOCK_REVERTING_POOL");
    }
}

/// @notice Mock pool that returns truncated data (< 32 bytes).
contract ShortDataPool {
    fallback() external {
        bytes memory shortData = hex"1234";
        assembly {
            return(add(shortData, 32), 2)
        }
    }
}

/// @notice Mock pair that returns reserve exceeding uint112.
contract OverflowReservePair {
    uint256 internal _r0;
    uint256 internal _r1;

    function setReserves(uint256 r0, uint256 r1) external {
        _r0 = r0;
        _r1 = r1;
    }

    function getReserves() external view returns (uint256, uint256, uint32) {
        return (_r0, _r1, 0);
    }
}

