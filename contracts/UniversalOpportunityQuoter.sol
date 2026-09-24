// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

struct PoolKey {
    address currency0;
    address currency1;
    uint24 fee;
    int24 tickSpacing;
    address hooks;
}

struct SwapParams {
    bool zeroForOne;
    int256 amountSpecified;
    uint160 sqrtPriceLimitX96;
}

interface IPoolManager {
    function unlock(bytes calldata data) external returns (bytes memory);
    function swap(
        PoolKey memory key,
        SwapParams memory params,
        bytes calldata hookData
    ) external returns (int256 delta);
}

interface IUniswapV3Pool {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160 sqrtPriceLimitX96,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1);
}

interface IUniswapV2Pair {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function getReserves() external view returns (uint112 reserve0, uint112 reserve1, uint32 blockTimestampLast);
}

contract UniversalOpportunityQuoter {
    address public constant POOL_MANAGER = 0x8366a39CC670B4001A1121B8F6A443A643e40951;

    uint8 public constant MODEL_UNSUPPORTED = 0;
    uint8 public constant MODEL_V3_EXACT = 1;
    uint8 public constant MODEL_V2_ADAPTER_VERIFIED_FEE = 2;
    uint8 public constant MODEL_V4_EXACT = 3;

    uint160 internal constant MIN_SQRT_RATIO = 4295128739 + 1;
    uint160 internal constant MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342 - 1;

    error V4QuoteDelta(int128 amount0, int128 amount1);

    function _revertDeltas(int256 amount0Delta, int256 amount1Delta) internal pure {
        assembly {
            let ptr := mload(0x40)
            mstore(ptr, amount0Delta)
            mstore(add(ptr, 0x20), amount1Delta)
            revert(ptr, 0x40)
        }
    }

    // Callbacks for V3 variants
    function uniswapV3SwapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }
    function pancakeV3SwapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }
    function algebraSwapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }
    function ramsesV3SwapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }
    function ramsesSwapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }
    function swapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }

    // Callback for V4
    function unlockCallback(bytes calldata rawData) external returns (bytes memory) {
        require(msg.sender == POOL_MANAGER, "ONLY_PM");
        (PoolKey memory key, bool zeroForOne, int256 amountSpecified, uint160 sqrtPriceLimit) = 
            abi.decode(rawData, (PoolKey, bool, int256, uint160));
        SwapParams memory params = SwapParams({
            zeroForOne: zeroForOne,
            amountSpecified: amountSpecified,
            sqrtPriceLimitX96: sqrtPriceLimit
        });
        int256 delta = IPoolManager(POOL_MANAGER).swap(key, params, "");
        int128 delta0;
        int128 delta1;
        assembly {
            delta0 := sar(128, delta)
            delta1 := signextend(15, delta)
        }
        revert V4QuoteDelta(delta0, delta1);
    }

    // Fallback for any other V3 variant callback
    fallback(bytes calldata data) external returns (bytes memory) {
        if (data.length >= 68) {
            int256 a0;
            int256 a1;
            assembly {
                a0 := calldataload(4)
                a1 := calldataload(36)
            }
            _revertDeltas(a0, a1);
        }
        revert("UNKNOWN_CALLBACK");
    }

    // Quote V4 single swap
    function quoteV4(
        PoolKey memory key,
        address tokenIn,
        uint256 amountIn
    ) public returns (uint256 amountOut, uint8 modelFamily) {
        address c0 = key.currency0 == address(0) ? 0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73 : key.currency0;
        address c1 = key.currency1 == address(0) ? 0x0Bd7D308f8E1639FAb988df18A8011f41EAcAD73 : key.currency1;
        require(tokenIn == c0 || tokenIn == c1, "TOKEN_NOT_IN_POOL");

        bool zeroForOne = (tokenIn == c0);
        uint160 sqrtPriceLimit = zeroForOne ? MIN_SQRT_RATIO : MAX_SQRT_RATIO;
        int256 amountSpecified = -int256(amountIn);
        bytes memory cbData = abi.encode(key, zeroForOne, amountSpecified, sqrtPriceLimit);
        try IPoolManager(POOL_MANAGER).unlock(cbData) {
            revert("V4_DID_NOT_REVERT");
        } catch (bytes memory reason) {
            bytes4 sel;
            assembly {
                sel := mload(add(reason, 32))
            }
            if (sel == V4QuoteDelta.selector) {
                bytes memory payload = new bytes(reason.length - 4);
                for (uint i = 0; i < payload.length; i++) {
                    payload[i] = reason[i + 4];
                }
                (int128 d0, int128 d1) = abi.decode(payload, (int128, int128));
                int128 outDelta = zeroForOne ? d1 : d0;
                if (outDelta < 0) {
                    amountOut = uint256(uint128(-outDelta));
                } else {
                    amountOut = uint256(uint128(outDelta));
                }
                return (amountOut, MODEL_V4_EXACT);
            }
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }
    }

    // Quote V3 single swap (strictly verified V3; no silent fallback to V2)
    function quoteV3(
        address pool,
        address tokenIn,
        uint256 amountIn
    ) public returns (uint256 amountOut, uint8 modelFamily) {
        address t0;
        address t1;
        try IUniswapV3Pool(pool).token0() returns (address _t0) {
            t0 = _t0;
        } catch (bytes memory reason) {
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }
        try IUniswapV3Pool(pool).token1() returns (address _t1) {
            t1 = _t1;
        } catch (bytes memory reason) {
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }

        require(tokenIn == t0 || tokenIn == t1, "TOKEN_NOT_IN_POOL");

        bool zeroForOne = (tokenIn == t0);
        uint160 sqrtPriceLimit = zeroForOne ? MIN_SQRT_RATIO : MAX_SQRT_RATIO;
        try IUniswapV3Pool(pool).swap(
            address(this),
            zeroForOne,
            int256(amountIn),
            sqrtPriceLimit,
            ""
        ) {
            revert("SWAP_DID_NOT_REVERT");
        } catch (bytes memory reason) {
            if (reason.length == 64) {
                (int256 a0, int256 a1) = abi.decode(reason, (int256, int256));
                int256 outD = zeroForOne ? a1 : a0;
                if (outD < 0) {
                    amountOut = uint256(-outD);
                } else {
                    amountOut = uint256(outD);
                }
                return (amountOut, MODEL_V3_EXACT);
            }
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }
    }

    // Explicit V2 adapter with verified fee
    function quoteV2(
        address pool,
        address tokenIn,
        uint256 amountIn,
        uint24 feeBps
    ) public view returns (uint256 amountOut, uint8 modelFamily) {
        require(feeBps > 0 && feeBps < 10000, "INVALID_FEE");

        address t0;
        address t1;
        try IUniswapV2Pair(pool).token0() returns (address _t0) {
            t0 = _t0;
        } catch (bytes memory reason) {
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }
        try IUniswapV2Pair(pool).token1() returns (address _t1) {
            t1 = _t1;
        } catch (bytes memory reason) {
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }

        require(tokenIn == t0 || tokenIn == t1, "TOKEN_NOT_IN_POOL");

        (bool okRes, bytes memory dRes) = pool.staticcall(abi.encodeWithSelector(IUniswapV2Pair.getReserves.selector));
        require(okRes && dRes.length >= 64, "V2_RESERVES_FAILED");
        (uint112 r0, uint112 r1) = abi.decode(dRes, (uint112, uint112));

        bool zeroForOne = (tokenIn == t0);
        uint256 reserveIn = zeroForOne ? uint256(r0) : uint256(r1);
        uint256 reserveOut = zeroForOne ? uint256(r1) : uint256(r0);
        require(reserveIn > 0 && reserveOut > 0 && amountIn > 0, "INSUFFICIENT_LIQUIDITY");

        uint256 amountInWithFee = amountIn * (10000 - feeBps);
        uint256 numerator = amountInWithFee * reserveOut;
        uint256 denominator = (reserveIn * 10000) + amountInWithFee;
        amountOut = numerator / denominator;
        return (amountOut, MODEL_V2_ADAPTER_VERIFIED_FEE);
    }

    function quoteLeg(
        address pool,
        bytes memory poolKeyBytes,
        address tokenIn,
        uint256 amountIn
    ) public returns (uint256 amountOut, uint8 modelFamily) {
        if (poolKeyBytes.length >= 160) {
            PoolKey memory key = abi.decode(poolKeyBytes, (PoolKey));
            return this.quoteV4(key, tokenIn, amountIn);
        } else if (poolKeyBytes.length == 32) {
            uint24 feeBps = abi.decode(poolKeyBytes, (uint24));
            return this.quoteV2(pool, tokenIn, amountIn, feeBps);
        } else if (poolKeyBytes.length == 0) {
            return this.quoteV3(pool, tokenIn, amountIn);
        } else {
            revert("UNSUPPORTED_POOL_FORMAT");
        }
    }

    struct RoundtripResult {
        uint256 sizeUsdg;
        uint8 direction; // 1: A->B, 2: B->A
        uint256 leg1Out;
        uint256 leg2Out;
        int256 grossProfitUsdg; // quoteOut - amtInQuote
        uint8 modelFamilyA;
        uint8 modelFamilyB;
    }

    function quoteRoundtripUniversal(
        address poolA,
        bytes memory poolKeyA,
        address poolB,
        bytes memory poolKeyB,
        address tokQuote,
        address tokBase,
        uint256[] calldata amountsIn
    ) external returns (RoundtripResult memory best) {
        best.grossProfitUsdg = -999999999999999999;
        best.modelFamilyA = MODEL_UNSUPPORTED;
        best.modelFamilyB = MODEL_UNSUPPORTED;

        for (uint256 i = 0; i < amountsIn.length; i++) {
            uint256 amtIn = amountsIn[i];
            // Dir 1: A (Quote -> Base) then B (Base -> Quote)
            try this.quoteLeg(poolA, poolKeyA, tokQuote, amtIn) returns (uint256 outA, uint8 modelA) {
                if (outA > 0 && modelA != MODEL_UNSUPPORTED) {
                    try this.quoteLeg(poolB, poolKeyB, tokBase, outA) returns (uint256 outB, uint8 modelB) {
                        if (outB > 0 && modelB != MODEL_UNSUPPORTED) {
                            int256 gp = int256(outB) - int256(amtIn);
                            if (gp > best.grossProfitUsdg) {
                                best.sizeUsdg = amtIn;
                                best.direction = 1;
                                best.leg1Out = outA;
                                best.leg2Out = outB;
                                best.grossProfitUsdg = gp;
                                best.modelFamilyA = modelA;
                                best.modelFamilyB = modelB;
                            }
                        }
                    } catch {}
                }
            } catch {}

            // Dir 2: B (Quote -> Base) then A (Base -> Quote)
            try this.quoteLeg(poolB, poolKeyB, tokQuote, amtIn) returns (uint256 outB2, uint8 modelB2) {
                if (outB2 > 0 && modelB2 != MODEL_UNSUPPORTED) {
                    try this.quoteLeg(poolA, poolKeyA, tokBase, outB2) returns (uint256 outA2, uint8 modelA2) {
                        if (outA2 > 0 && modelA2 != MODEL_UNSUPPORTED) {
                            int256 gp = int256(outA2) - int256(amtIn);
                            if (gp > best.grossProfitUsdg) {
                                best.sizeUsdg = amtIn;
                                best.direction = 2;
                                best.leg1Out = outB2;
                                best.leg2Out = outA2;
                                best.grossProfitUsdg = gp;
                                best.modelFamilyA = modelB2;
                                best.modelFamilyB = modelA2;
                            }
                        }
                    } catch {}
                }
            } catch {}
        }
    }
}
